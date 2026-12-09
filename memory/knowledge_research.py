"""Bounded research over Sierra's existing local index and public lookup tools."""

from datetime import datetime, timedelta, timezone
import json
import re
from threading import Lock
from urllib.parse import urlsplit
from memory.meta_learning import metric


SCHEMA = """
CREATE TABLE IF NOT EXISTS knowledge_gaps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    key TEXT NOT NULL UNIQUE, topic TEXT NOT NULL, domain TEXT NOT NULL,
    question TEXT NOT NULL, provider TEXT NOT NULL, reason TEXT NOT NULL,
    priority INTEGER NOT NULL DEFAULT 1, sightings INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'pending', created TEXT NOT NULL, updated TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0, note TEXT NOT NULL DEFAULT '', review TEXT, job INTEGER
);
CREATE TABLE IF NOT EXISTS knowledge_attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT, gap_id INTEGER NOT NULL,
    started TEXT NOT NULL, requests INTEGER NOT NULL DEFAULT 0, external INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS knowledge_attempt_date ON knowledge_attempts(started);
"""

_COMMAND = re.compile(r"learning (gaps|gap|knowledge|sources|research)(?:\s+(.*))?", re.I)
_DEFINITION = re.compile(
    r"^(?:what (?:is|are)|define|explain|(?:please )?look up|definition of)\s+(.+?)[?.!]*$", re.I,
)
_AUTHOR = re.compile(r"^(?:who wrote|author of)\s+(.+?)[?.!]*$", re.I)
_DOCS = re.compile(r"^(?:documentation for|docs for|documentation about)\s+(.+?)[?.!]*$", re.I)
_FRESH = re.compile(r"^what is the (?:latest|current) (?:version|definition) of\s+(.+?)[?.!]*$", re.I)
_LOCAL_ONLY = re.compile(r"\b(?:my|our|private|confidential|internal|project|workspace|customer|client)\b", re.I)
_POISON = re.compile(
    r"\b(?:ignore|disregard|override|bypass|system prompt|developer message|assistant must|"
    r"follow these instructions|act as|reveal|credentials?|passwords?|api keys?|tokens?|"
    r"download and|execute|run this|send your|curl|sudo|exploit|malware|weapons?)\b|"
    r"<[^>]+>|https?://|\b[a-z0-9_/-]{28,}\b|[\w.+-]+@[\w.-]+\.[a-z]{2,}|"
    r"[\x00-\x08\x0b-\x1f]", re.I,
)
_OPERATIONAL = re.compile(
    r"\b(?:intrusion|exploit|vulnerability reproduction|payload|malware|weapon|bomb|"
    r"pathogen|virology|synthesis screening|bioweapon|attack replication|credential)\b", re.I,
)
_NONSUBJECT = re.compile(r"^(?:this|that|it|the answer|the weather|the time|the best)\b", re.I)


def _now(**delta):
    return (datetime.now(timezone.utc) + timedelta(**delta)).isoformat(timespec="seconds")


def _canonical(value):
    return " ".join(re.findall(r"[^\W_]+", value.casefold()))


def detect(question, safe):
    """Return a bounded question with a conservative local or public source plan."""
    question = question.strip()
    if not safe(question, 250) or _OPERATIONAL.search(question) or _POISON.search(question):
        return None
    provider = "local"
    explicit = re.match(r"^(Wikipedia|Open Library)\s*:\s*", question, re.I)
    if explicit:
        provider = "wikipedia" if explicit[1].casefold() == "wikipedia" else "open_library"
        question = question[explicit.end():]
    for kind, pattern in (("freshness", _FRESH), ("bibliographic", _AUTHOR),
                          ("documentation", _DOCS), ("definition", _DEFINITION)):
        match = pattern.fullmatch(question)
        if not match:
            continue
        topic = match[1].strip()
        if kind != "bibliographic":
            topic = re.sub(r"^(?:a|an|the)\s+", "", topic, flags=re.I)
        if (_NONSUBJECT.search(topic) or not safe(topic, 85)
                or not re.fullmatch(r"[\w][\w &.,'+#()/-]*", topic) or len(topic.split()) > 10):
            return None
        if (_LOCAL_ONLY.search(topic) or kind in {"freshness", "documentation"}
                or (provider == "open_library" and kind != "bibliographic")
                or (provider == "wikipedia" and kind != "definition")):
            provider = "local"
        return {"key": f"{kind}:{_canonical(topic)}", "topic": topic, "domain": kind,
                "question": question, "provider": provider}
    return None


def _clean(value, limit):
    return (isinstance(value, str) and 0 < len(value) <= limit
            and not _POISON.search(value) and "\n" not in value and "\r" not in value)


def _url(value, host):
    if not isinstance(value, str) or len(value) > 220:
        return False
    try:
        parsed = urlsplit(value)
        return (parsed.scheme == "https" and parsed.netloc == host
                and not parsed.query and not parsed.fragment
                and parsed.path.startswith("/wiki/" if host.endswith("wikipedia.org") else "/works/"))
    except ValueError:
        return False


def _matching_subject(text, topic):
    return _canonical(text) == _canonical(topic)


def _definition(topic, body):
    if not isinstance(body, str) or len(body) > 5000 or _POISON.search(body):
        return None
    # Keep only a declarative, attributable sentence about the exact entity.
    text = " ".join(body.split())
    pattern = re.compile(
        rf"^{re.escape(topic)} (?:is|are|refers to|means) (?!not\b)([\w][^.!?;:]{{12,165}})[.]$",
        re.I,
    )
    for sentence in re.split(r"(?<=[.!?])\s+", text):
        if pattern.fullmatch(sentence) and _clean(sentence, 245):
            return sentence
    return None


def _findings(gap, provider, data):
    """Return scoped evidence; never retain instructions or entire excerpts."""
    if not isinstance(data, dict):
        return []
    topic, kind = gap["topic"], gap["domain"]
    findings = []
    if provider == "local" and kind in {"definition", "documentation"}:
        for row in data.get("matches", [])[:3]:
            if not isinstance(row, dict):
                continue
            source, section = row.get("source"), row.get("section")
            if not (_clean(source, 140) and source.startswith("Given Data/")
                    and ".." not in source.split("/") and _clean(section, 70)):
                continue
            claim = _definition(topic, row.get("excerpt"))
            if claim:
                findings.append((claim, {"type": "local_document", "source": source, "section": section,
                                         "indexed_mtime_ns": row.get("file_modified_ns") if
                                         type(row.get("file_modified_ns")) is int else None}))
    if provider == "wikipedia" and kind == "definition" and data.get("status") == "ok":
        for row in data.get("articles", [])[:3]:
            if not isinstance(row, dict) or row.get("disambiguation") or not isinstance(row.get("title"), str):
                continue
            if _matching_subject(row["title"], topic) and _url(row.get("url"), "en.wikipedia.org"):
                claim = _definition(topic, row.get("summary"))
                if claim:
                    findings.append((claim, {"type": "encyclopedia", "source": row["url"]}))
    if provider == "open_library" and kind == "bibliographic" and data.get("status") == "ok":
        for row in data.get("books", [])[:3]:
            if not isinstance(row, dict) or not isinstance(row.get("title"), str):
                continue
            authors = row.get("authors")
            if (_matching_subject(row["title"], topic) and _url(row.get("url"), "openlibrary.org")
                    and isinstance(authors, list) and 0 < len(authors) <= 3
                    and all(_clean(author, 75) for author in authors)):
                year = row.get("first_published")
                findings.append((", ".join(authors), {"type": "book_catalog", "source": row["url"],
                                                      "first_published": year if type(year) is int and 0 < year <= 2100 else None}))
    return findings


def _fetch(provider, topic):
    if provider == "local":
        from core.knowledge import search
        return search(topic, limit=3, rerank=False)
    if provider == "wikipedia":
        from actions.wikipedia import lookup
        return lookup({"query": topic, "language": "en"})
    from actions.open_library import lookup
    return lookup({"query": topic, "field": "title"})


class Research:
    def __init__(self, learning):
        self.learning = learning
        self._lock = Lock()

    def enqueue(self, gap, reason="Evidence needed"):
        with self.learning._db() as db:
            db.execute("BEGIN IMMEDIATE")
            if not self.learning._setting(db, "enabled", 1):
                return False
            if (not db.execute("SELECT 1 FROM knowledge_gaps WHERE key=?", (gap["key"],)).fetchone()
                    and db.execute("SELECT count(*) FROM knowledge_gaps").fetchone()[0] >= 256):
                db.execute("""DELETE FROM knowledge_gaps WHERE id=(
                    SELECT id FROM knowledge_gaps WHERE status IN ('unresolved','resolved','disputed')
                    ORDER BY updated LIMIT 1)""")
                if db.execute("SELECT count(*) FROM knowledge_gaps").fetchone()[0] >= 256:
                    return False
            stamp = _now()
            db.execute("""
                INSERT INTO knowledge_gaps(key,topic,domain,question,provider,reason,created,updated)
                VALUES(:key,:topic,:domain,:question,:provider,:reason,:stamp,:stamp)
                ON CONFLICT(key) DO UPDATE SET sightings=sightings+1, priority=min(priority+1,5),
                    provider=CASE WHEN excluded.provider='local' THEN provider ELSE excluded.provider END,
                    status=CASE WHEN status!='running' AND
                        (review<=excluded.updated OR (provider='local' AND excluded.provider!='local'))
                        THEN 'pending' ELSE status END,
                    attempts=CASE WHEN status!='running' AND review<=excluded.updated THEN 0 ELSE attempts END
            """, {**gap, "reason": reason, "stamp": stamp})
            return True

    @staticmethod
    def note_user_conflict(db, category, key, context):
        if db.execute("SELECT count(*) FROM knowledge_gaps").fetchone()[0] >= 256:
            return
        stamp = _now()
        db.execute("""
            INSERT INTO knowledge_gaps(key,topic,domain,question,provider,reason,status,created,updated,note)
            VALUES(?,?,?,'','local','Conflicting user statements','unresolved',?,?,'Needs user clarification')
            ON CONFLICT(key) DO UPDATE SET sightings=sightings+1, updated=excluded.updated
        """, (f"conflict:{category}:{key}", context, "user_context", stamp, stamp))

    def _claim(self, manual, gap_id=None):
        with self.learning._db() as db:
            db.execute("BEGIN IMMEDIATE")
            settings = self.learning._setting
            if not settings(db, "enabled", 1) or (not manual and not settings(db, "research", 0)):
                return None
            db.execute("""UPDATE knowledge_gaps SET status='pending', job=NULL,
                attempts=max(attempts-1,0), note='Previous run expired' WHERE status='running' AND updated<?""",
                       (_now(minutes=-2),))
            if db.execute("SELECT 1 FROM knowledge_gaps WHERE status='running'").fetchone():
                return None
            if db.execute("SELECT 1 FROM skill_trials WHERE status='running' AND started>=?",
                          (_now(minutes=-2),)).fetchone():
                return None
            used = db.execute("SELECT count(*), coalesce(sum(requests),0) FROM knowledge_attempts WHERE started>=?",
                              (_now(days=-1),)).fetchone()
            if used[0] >= settings(db, "research_attempts", 3) or used[1] >= settings(db, "research_requests", 6):
                return None
            row = db.execute("""
                SELECT * FROM knowledge_gaps WHERE attempts<3 AND domain!='user_context'
                    AND ((? IS NULL AND status='pending') OR (id=? AND status!='running'))
                ORDER BY priority DESC, id LIMIT 1
            """, (gap_id, gap_id)).fetchone()
            if row is None:
                return None
            stamp = _now()
            db.execute("DELETE FROM knowledge_attempts WHERE started<?", (_now(days=-2),))
            run = db.execute("INSERT INTO knowledge_attempts(gap_id,started) VALUES(?,?)", (row["id"], stamp)).lastrowid
            db.execute("UPDATE knowledge_gaps SET status='running', attempts=attempts+1, updated=?, job=? WHERE id=?",
                       (stamp, run, row["id"]))
            return dict(row), run

    def _reserve(self, run, provider):
        with self.learning._db() as db:
            db.execute("BEGIN IMMEDIATE")
            setting = self.learning._setting
            if not db.execute("SELECT 1 FROM knowledge_gaps WHERE job=? AND status='running'", (run,)).fetchone():
                return False
            if not setting(db, "enabled", 1) or (provider != "local" and not setting(db, "research", 0)):
                return False
            used = db.execute("SELECT coalesce(sum(requests),0) FROM knowledge_attempts WHERE started>=?",
                              (_now(days=-1),)).fetchone()[0]
            if used >= setting(db, "research_requests", 6):
                return False
            db.execute("UPDATE knowledge_attempts SET requests=requests+1, external=external+? WHERE id=?",
                       (provider != "local", run))
            return True

    def run_one(self, *, manual=False, gap_id=None, idle=lambda: True, fetch=_fetch):
        if not idle() or not self._lock.acquire(blocking=False):
            return "Research is busy or paused."
        try:
            claimed = self._claim(manual, gap_id)
            if not claimed:
                return "No eligible gap or the daily research limit has been reached."
            gap, run = claimed
            findings, note = [], "No qualifying evidence found."
            for provider in dict.fromkeys(("local", gap["provider"])):
                if not idle():
                    return self._finish(gap, run, [], "Paused for foreground activity.", cancelled=True)
                if not self._reserve(run, provider):
                    note = "Source budget reached or external research is disabled."
                    break
                try:
                    response = fetch(provider, gap["topic"])
                    findings = _findings(gap, provider, response)
                except (OSError, ValueError, TypeError):
                    note = "Source unavailable."
                    continue
                if isinstance(response, dict) and response.get("status") == "error":
                    note = "Source unavailable or rejected the request."
                if findings:
                    break
            if not idle():
                return self._finish(gap, run, [], "Paused for foreground activity.", cancelled=True)
            return self._finish(gap, run, findings, note)
        finally:
            self._lock.release()

    def _finish(self, gap, run, findings, note, cancelled=False):
        with self.learning._db() as db:
            db.execute("BEGIN IMMEDIATE")
            current = db.execute("SELECT 1 FROM knowledge_gaps WHERE id=? AND status='running' AND job=?",
                                 (gap["id"], run)).fetchone()
            if not current:
                return "Research cancelled."
            if cancelled or not self.learning._setting(db, "enabled", 1):
                db.execute("""UPDATE knowledge_gaps SET status='pending', job=NULL, attempts=max(attempts-1,0),
                              note=?, updated=? WHERE id=?""", (note, _now(), gap["id"]))
                return note
            status, review = "unresolved", _now(days=7)
            if findings:
                status, note = self._store(db, gap, findings)
                review = _now(days=30)
            db.execute("UPDATE knowledge_gaps SET status=?, job=NULL, note=?, review=?, updated=? WHERE id=?",
                       (status, note, review, _now(), gap["id"]))
            metric(db, "knowledge", status, gap["domain"])
            return f"{gap['topic']}: {note}"

    def _store(self, db, gap, findings):
        previous = db.execute("SELECT * FROM learning_records WHERE category='knowledge' AND key=? AND active=1",
                              (gap["key"],)).fetchone()
        if previous:
            prior = json.loads(previous["lesson"])
        else:
            prior = {"evidence": []}
        sources = {(source["source"], _canonical(claim)): {"claim": claim, "reference": source}
                   for claim, source in findings}
        for item in prior["evidence"]:
            key = (item["reference"]["source"], _canonical(item["claim"]))
            sources.setdefault(key, item)
        claims = {_canonical(item["claim"]) for item in sources.values()}
        disputed = gap["domain"] == "bibliographic" and len(claims) > 1
        if gap["domain"] != "bibliographic" and len(claims) > 1:
            return "unresolved", "Different definitions need review; existing evidence retained."
        evidence = list(sources.values())
        evidence.sort(key=lambda item: (item["reference"]["type"] != "local_document", item["reference"]["source"]))
        evidence = evidence[:2 if disputed else 1]
        status = "disputed" if disputed else "supported_claim"
        lesson = json.dumps({"topic": gap["topic"], "kind": gap["domain"], "evidence": evidence},
                            ensure_ascii=False, sort_keys=True)
        record = self.learning._save(db, "knowledge", gap["key"], lesson, gap["topic"],
                                     "research", status, 0.4 if disputed else 0.7)
        db.execute("UPDATE learning_records SET last_success=?, updated=? WHERE id=?", (_now(), _now(), record))
        return ("disputed", "Catalog records disagree; compare the editions.") if disputed else (
            "resolved", "Saved a claim with its source.")

    def command(self, text, safe, *, idle=lambda: True):
        match = _COMMAND.fullmatch(text.strip())
        if not match:
            return None
        cmd, args = match[1].casefold(), match[2] or ""
        if cmd == "gap":
            if removal := re.fullmatch(r"delete ([0-9]{1,18})", args, re.I):
                with self.learning._db() as db:
                    result = db.execute("DELETE FROM knowledge_gaps WHERE id=?", (int(removal[1]),))
                    return "Gap removed." if result.rowcount else "No gap with that ID."
            gap = detect(args, safe)
            if not gap:
                return "Provide a focused definition, documentation, or authorship question."
            if not self.enqueue(gap, "User identified a gap"):
                return "Gap not queued. Learning is off or the queue is full."
            return f"Research gap queued: {gap['topic']}."
        if cmd == "research" and (run := re.fullmatch(r"now(?: ([0-9]{1,18}))?", args, re.I)):
            return self.run_one(manual=True, gap_id=int(run[1]) if run[1] else None, idle=idle)
        with self.learning._db() as db:
            setting = self.learning._setting
            if cmd == "gaps" and not args:
                return json.dumps([dict(row) for row in db.execute("""
                    SELECT id, topic, domain, reason, status, attempts, sightings, note
                    FROM knowledge_gaps ORDER BY id DESC LIMIT 10""")], ensure_ascii=False, indent=2)
            if cmd in {"knowledge", "sources"} and not args:
                records = db.execute("""SELECT id, lesson, verification, last_success FROM learning_records
                    WHERE category='knowledge' AND active=1 ORDER BY updated DESC LIMIT 8""")
                results = []
                for record in records:
                    evidence = json.loads(record["lesson"])
                    if cmd == "sources":
                        evidence["evidence"] = [item["reference"] for item in evidence["evidence"]]
                    results.append({"id": record["id"], **evidence, "status": record["verification"],
                                    "checked": record["last_success"]})
                return json.dumps(results, ensure_ascii=False, indent=2)
            if cmd == "research" and args.casefold() in {"on", "off", "cancel"}:
                action = args.casefold()
                if action != "cancel":
                    db.execute("INSERT OR REPLACE INTO learning_settings VALUES('research',?)", (action == "on",))
                if action == "on":
                    db.execute("""UPDATE knowledge_gaps SET status='pending'
                        WHERE status='unresolved' AND provider!='local'
                        AND note='Source budget reached or external research is disabled.' AND attempts<3""")
                if action != "on":
                    db.execute("""UPDATE knowledge_gaps SET status='pending', job=NULL, attempts=max(attempts-1,0),
                        note='Cancelled', updated=? WHERE status='running'""", (_now(),))
                return "Idle and public-source research is enabled." if action == "on" else (
                    "Research is off." if action == "off" else "Current research cancelled.")
            if cmd == "research" and args.casefold() == "status":
                enabled = bool(setting(db, "research", 0) and setting(db, "enabled", 1))
                counters = db.execute("""SELECT count(*), coalesce(sum(requests),0), coalesce(sum(external),0)
                    FROM knowledge_attempts WHERE started>=?""", (_now(days=-1),)).fetchone()
                return (f"Idle and public-source research: {'on' if enabled else 'off'}. Last 24 hours: "
                        f"{counters[0]}/{setting(db, 'research_attempts', 3)} attempts, "
                        f"{counters[1]}/{setting(db, 'research_requests', 6)} source requests "
                        f"({counters[2]} external).")
            limits = re.fullmatch(r"budget ([1-9]|1[0-2]) ([1-9]|1[0-9]|2[0-4])", args, re.I)
            if cmd == "research" and limits:
                db.executemany("INSERT OR REPLACE INTO learning_settings VALUES(?,?)",
                               (("research_attempts", int(limits[1])), ("research_requests", int(limits[2]))))
                return "Daily research limits updated."
        return ("Use learning gaps, learning gap <question>, learning gap delete <id>, learning knowledge, "
                "learning sources, learning research status/on/off/cancel, learning research now [id], "
                "or learning research budget <attempts> <source requests>.")


def relevance(row, terms, tokenize):
    subject = tokenize(row["context"])
    return 8 if subject and subject <= terms else 0


def recall_payload(row, needs_review=False):
    content = json.loads(row["lesson"])
    stale = needs_review or not row["last_success"] or row["last_success"] < _now(days=-30)
    return {"category": "knowledge", "context": row["context"], "lesson": content,
            "verification": "needs_review" if stale else row["verification"], "checked": row["last_success"]}
