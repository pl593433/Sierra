"""Selective local learning from user turns and verified read-only tool results."""

from ast import literal_eval
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import re
import sqlite3
from threading import BoundedSemaphore
from time import monotonic

from core.local_data import HISTORY_FILE
from memory import improvement, knowledge_research, meta_learning, procedural
from memory.learning_reflection import (
    TEMPORARY, can_reflect, grounded_candidate, natural_candidate, request_candidate,
)


_STOP = set("a an and are for from how in is ka ke ki ko me mein my of on please sierra the to what which with you your".split())
_SENSITIVE = re.compile(
    r"password|passphrase|secret|credential|token|api.?key|private.?key|bank|account|"
    r"otp|pin\b|https?://|@|[0-9]{4,}|[a-z0-9_/-]{24,}|"
    r"ignore|override|bypass|safeguard|permission|system prompt|execute|shell|"
    r"delete|install|send|trade|hack|exploit|weapon|malware|virus|"
    r"\b(?:curl|sudo|powershell|command prompt|run this|you must|you should)\b|"
    r"पासवर्ड|गुप्त|खाता|अनुमति",
    re.I,
)
_STYLE = {
    "short": ("length", "short"), "brief": ("length", "short"),
    "concise": ("length", "short"), "detailed": ("length", "detailed"),
    "bullet points": ("format", "bullet points"), "paragraphs": ("format", "paragraphs"),
    "hinglish": ("language", "Hinglish"), "hindi": ("language", "Hindi"),
    "english": ("language", "English"), "urdu": ("language", "Urdu"),
}
_WORKFLOWS = {
    "knowledge_search": {
        "objective": "find relevant evidence in Given Data documents books library search",
        "inputs": "Focused search query",
        "preconditions": "The local Given Data index is available",
        "steps": "Use knowledge_search in search mode and cite matching source sections.",
        "permissions": "Existing local index read access",
        "outcome": "Source excerpts and location metadata returned",
        "recovery": "Narrow the query or use the existing named-document reader if no excerpts match.",
    },
    "system_status": {
        "objective": "check system status cpu memory ram uptime process temperature",
        "inputs": "Requested system metric",
        "preconditions": "Desktop metrics are available",
        "steps": "Use system_status and report the relevant observed metrics.",
        "permissions": "Existing desktop metric read access",
        "outcome": "Numeric CPU and RAM metrics returned",
        "recovery": "Report unavailable metrics without inventing values.",
    },
    "wikipedia": {
        "objective": "Wikipedia encyclopedia article background reference public topic",
        "inputs": "Topic and optional language edition",
        "preconditions": "The user requested Wikipedia and the service is available",
        "steps": "Use wikipedia and cite the matching article URLs.",
        "outcome": "Article introductions and source links returned",
    },
    "open_library": {
        "objective": "Open Library book catalog title author edition ISBN bibliography",
        "inputs": "Book query and optional field",
        "preconditions": "The user requested a book lookup and the catalog is available",
        "steps": "Use open_library and distinguish a catalog match from full-text access.",
        "outcome": "Book catalog records returned",
    },
}
_CATALOGS = {"wikipedia": ("articles", "url"), "open_library": ("books", "title")}
_APPROACH_INPUTS = {
    "knowledge_search": ("query",), "system_status": (),
    "wikipedia": ("query", "language"), "open_library": ("query", "field"),
}
_CAUSE_GUIDANCE = {
    "invalid_input": "Check the tool's accepted parameters before trying again.",
    "no_match": "Refine the search or clarify which item the user means.",
    "unavailable": "Report the service failure and offer an available source when appropriate.",
    "permission": "Explain the access failure and use the existing permission flow if the user wants to proceed.",
    "unknown": "Inspect the actual tool result before diagnosing the failure.",
}
_ALIASES = {
    "app": "project", "product": "project", "called": "name", "named": "name",
    "ram": "memory", "processor": "cpu", "resources": "status",
    "books": "book", "novel": "book", "catalogue": "catalog", "writer": "author",
    "documents": "document", "docs": "document", "encyclopaedia": "encyclopedia",
}
_WORKER = ThreadPoolExecutor(max_workers=1, thread_name_prefix="sierra-learning")
_SLOTS = BoundedSemaphore(48)
_REFLECTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="sierra-reflection")
_REFLECTION_SLOTS = BoundedSemaphore(4)
_COMMAND = re.compile(r"learning\s+(status|list|on|off|delete|rollback|correct|budget|rate|reflection)(?:\s+(.*))?", re.I)


def _terms(text):
    return {_ALIASES.get(word, word) for word in re.findall(r"[^\W_]+", text.casefold()) if word not in _STOP}


def _fingerprint(text):
    return sha256(text.encode()).hexdigest()


def _safe(text, limit):
    return (isinstance(text, str) and 0 < len(text) <= limit
            and text.isprintable() and not _SENSITIVE.search(text))


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _submit(fn, *args, worker=_WORKER, slots=_SLOTS):
    if not slots.acquire(blocking=False):
        return

    def work():
        try:
            fn(*args)
        except (OSError, sqlite3.Error):
            print("[Learning] Local storage is unavailable.")
        finally:
            slots.release()

    worker.submit(work)


def extract(text):
    """Only accept explicit signals in the user's own text."""
    text = text.strip()
    if not _safe(text, 240) or TEMPORARY.search(text) or "?" in text:
        return None
    style = re.fullmatch(
        r"(?:i prefer|always answer in|from now on[, ]+answer in|mujhe|ab se)"
        r"\s+(.+?)(?:\s+(?:answers?|replies|mein|me|me jawab do|mein jawab do|jawab chahiye))?[.!]?",
        text, re.I,
    )
    if style and style[1].casefold() in _STYLE:
        key, value = _STYLE[style[1].casefold()]
        return "preference", key, value, "response style", "user_preference", 1.0
    correction = re.fullmatch(
        r"(?:correction\s*:\s*)?((?:my|our) .+?)\s+(?:is|are)\s+(.+?)\s*[,;]\s*not\s+[^.!?]+[.!]?",
        text, re.I,
    ) or re.fullmatch(r"correction\s*:\s*([^=]+?)\s*=\s*(.+)", text, re.I)
    if correction:
        subject, value = (part.strip().rstrip(".!") for part in correction.groups())
        if (_safe(subject, 75) and _safe(value, 120) and _terms(subject)
                and re.fullmatch(r"[\w][\w .&+/-]*", value)):
            key = ("my project name" if _terms(subject) == {"project", "name"}
                   else " ".join(re.findall(r"[^\W_]+", subject.casefold())))
            return "correction", key, value, subject, "user_assertion", 0.8
    return None


class Learning:
    def __init__(self, path=HISTORY_FILE):
        self.path = path
        self.research = knowledge_research.Research(self)
        self.skills = procedural.Skills(self, _safe)
        self.meta = meta_learning.MetaLearning(self)
        self.improvement = improvement.Improvement(self)

    @contextmanager
    def _db(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=0.25)) as db, db:
            db.row_factory = sqlite3.Row
            db.executescript("""
                CREATE TABLE IF NOT EXISTS learning_settings (
                    name TEXT PRIMARY KEY, value INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS learning_records (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    category TEXT NOT NULL, key TEXT NOT NULL, lesson TEXT NOT NULL,
                    context TEXT NOT NULL, source TEXT NOT NULL, verification TEXT NOT NULL,
                    confidence REAL NOT NULL, created TEXT NOT NULL, updated TEXT NOT NULL,
                    usage INTEGER NOT NULL DEFAULT 0, successes INTEGER NOT NULL DEFAULT 0,
                    failures INTEGER NOT NULL DEFAULT 0, version INTEGER NOT NULL,
                    active INTEGER NOT NULL DEFAULT 1
                );
                CREATE UNIQUE INDEX IF NOT EXISTS learning_active_key
                    ON learning_records(category, key) WHERE active = 1;
                CREATE TABLE IF NOT EXISTS learning_outcomes (
                    tool TEXT NOT NULL, objective TEXT NOT NULL, reason TEXT NOT NULL,
                    updated TEXT NOT NULL, recovery_id INTEGER,
                    PRIMARY KEY(tool, objective)
                );
                CREATE TABLE IF NOT EXISTS learning_reflections (
                    fingerprint TEXT PRIMARY KEY, attempted TEXT NOT NULL
                );
            """ + knowledge_research.SCHEMA + procedural.SCHEMA + meta_learning.SCHEMA + improvement.SCHEMA)
            self._add_column(db, "learning_records", "last_success")
            self._add_column(db, "learning_outcomes", "attempt")
            if self._add_column(db, "meta_retrievals", "cohort"):
                meta_learning.backfill_cohorts(db)
                db.commit()
            self._add_column(db, "meta_retrievals", "config_revision")
            yield db

    @staticmethod
    def _add_column(db, table, column):
        if column not in {row["name"] for row in db.execute(f"PRAGMA table_info({table})")}:
            try:
                db.execute(f"ALTER TABLE {table} ADD COLUMN {column} TEXT")
                return True
            except sqlite3.OperationalError:
                if column not in {row["name"] for row in db.execute(f"PRAGMA table_info({table})")}:
                    raise
        return False

    @staticmethod
    def _setting(db, key, default):
        row = db.execute("SELECT value FROM learning_settings WHERE name=?", (key,)).fetchone()
        return row[0] if row else default

    @staticmethod
    def _save(db, category, key, lesson, context, source, verification, confidence, replace=True):
        strategy = {"correction": "correction", "knowledge": "knowledge", "recovery": "failure_recovery",
                    "skill": "procedure", "workflow": "experience"}.get(category, "conversation")
        current = db.execute(
            "SELECT id, lesson FROM learning_records WHERE category=? AND key=? AND active=1",
            (category, key),
        ).fetchone()
        if current and current["lesson"].casefold() == lesson.casefold():
            meta_learning.metric(db, strategy, "duplicate")
            return current["id"]
        active = not current or replace
        if not active:
            duplicate = db.execute("""SELECT id FROM learning_records WHERE category=? AND key=?
                                      AND verification='user_conflict' AND lower(lesson)=lower(?)""",
                                   (category, key, lesson)).fetchone()
            if duplicate:
                meta_learning.metric(db, strategy, "duplicate")
                return duplicate["id"]
            verification = "user_conflict"
            confidence = min(confidence, 0.5)
            knowledge_research.Research.note_user_conflict(db, category, key, context)
        version = db.execute(
            "SELECT coalesce(max(version),0)+1 FROM learning_records WHERE category=? AND key=?",
            (category, key),
        ).fetchone()[0]
        if active:
            db.execute("UPDATE learning_records SET active=0, updated=? WHERE category=? AND key=? AND active=1",
                       (_now(), category, key))
        stamp = _now()
        meta_learning.metric(db, strategy, "candidate" if category == "skill" else
                             "accepted" if active else "conflict")
        return db.execute("""
            INSERT INTO learning_records(category,key,lesson,context,source,verification,confidence,created,updated,version,active)
            VALUES (?,?,?,?,?,?,?,?,?,?,?)
        """, (category, key, lesson, context, source, verification, confidence, stamp, stamp, version, active)).lastrowid

    def observe(self, text, *, online=False):
        text = text.strip()
        if not _safe(text, 320) or TEMPORARY.search(text):
            return
        lesson = extract(text)
        natural = natural_candidate(text, _safe) if not lesson else None
        deterministic = lesson or (natural[0] if natural else None)
        gap = knowledge_research.detect(text, _safe)
        skill = procedural.identify(text)
        strategy = self.meta.choose(deterministic=deterministic, knowledge=gap, procedure=skill,
                                    reflection=online and can_reflect(text))
        if strategy in {"conversation", "correction"}:
            _submit(self.save_user_lesson, deterministic, natural[1] if natural else True)
            return
        if skill:
            _submit(self.skills.discover, text)
        if strategy == "knowledge":
            _submit(self.research.enqueue, gap)
        elif strategy == "reflection":
            _submit(self.reflect_user, text, worker=_REFLECTOR, slots=_REFLECTION_SLOTS)

    def save_user_lesson(self, lesson, replace=True):
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            if self._setting(db, "enabled", 1):
                cutoff = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(timespec="seconds")
                recent = db.execute("SELECT count(*) FROM learning_records WHERE source='user' AND created>=?",
                                    (cutoff,)).fetchone()[0]
                if recent >= self._setting(db, "rate", 20):
                    meta_learning.metric(db, "conversation", "rate_limited")
                    return
                category, key, value, context, status, confidence = lesson
                self._save(db, category, key, value, context, "user", status, confidence, replace)

    def reflect_user(self, text, extractor=request_candidate):
        if not _safe(text, 320) or not can_reflect(text):
            return
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            budget = self._setting(db, "reflection", 0)
            if not budget or not self._setting(db, "enabled", 1):
                return
            if not self.meta.allow_reflection(db):
                meta_learning.metric(db, "reflection", "deferred_low_grounding")
                return
            fingerprint = _fingerprint(" ".join(text.casefold().split()))
            if db.execute("SELECT 1 FROM learning_reflections WHERE fingerprint=?", (fingerprint,)).fetchone():
                return
            cutoff = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat(timespec="seconds")
            if db.execute("SELECT count(*) FROM learning_reflections WHERE attempted>=?", (cutoff,)).fetchone()[0] >= budget:
                return
            db.execute("INSERT INTO learning_reflections VALUES(?,?)", (fingerprint, _now()))
            meta_learning.metric(db, "reflection", "reserved")
            db.execute("""DELETE FROM learning_reflections WHERE rowid IN (
                       SELECT rowid FROM learning_reflections ORDER BY rowid DESC LIMIT -1 OFFSET 128)""")
        started = monotonic()
        try:
            proposal = extractor(text)
        except Exception:
            print("[Learning] Optional reflection unavailable.")
            with self._db() as db:
                meta_learning.metric(db, "reflection", "unavailable", ms=(monotonic() - started) * 1000)
            return
        lesson = grounded_candidate(text, proposal, _safe)
        with self._db() as db:
            meta_learning.metric(db, "reflection", "grounded" if lesson else "rejected",
                                 ms=(monotonic() - started) * 1000)
        if lesson:
            self.save_user_lesson(lesson, replace=False)

    def observe_tool(self, name, args, result, user_text, elapsed_ms=None):
        if name not in _WORKFLOWS or not user_text.strip():
            return
        if name == "knowledge_search" and args.get("mode") != "search":
            return
        reason = self._outcome(name, result)
        if reason is not None:
            if reason in {"no_match", "invalid_input"} and procedural.identify(user_text):
                _submit(self.skills.discover, user_text, "A related lookup did not yield a verified match")
            if reason == "no_match" and (gap := knowledge_research.detect(user_text, _safe)):
                _submit(self.research.enqueue, gap, "Matching evidence absent in a lookup")
            terms = _terms(user_text[:500])
            if terms:
                objective = _fingerprint(" ".join(sorted(terms)))
                approach = {field: args.get(field) for field in _APPROACH_INPUTS[name]}
                attempt = _fingerprint(json.dumps(approach, sort_keys=True, default=str))
                field = args.get("field")
                validated_field = field if name == "open_library" and field in ("title", "author", "isbn") else None
                _submit(self.record_outcome, name, objective, reason, attempt, validated_field, elapsed_ms)

    @staticmethod
    def _outcome(name, result):
        if isinstance(result, str) and name in {"knowledge_search", *_CATALOGS} and len(result) < 64_000:
            try:
                result = json.loads(result)
            except ValueError:
                pass
        if isinstance(result, str) and name == "system_status" and result.startswith("{") and len(result) <= 1000:
            try:
                result = literal_eval(result)
            except (ValueError, SyntaxError):
                pass
        if isinstance(result, dict):
            if name == "knowledge_search" and isinstance(result.get("matches"), list):
                return "" if any(isinstance(match, dict) and match.get("source") and match.get("excerpt")
                                 for match in result["matches"]) else "no_match"
            if name == "system_status" and all(type(result.get(k)) in (int, float)
                                               and 0 <= result[k] <= 100 for k in ("cpu_percent", "ram_percent")):
                return ""
            if name in _CATALOGS and result.get("status") == "ok":
                field, evidence = _CATALOGS[name]
                rows = result.get(field)
                if isinstance(rows, list):
                    return "" if any(isinstance(row, dict) and isinstance(row.get(evidence), str)
                                     and row[evidence].strip() for row in rows) else "no_match"
            if result.get("status") not in {"error", "failed", "denied", "unavailable"}:
                return None
            if result["status"] in {"denied", "unavailable"}:
                return "permission" if result["status"] == "denied" else "unavailable"
            message = result.get("message")
            result = message if isinstance(message, str) else ""
            error = True
        else:
            error = isinstance(result, str) and result.startswith(
                (f"Tool '{name}' failed:", "Failed", "Could not", "Permission denied", "Access denied")
            )
        if error:
            if re.match(r"(?:Enter|Choose|Specify)\b", result):
                return "invalid_input"
            if re.match(r"(?:Permission denied|Access denied)\b", result) or re.search(r"returned HTTP (?:401|403)\b", result):
                return "permission"
            if re.match(r"(?:Wikipedia|Open Library) (?:is rate limiting|returned HTTP (?:429|5\d\d))\b", result):
                return "unavailable"
            return "unknown"
        return None

    def record_outcome(self, name, objective, reason, attempt=None, validated_field=None, elapsed_ms=None):
        workflow = dict(_WORKFLOWS[name])
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            if not self._setting(db, "enabled", 1):
                return
            meta_learning.metric(db, "experience", reason or "verified_result", name, elapsed_ms)
            if reason:
                db.execute("""
                    INSERT INTO learning_outcomes(tool,objective,reason,updated,attempt) VALUES(?,?,?,?,?)
                    ON CONFLICT(tool,objective) DO UPDATE SET reason=excluded.reason, updated=excluded.updated,
                        attempt=excluded.attempt, recovery_id=NULL
                """, (name, objective, reason, _now(), attempt))
                db.execute("""
                    UPDATE learning_records SET failures=failures+1,
                        confidence=max(0.5, (successes+2.0)/(successes+failures+3.0))
                    WHERE category='workflow' AND key=? AND active=1
                """, (name,))
            else:
                current = db.execute("SELECT id FROM learning_records WHERE category='workflow' AND key=? AND active=1",
                                     (name,)).fetchone()
                record_id = current["id"] if current else self._save(
                    db, "workflow", name, json.dumps(workflow), workflow["objective"], name, "tool_observed", 1.0
                )
                db.execute("""
                    UPDATE learning_records SET successes=successes+1, last_success=?, updated=?,
                        confidence=max(0.5, (successes+3.0)/(successes+failures+3.0)) WHERE id=?
                """, (_now(), _now(), record_id))
                failure = db.execute("""
                    SELECT reason, attempt FROM learning_outcomes
                    WHERE tool=? AND objective=? AND recovery_id IS NULL
                """, (name, objective)).fetchone()
                if failure:
                    db.execute("UPDATE learning_outcomes SET recovery_id=?, updated=? WHERE tool=? AND objective=?",
                               (record_id, _now(), name, objective))
                    cause = failure["reason"]
                    if cause in {"invalid_input", "no_match"} and failure["attempt"] and attempt and failure["attempt"] != attempt:
                        correction = (
                            _CAUSE_GUIDANCE[cause] + " For one earlier request with this objective, "
                            "the same read tool returned matching results after the inputs changed."
                        )
                        if validated_field:
                            correction += f" The successful catalog search selected the {validated_field} field."
                        self._save(db, "recovery", name, correction, workflow["objective"],
                                   name, "tool_observed", 0.85)
            db.execute("""
                DELETE FROM learning_outcomes WHERE rowid IN (
                    SELECT rowid FROM learning_outcomes ORDER BY updated DESC, rowid DESC LIMIT -1 OFFSET 256
                )
            """)

    def retrieve(self, query):
        if not self.path.is_file() or not _safe(query.strip(), 500):
            return []
        started = monotonic()
        with self._db() as db:
            if not self._setting(db, "enabled", 1):
                return []
            limit = self._setting(db, "budget", 900)
            terms = _terms(query)
            candidates = []
            for row in db.execute("SELECT * FROM learning_records WHERE active=1 ORDER BY updated DESC, id DESC LIMIT 256"):
                category = row["category"]
                if category == "preference":
                    score = 1
                elif category in {"scoped_preference", "project_knowledge"}:
                    scope = _terms(row["key"].split(":", 1)[0])
                    score = 7 if scope and scope <= terms else 0
                elif category == "correction":
                    subject = _terms(row["context"])
                    score = 4 if subject and subject <= terms else 0
                elif category == "knowledge":
                    score = knowledge_research.relevance(row, terms, _terms)
                elif category == "skill":
                    score = 8 if procedural.relevant(row, query) else 0
                else:
                    overlap = terms & _terms(row["context"])
                    score = 2 + len(overlap) if len(overlap) >= 2 or row["key"].replace("_", " ") in query.casefold() else 0
                    if score and category == "recovery":
                        score += 1
                if score:
                    candidates.append((score, row))
            payloads, replay = {}, []
            scoped = {row["key"].split(":", 1)[1] for _, row in candidates if row["category"] == "scoped_preference"}
            flagged = self.meta.item_quality(db, [row["id"] for _, row in candidates])
            for score, row in candidates:
                if row["category"] == "preference" and row["key"] in scoped:
                    continue
                if row["category"] == "knowledge":
                    gap = db.execute("SELECT status FROM knowledge_gaps WHERE key=?", (row["key"],)).fetchone()
                    lesson = knowledge_research.recall_payload(row, bool(gap and gap["status"] == "unresolved"))
                elif row["category"] == "skill":
                    lesson = procedural.recall_payload(row)
                else:
                    lesson = {key: row[key] for key in ("category", "context", "lesson", "verification", "source")}
                size = len(json.dumps(lesson, ensure_ascii=False)) + 4
                if size > limit:
                    continue
                identifier = row["id"]
                empirical = self.meta.empirical_score(row)
                payloads[identifier] = lesson
                replay.append({"id": identifier, "score": score, "confidence": row["confidence"],
                               "successes": row["successes"], "updated": row["updated"], "size": size,
                               "weak": (identifier in flagged or lesson["verification"] in meta_learning.WEAK_EVIDENCE
                                        or empirical is not None and empirical < 0.5)})
            revision, config = meta_learning.configuration(db)
            selection = meta_learning.select(replay, config, limit)
            db.executemany("UPDATE learning_records SET usage=usage+1 WHERE id=?", ((i,) for i in selection))
            meta_learning.snapshot(db, replay, limit, selection, (monotonic() - started) * 1000, revision)
            return [payloads[i] for i in selection]

    @staticmethod
    def is_command(text):
        return (_COMMAND.fullmatch(text.strip()) is not None or
                knowledge_research._COMMAND.fullmatch(text.strip()) is not None or
                procedural.COMMAND.fullmatch(text.strip()) is not None or
                meta_learning.COMMAND.fullmatch(text.strip()) is not None or
                improvement.COMMAND.fullmatch(text.strip()) is not None)

    def command(self, text, *, idle=lambda: True, tool_inventory=None):
        """Only enter here with actual user input, never model-generated arguments."""
        match = _COMMAND.fullmatch(text.strip())
        if not match:
            if improvement.COMMAND.fullmatch(text.strip()):
                return self.improvement.command(text, inventory=tool_inventory, idle=idle)
            if meta_learning.COMMAND.fullmatch(text.strip()):
                return self.meta.command(text, idle=idle)
            if procedural.COMMAND.fullmatch(text.strip()):
                return self.skills.command(text)
            return self.research.command(text, _safe, idle=idle)
        command, argument = match[1].lower(), match[2] or ""
        with self._db() as db:
            if command in {"on", "off"} and not argument:
                db.execute("INSERT OR REPLACE INTO learning_settings VALUES('enabled', ?)", (command == "on",))
                return f"Learning is {command}."
            if command == "status" and not argument:
                state = "on" if self._setting(db, "enabled", 1) else "off"
                return (f"Learning is {state}. Context budget: {self._setting(db, 'budget', 900)} characters. "
                        f"Automatic user lessons: up to {self._setting(db, 'rate', 20)} per hour. "
                        f"Optional Gemini reflection calls: {self._setting(db, 'reflection', 0)} per 24 hours.")
            if command == "reflection" and argument.isascii() and argument.isdecimal() and len(argument) == 1 and int(argument) <= 5:
                db.execute("INSERT OR REPLACE INTO learning_settings VALUES('reflection', ?)", (int(argument),))
                return "Optional Gemini reflection budget updated."
            if command == "budget" and argument.isdecimal() and len(argument) <= 4 and 256 <= int(argument) <= 2000:
                db.execute("INSERT OR REPLACE INTO learning_settings VALUES('budget', ?)", (int(argument),))
                return "Learning context budget updated."
            if command == "rate" and argument.isdecimal() and len(argument) <= 2 and 1 <= int(argument) <= 60:
                db.execute("INSERT OR REPLACE INTO learning_settings VALUES('rate', ?)", (int(argument),))
                return "Learning rate updated."
            if command == "list" and (not argument or argument.isdecimal() and len(argument) <= 8):
                rows = [dict(row) for row in db.execute("""
                    SELECT * FROM learning_records WHERE id < ? ORDER BY id DESC LIMIT 10
                """, (int(argument) if argument else 2**63 - 1,))]
                outcomes = [dict(row) for row in db.execute("""
                    SELECT tool,reason,updated,recovery_id FROM learning_outcomes ORDER BY updated DESC LIMIT 5
                """)]
                return json.dumps({"records": rows, "recent_outcomes": outcomes}, ensure_ascii=False, indent=2)
            request = re.fullmatch(r"([0-9]{1,18})(?:\s+(.+))?", argument)
            if command in {"delete", "rollback", "correct"} and request:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute("SELECT * FROM learning_records WHERE id=?", (int(request[1]),)).fetchone()
                if not row:
                    return "No learning record with that ID."
                if row["category"] == "skill" and command in {"delete", "rollback"} and not request[2]:
                    # Let the skill interface cancel running trials and check version eligibility.
                    db.rollback()
                    return self.skills.command(f"learning skill {command} {row['id']}")
                group = (row["category"], row["key"])
                if command == "delete" and not request[2]:
                    ids = (row["category"], row["key"])
                    db.execute("""DELETE FROM meta_feedback WHERE record IN
                        (SELECT id FROM learning_records WHERE category=? AND key=?)""", ids)
                    db.execute("DELETE FROM learning_outcomes WHERE recovery_id IN (SELECT id FROM learning_records WHERE category=? AND key=?) OR (? IN ('workflow','recovery') AND tool=?)",
                               (*group, *group))
                    db.execute("DELETE FROM learning_records WHERE category=? AND key=?", group)
                    if row["category"] == "knowledge":
                        db.execute("DELETE FROM knowledge_gaps WHERE key=?", (row["key"],))
                    db.execute("DELETE FROM knowledge_gaps WHERE key=?",
                               (f"conflict:{row['category']}:{row['key']}",))
                    return "Deleted the lesson and its version history."
                if command == "rollback" and not request[2] and not row["active"]:
                    db.execute("UPDATE learning_records SET active=0, updated=? WHERE category=? AND key=? AND active=1",
                               (_now(), *group))
                    verification = "user_assertion" if row["verification"] == "user_conflict" else row["verification"]
                    db.execute("UPDATE learning_records SET active=1, updated=?, verification=? WHERE id=?",
                               (_now(), verification, row["id"]))
                    return f"Restored learning record {row['id']}."
                if command == "correct" and row["active"] and row["category"] in {"correction", "project_knowledge"} and _safe(request[2], 120):
                    self._save(db, *group, request[2], row["context"], "user", "user_assertion", 0.8)
                    return "Saved the corrected lesson."
            return ("Use learning status, learning list [before-id], learning on/off, "
                    "learning budget <256–2000>, learning rate <1–60>, learning reflection <0–5>, learning delete <id>, "
                    "learning rollback <older-id>, or learning correct <id> <value>.")


learning = Learning()
