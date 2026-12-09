"""Declarative read-only skill discovery, testing, and application."""

import asyncio
from datetime import datetime, timedelta, timezone
import json
import re
import sqlite3
from time import monotonic
from memory.meta_learning import metric


SCHEMA = """
CREATE TABLE IF NOT EXISTS skill_gaps (
    key TEXT PRIMARY KEY, objective TEXT NOT NULL, reason TEXT NOT NULL,
    status TEXT NOT NULL, sightings INTEGER NOT NULL DEFAULT 1, updated TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS skill_trials (
    id INTEGER PRIMARY KEY AUTOINCREMENT, record_id INTEGER NOT NULL,
    mode TEXT NOT NULL, status TEXT NOT NULL, started TEXT NOT NULL,
    elapsed_ms INTEGER, evidence TEXT
);
CREATE INDEX IF NOT EXISTS skill_trials_started ON skill_trials(started);
"""
COMMAND = re.compile(r"learning (skills|skill)(?:\s+(.*))?", re.I)
_INTENT = re.compile(r"\b(?:search|find|locate|lookup|look up|check|verify|workflow|research|reference)\b", re.I)
_LOCAL = re.compile(r"\b(?:given data|local (?:docs|documents|library|index)|indexed documents)\b", re.I)
_PUBLIC = {"wikipedia": "Wikipedia", "open_library": "Open Library"}
_PRIVATE = re.compile(r"\b(?:my|our|private|internal|confidential|client|customer|workspace|project)\b", re.I)
_UNSAFE = re.compile(r"\b(?:command|script|shell|execute|bypass|override|exploit|payload|vulnerability|"
                     r"malware|pathogen|virus|weapon|credentials?|password|delete|install|"
                     r"download|send|upload|finance|trade|permissions?|system prompt)\b", re.I)
_TOPIC = re.compile(r"[\w][\w .,&+'()#/-]{1,119}")
_STOP = {"a", "an", "about", "for", "the", "in", "on", "to", "of", "please"}


def _now(**offset):
    return (datetime.now(timezone.utc) + timedelta(**offset)).isoformat(timespec="seconds")


def identify(objective):
    if not _INTENT.search(objective) or not _LOCAL.search(objective) or _UNSAFE.search(objective):
        return None
    mentions = [tool for tool, title in _PUBLIC.items() if re.search(rf"\b{title}\b", objective, re.I)]
    if len(mentions) > 1:
        return None
    return mentions[0] if mentions else "local"


def plan(key, refined=True):
    if key not in {"local", *_PUBLIC} or type(refined) is not bool:
        return None
    fallback = _PUBLIC.get(key)
    title = f"Given Data lookup with {fallback} fallback" if fallback else "Given Data lookup"
    steps = [{"tool": "knowledge_search", "when": "always", "input": "topic", "mode": "search"}]
    if refined:
        steps.append({"tool": "knowledge_search", "when": "no_match", "input": "refined_topic", "mode": "search"})
    if fallback:
        steps.append({"tool": key, "when": "no_match", "input": "topic"})
    return {
        "name": title,
        "objective": "Find a relevant source in the local index" + (f", or in {fallback} when authorized" if fallback else ""),
        "task_category": "reference lookup",
        "required_inputs": ["topic"],
        "preconditions": ["Given Data index available", "Required tools registered"],
        "permissions": ["Existing local index read access"] + ([f"Explicit authorization to query {fallback}"] if fallback else []),
        "steps": steps,
        "expected_intermediate": "A source result, a valid empty result, or an identifiable tool failure",
        "expected_final": "At least one structured source match",
        "verification": "Known tool response format and a nonempty match with source metadata",
        "failure_conditions": ["No matches", "Invalid response", "Access denied", "Unavailable tool"],
        "recovery": "Only on an empty successful lookup, try a different query or the authorized fallback once.",
        "side_effects": "Read-only" if not fallback else "Read-only with possible public query transmission",
        "risk": "local_read" if not fallback else "public_lookup",
        "refined": refined,
    }


def _refine(topic):
    return " ".join(word for word in re.findall(r"[^\W_]+", topic) if word.casefold() not in _STOP)


def _fixture(tool, matched):
    if tool == "knowledge_search":
        return {"matches": [{"source": "Given Data/Synthetic fixture", "excerpt": "Synthetic evidence"}] if matched else []}
    if tool == "wikipedia":
        return {"status": "ok", "articles": [
            {"title": "The synthetic reference", "url": "https://en.wikipedia.org/wiki/Example"}
        ] if matched else []}
    return {"status": "ok", "books": [{"title": "The synthetic reference"}] if matched else []}


def _safe_topic(topic, safe):
    return isinstance(topic, str) and bool(_TOPIC.fullmatch(topic) and safe(topic, 120) and not _UNSAFE.search(topic))


def _qualify_result(tool, raw, query):
    if tool not in _PUBLIC:
        return raw
    if isinstance(raw, str) and len(raw) <= 64000:
        try:
            raw = json.loads(raw)
        except ValueError:
            return raw
    if not isinstance(raw, dict) or raw.get("status") != "ok":
        return raw
    field = "articles" if tool == "wikipedia" else "books"
    rows = raw.get(field)
    if not isinstance(rows, list):
        return raw
    normalize = lambda text: re.findall(r"[^\W_]+", text.casefold())
    topic = normalize(query)
    return {**raw, field: [
        row for row in rows if isinstance(row, dict) and not row.get("disambiguation")
        and isinstance(row.get("title"), str) and normalize(row["title"]) == topic
    ]}


def _evidence_summary(result):
    if isinstance(result, str) and len(result) <= 64000:
        try:
            result = json.loads(result)
        except ValueError:
            return []
    if not isinstance(result, dict):
        return []
    rows = next((result[field] for field in ("matches", "articles", "books")
                 if isinstance(result.get(field), list)), [])
    references = []
    for row in rows[:3]:
        if not isinstance(row, dict):
            continue
        value = row.get("source") or row.get("url") or row.get("title")
        if (isinstance(value, str) and value.isprintable() and len(value) <= 220
                and not _UNSAFE.search(value)):
            references.append(value)
    return references


class Skills:
    def __init__(self, learning, safe):
        self.learning = learning
        self.safe = safe

    def discover(self, objective, reason="Method not yet validated", *, explicit=False):
        if not self.safe(objective, 180) or _UNSAFE.search(objective):
            return "Skill request is outside the supported read-only scope."
        key = identify(objective)
        if not key and not explicit:
            return None
        with self.learning._db() as db:
            db.execute("BEGIN IMMEDIATE")
            if not self.learning._setting(db, "enabled", 1):
                return "Learning is off."
            if not key:
                # Store the category-level gap, without the unsupported task text.
                self._gap(db, "unsupported", "Unclassified task", "No compatible read-only composition", "unresolved")
                return "Skill gap recorded. No supported composition matched."
            existing = db.execute("SELECT id, verification FROM learning_records WHERE category='skill' AND key=? AND active=1",
                                  (key,)).fetchone()
            if existing:
                if existing["verification"] in {"degraded", "candidate"}:
                    self._gap(db, key, plan(key)["objective"], reason, "pending")
                return f"Skill {existing['id']} already covers this type of request."
            procedure = plan(key)
            sources = self._related(db, key)
            record = self.learning._save(db, "skill", key, json.dumps(procedure, sort_keys=True),
                                         procedure["name"], sources, "candidate", 0.35)
            self._gap(db, key, procedure["objective"], reason, "pending")
            return f"Skill candidate {record}: {procedure['name']}."

    @staticmethod
    def _gap(db, key, objective, reason, status):
        db.execute("""
            INSERT INTO skill_gaps(key,objective,reason,status,updated) VALUES(?,?,?,?,?)
            ON CONFLICT(key) DO UPDATE SET sightings=sightings+1, reason=excluded.reason,
                status=excluded.status, updated=excluded.updated
        """, (key, objective, reason, status, _now()))

    @staticmethod
    def _related(db, key):
        names = ("knowledge_search", key)
        rows = db.execute("""SELECT id FROM learning_records WHERE active=1
            AND category IN ('workflow','recovery') AND key IN (?,?) ORDER BY id LIMIT 4""", names)
        ids = ",".join(str(row["id"]) for row in rows)
        return f"Built-in tool contracts; learning records {ids}" if ids else "Built-in tool contracts"

    def _row(self, identifier):
        with self.learning._db() as db:
            row = db.execute("SELECT * FROM learning_records WHERE category='skill' AND id=?", (identifier,)).fetchone()
            return dict(row) if row else None

    @staticmethod
    def validate(row, registry):
        if not row:
            return None, "No skill with that ID."
        try:
            stored = json.loads(row["lesson"])
        except (TypeError, ValueError):
            return None, "Invalid skill definition."
        if not isinstance(stored, dict):
            return None, "Invalid skill definition."
        expected = plan(row["key"], stored.get("refined"))
        if expected is None or stored != expected:
            return None, "Skill contains unsupported or altered steps."
        missing = sorted({step["tool"] for step in expected["steps"] if not registry(step["tool"])})
        return (None, f"Required tools unavailable: {', '.join(missing)}.") if missing else (expected, None)

    def _reserve(self, identifier, mode, automatic):
        with self.learning._db() as db:
            db.execute("BEGIN IMMEDIATE")
            setting = self.learning._setting
            if not setting(db, "enabled", 1) or (automatic and not setting(db, "skills_idle", 0)):
                return None
            db.execute("""UPDATE skill_trials SET status='cancelled' WHERE status='running' AND started<?""",
                       (_now(minutes=-2),))
            db.execute("DELETE FROM skill_trials WHERE started<? AND status!='running'", (_now(days=-30),))
            if db.execute("SELECT 1 FROM skill_trials WHERE status='running'").fetchone():
                return None
            if db.execute("SELECT 1 FROM knowledge_gaps WHERE status='running' AND updated>=?",
                          (_now(minutes=-2),)).fetchone():
                return None
            total = db.execute("SELECT count(*) FROM skill_trials WHERE started>=?", (_now(days=-1),)).fetchone()[0]
            if total >= setting(db, "skills_budget", 3):
                return None
            return db.execute("""INSERT INTO skill_trials(record_id,mode,status,started)
                VALUES(?,?,'running',?)""", (identifier, mode, _now())).lastrowid

    def _running(self, trial):
        with self.learning._db() as db:
            return (self.learning._setting(db, "enabled", 1) and
                    db.execute("SELECT 1 FROM skill_trials WHERE id=? AND status='running'", (trial,)).fetchone())

    async def _execute(self, procedure, topic, runner, checkpoint):
        trail = []
        references = []
        for step in procedure["steps"]:
            if not await checkpoint():
                return "cancelled", trail, references
            value = _refine(topic) if step["input"] == "refined_topic" else topic
            if step["input"] == "refined_topic" and (not value or value.casefold() == topic.casefold()):
                continue
            tool = step["tool"]
            args = {"query": value}
            if tool == "knowledge_search":
                args["mode"] = "search"
            elif tool == "open_library":
                args["field"] = "title"
            try:
                raw = await asyncio.wait_for(runner(tool, args), timeout=18)
            except asyncio.TimeoutError:
                trail.append({"tool": tool, "outcome": "timeout"})
                return "failed", trail, references
            raw = _qualify_result(tool, raw, value)
            reason = self.learning._outcome(tool, raw)
            trail.append({"tool": tool, "outcome": "matched" if reason == "" else reason or "unverified_result"})
            if reason == "":
                return "passed", trail, _evidence_summary(raw)
            if reason != "no_match":
                return "blocked" if reason in {"permission", "unavailable"} else "failed", trail, references
        return "no_match", trail, references

    async def _mock(self, procedure, checkpoint):
        evidence = []
        scenarios = ["local_match", "initial_miss", "all_empty", "access_denied", "malformed_result"]
        if any(step["tool"] in _PUBLIC for step in procedure["steps"]):
            scenarios.append("public_fallback")
        for scenario in scenarios:
            calls = []

            async def fixture(tool, args):
                calls.append((tool, args["query"]))
                if scenario == "access_denied":
                    return {"status": "denied"}
                if scenario == "malformed_result":
                    return "Done."
                return _fixture(tool, scenario == "local_match" or (scenario == "initial_miss" and len(calls) == 2)
                                or (scenario == "public_fallback" and tool in _PUBLIC))

            status, trail, _ = await self._execute(procedure, "the synthetic reference", fixture, checkpoint)
            evidence.append({"scenario": scenario, "result": status, "steps": trail})
            expected = {"local_match": "passed", "initial_miss": "passed" if len(procedure["steps"]) > 1 else "no_match",
                        "all_empty": "no_match", "access_denied": "blocked", "malformed_result": "failed",
                        "public_fallback": "passed"}[scenario]
            if status == "cancelled":
                return status, evidence, []
            if status != expected or len(set(calls)) != len(calls):
                return "failed", evidence, []
        return "passed", evidence, []

    def _finish(self, trial, row, mode, result, evidence, elapsed):
        with self.learning._db() as db:
            db.execute("BEGIN IMMEDIATE")
            if not self.learning._setting(db, "enabled", 1):
                result = "cancelled"
            saved = db.execute("""UPDATE skill_trials SET status=?,elapsed_ms=?,evidence=?
                WHERE id=? AND status='running'""", (result, elapsed, json.dumps(evidence), trial))
            if not saved.rowcount:
                return "cancelled"
            metric(db, "skill_mock" if mode == "mock" else "skill_live", result, row["key"], elapsed)
            key = row["key"]
            record = db.execute("SELECT verification,successes,failures,active FROM learning_records WHERE id=?",
                                (row["id"],)).fetchone()
            if not record:
                return "cancelled"
            if mode == "mock" and result == "passed" and record["verification"] in {"candidate", "rejected"}:
                db.execute("UPDATE learning_records SET verification='mock_validated',confidence=0.55,updated=? WHERE id=?",
                           (_now(), row["id"]))
                if record["active"]:
                    self._gap(db, key, row["context"], "Synthetic validation passed", "mock_validated")
            elif mode == "mock" and result == "failed" and record["verification"] == "candidate":
                db.execute("UPDATE learning_records SET verification='rejected',confidence=0.2,updated=? WHERE id=?",
                           (_now(), row["id"]))
            elif mode == "live" and result == "passed":
                observed = set()
                for saved_trial in db.execute("""SELECT evidence FROM skill_trials WHERE record_id=?
                    AND mode='live' AND status='passed' ORDER BY id DESC LIMIT 12""", (row["id"],)):
                    steps = json.loads(saved_trial["evidence"])
                    if steps:
                        observed.add((steps[-1]["tool"], len(steps)))
                refined = json.loads(row["lesson"])["refined"]
                required = {("knowledge_search", 1)}
                if refined:
                    required.add(("knowledge_search", 2))
                covered = required <= observed and (key == "local" or any(tool == key for tool, _ in observed))
                status = "verified" if record["successes"] and covered else "live_validated"
                db.execute("""UPDATE learning_records SET verification=?,confidence=?,successes=successes+1,
                    last_success=?,updated=? WHERE id=?""",
                           (status, 0.9 if status == "verified" else 0.75, _now(), _now(), row["id"]))
                if record["active"]:
                    self._gap(db, key, row["context"], "Observed source match", status)
            elif mode == "live" and result in {"failed", "no_match"}:
                status = ("degraded" if record["verification"] in {"verified", "live_validated", "degraded"}
                          and record["failures"] >= 1 else record["verification"])
                db.execute("""UPDATE learning_records SET verification=?,failures=failures+1,
                    confidence=max(0.25,confidence-0.08),updated=? WHERE id=?""", (status, _now(), row["id"]))
                if record["active"]:
                    self._gap(db, key, row["context"], "Live attempt had no verified match", "pending")
            return result

    async def trial(self, identifier, mode, registry, *, topic="", runner=None,
                    public=False, idle=lambda: True, automatic=False):
        row = await asyncio.to_thread(self._row, identifier)
        procedure, error = self.validate(row, registry)
        if error:
            return error
        if mode == "dry":
            return json.dumps({"mode": "dry-run", **procedure}, ensure_ascii=False, indent=2)
        if row["verification"] == "deprecated":
            return "This skill version is deprecated."
        if mode not in {"mock", "live"} or not idle():
            return "Skill testing is paused while Sierra is busy."
        if mode == "live":
            if not runner or not _safe_topic(topic, self.safe):
                return "Enter a short, non-sensitive lookup topic."
            if row["verification"] == "degraded":
                return "Live reuse is suspended for this degraded version. Inspect its history and validate a revision."
            if row["verification"] not in {"mock_validated", "live_validated", "verified"}:
                return "Run a successful mock test for this version first."
            if row["key"] != "local" and (not public or _PRIVATE.search(topic)):
                return "A public fallback requires explicit public-query authorization and a public topic."
        trial = await asyncio.to_thread(self._reserve, identifier, mode, automatic)
        if trial is None:
            return "Skill trials are disabled, busy, or at the daily limit."

        async def checkpoint():
            return idle() and bool(await asyncio.to_thread(self._running, trial))

        started = monotonic()
        evidence = references = []
        try:
            result, evidence, references = await asyncio.wait_for(
                self._mock(procedure, checkpoint) if mode == "mock" else
                self._execute(procedure, topic, runner, checkpoint), timeout=50,
            )
            if not await checkpoint():
                result = "cancelled"
        except asyncio.CancelledError:
            await asyncio.to_thread(self._finish, trial, row, mode, "cancelled", evidence, 0)
            raise
        except asyncio.TimeoutError:
            result = "failed"
            evidence = [{"outcome": "trial_timeout"}]
        except (OSError, sqlite3.Error, ValueError, TypeError):
            result = "failed"
            evidence = [{"outcome": "runner_unavailable"}]
        result = await asyncio.to_thread(self._finish, trial, row, mode, result, evidence,
                                         round((monotonic() - started) * 1000))
        label = "Mock validation" if mode == "mock" else "Live execution"
        return f"{label}: {result}." + ("\n" + "\n".join(references) if result == "passed" and references else "")

    def next_idle(self):
        with self.learning._db() as db:
            if not (self.learning._setting(db, "enabled", 1) and self.learning._setting(db, "skills_idle", 0)):
                return None
            row = db.execute("""SELECT id FROM learning_records WHERE category='skill' AND active=1
                AND verification='candidate' ORDER BY id LIMIT 1""").fetchone()
            return row["id"] if row else None

    def command(self, text):
        match = COMMAND.fullmatch(text.strip())
        if not match:
            return None
        kind, argument = match[1].casefold(), match[2] or ""
        if argument.casefold().startswith("propose "):
            return self.discover(argument[8:].strip(), explicit=True)
        with self.learning._db() as db:
            setting = self.learning._setting
            if kind == "skills" and not argument:
                rows = db.execute("""SELECT id,context,version,verification,active,successes,failures,last_success
                    FROM learning_records WHERE category='skill' ORDER BY id DESC LIMIT 12""")
                return json.dumps([dict(row) for row in rows], indent=2)
            if argument.casefold() == "gaps":
                return json.dumps([dict(row) for row in db.execute("SELECT * FROM skill_gaps ORDER BY updated DESC")], indent=2)
            if argument.casefold() == "status":
                count = db.execute("SELECT count(*) FROM skill_trials WHERE started>=?", (_now(days=-1),)).fetchone()[0]
                state = "on" if setting(db, "enabled", 1) and setting(db, "skills_idle", 0) else "off"
                return f"Idle skill testing is {state}. Trials in the last 24 hours: {count}/{setting(db, 'skills_budget', 3)}."
            if argument.casefold() in {"on", "off", "cancel"}:
                action = argument.casefold()
                if action != "cancel":
                    db.execute("INSERT OR REPLACE INTO learning_settings VALUES('skills_idle',?)", (action == "on",))
                if action != "on":
                    db.execute("UPDATE skill_trials SET status='cancelled' WHERE status='running'")
                return "Idle skill testing enabled." if action == "on" else "Active skill tests cancelled."
            if budget := re.fullmatch(r"budget ([1-9]|12|11|10)", argument, re.I):
                db.execute("INSERT OR REPLACE INTO learning_settings VALUES('skills_budget',?)", (int(budget[1]),))
                return "Skill trial budget updated."
            if action := re.fullmatch(r"(inspect|history|rollback|delete|revise|deprecate) ([0-9]{1,18})", argument, re.I):
                verb, identifier = action[1].casefold(), int(action[2])
                db.execute("BEGIN IMMEDIATE")
                row = db.execute("SELECT * FROM learning_records WHERE category='skill' AND id=?", (identifier,)).fetchone()
                if not row:
                    return "No skill with that ID."
                if verb == "inspect":
                    return json.dumps({**dict(row), "lesson": json.loads(row["lesson"])}, indent=2)
                if verb == "history":
                    versions = db.execute("""SELECT id,version,verification,active FROM learning_records
                        WHERE category='skill' AND key=? ORDER BY version DESC""", (row["key"],))
                    trials = db.execute("""SELECT * FROM skill_trials WHERE record_id IN (
                        SELECT id FROM learning_records WHERE category='skill' AND key=?)
                        ORDER BY id DESC LIMIT 10""", (row["key"],))
                    return json.dumps({"versions": [dict(v) for v in versions], "trials": [dict(t) for t in trials]}, indent=2)
                if verb == "delete":
                    db.execute("""UPDATE skill_trials SET status='cancelled' WHERE status='running' AND
                        record_id IN (SELECT id FROM learning_records WHERE category='skill' AND key=?)""", (row["key"],))
                    db.execute("""DELETE FROM meta_feedback WHERE record IN
                        (SELECT id FROM learning_records WHERE category='skill' AND key=?)""", (row["key"],))
                    db.execute("DELETE FROM learning_records WHERE category='skill' AND key=?", (row["key"],))
                    db.execute("DELETE FROM skill_gaps WHERE key=?", (row["key"],))
                    return "Skill and versions deleted. Daily trial counters remain."
                if verb == "deprecate":
                    db.execute("UPDATE learning_records SET verification='deprecated',updated=? WHERE id=?", (_now(), identifier))
                    return "Skill version deprecated."
                if verb == "rollback":
                    if row["verification"] not in {"mock_validated", "live_validated", "verified"}:
                        return "Only a validated version can be activated."
                    current = db.execute("""SELECT verification FROM learning_records WHERE category='skill'
                        AND key=? AND active=1""", (row["key"],)).fetchone()
                    if (current and current["verification"] in {"verified", "live_validated"}
                            and row["verification"] == "mock_validated"):
                        return "This replacement still needs a live-validated result."
                    db.execute("UPDATE learning_records SET active=0 WHERE category='skill' AND key=?", (row["key"],))
                    db.execute("UPDATE learning_records SET active=1,updated=? WHERE id=?", (_now(), identifier))
                    return f"Activated skill version {identifier}."
                previous = json.loads(row["lesson"])
                candidate = plan(row["key"], refined=not previous["refined"])
                encoded = json.dumps(candidate, sort_keys=True)
                existing = db.execute("SELECT id FROM learning_records WHERE category='skill' AND key=? AND lesson=?",
                                      (row["key"], encoded)).fetchone()
                if existing:
                    return f"Equivalent version already exists as skill {existing['id']}."
                version = db.execute("SELECT max(version)+1 FROM learning_records WHERE category='skill' AND key=?",
                                     (row["key"],)).fetchone()[0]
                new = db.execute("""INSERT INTO learning_records
                    (category,key,lesson,context,source,verification,confidence,created,updated,version,active)
                    VALUES('skill',?,?,?,?,'candidate',0.35,?,?,?,0)""",
                                 (row["key"], encoded, candidate["name"], f"Revision of {identifier}", _now(), _now(), version))
                return f"Candidate version {new.lastrowid} created for comparison."
        return ("Use learning skills, learning skill gaps/status/on/off/cancel, "
                "learning skill propose <objective>, learning skill inspect/history/revise/rollback/deprecate/delete <id>, "
                "learning skill test <id> [dry], or learning skill run <id> [public:] <topic>.")


def relevant(row, query):
    key = identify(query)
    return key == row["key"] and row["verification"] in {"mock_validated", "live_validated", "verified"}


def recall_payload(row):
    body = json.loads(row["lesson"])
    return {"category": "skill", "context": row["context"], "verification": row["verification"],
            "lesson": {"objective": body["objective"], "steps": body["steps"],
                       "verification": body["verification"], "permissions": body["permissions"]},
            "source": row["source"]}
