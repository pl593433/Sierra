"""Local capability assessments and an authorization gate for measured changes."""

from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
import re
import sqlite3
from time import monotonic

from memory import meta_learning as meta, procedural


COMMAND = re.compile(r"learning (capabilities|capability|improvements|improvement)(?:\s+(.*))?", re.I)
TOOL = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,79}")
SCHEMA = """
CREATE TABLE IF NOT EXISTS capability_registry (
    name TEXT PRIMARY KEY, properties TEXT NOT NULL, status TEXT NOT NULL, assessed TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS capability_gaps (
    key TEXT PRIMARY KEY, category TEXT NOT NULL, priority INTEGER NOT NULL,
    evidence TEXT NOT NULL, status TEXT NOT NULL, first_seen TEXT NOT NULL, last_seen TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS improvement_jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, mode TEXT NOT NULL,
    status TEXT NOT NULL, started TEXT NOT NULL, summary TEXT
);
CREATE TABLE IF NOT EXISTS improvement_proposals (
    id INTEGER PRIMARY KEY AUTOINCREMENT, gap TEXT NOT NULL, category TEXT NOT NULL,
    plan TEXT NOT NULL, evidence TEXT NOT NULL, status TEXT NOT NULL,
    created TEXT NOT NULL, updated TEXT NOT NULL, review_id INTEGER,
    applied_version INTEGER, reverted_version INTEGER, authorization TEXT,
    sample_floor INTEGER, feedback_floor INTEGER, monitoring TEXT
);
CREATE INDEX IF NOT EXISTS improvement_gap ON improvement_proposals(gap,id DESC);
CREATE TABLE IF NOT EXISTS improvement_audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT, proposal INTEGER NOT NULL,
    action TEXT NOT NULL, actor TEXT NOT NULL, detail TEXT NOT NULL, created TEXT NOT NULL
);
"""


def _now(**delta):
    return (datetime.now(timezone.utc) + timedelta(**delta)).isoformat(timespec="seconds")


def _encode(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False)


def _report(value):
    return json.dumps(value, ensure_ascii=False, indent=2)


def _supported(evidence):
    try:
        return (evidence["decision"] == "supported" and evidence["cases"] >= 12
                and meta.valid_config(evidence["candidate"])
                and all(meta._improves(evidence[f"{stage}_before"], evidence[f"{stage}_after"])
                        for stage in ("development", "holdout")))
    except (KeyError, TypeError, ValueError):
        return False


def _design(category):
    common = {
        "root_cause": None,
        "risk": "review_only",
        "expected_benefit": None,
        "rollback": "No runtime change in this proposal.",
    }
    if category == "C":
        return {
            **common, "problem": "Explicit retrieval feedback identifies irrelevant or incorrect selections.",
            "change": "Evaluate a smaller or more evidence-sensitive retrieval selection.",
            "affected": ["Learning retrieval"], "requires": ["12 distinct labeled cohorts"],
            "authorization": "Typed proposal approval or enabled bounded adaptation",
            "risk": "bounded_local_configuration", "complexity": "allowlisted parameter change",
            "validation": "Phase 5 development and held-out replay of explicit feedback",
            "acceptance": "Keep useful baseline selections, reduce adverse selections, and stay within the existing context budget.",
            "rollback": "Restore the saved previous configuration if this revision is still current.",
        }
    if category == "B":
        return {
            **common, "problem": "A previously used lookup skill has degraded.",
            "change": "Inspect failed steps and compare a separate procedural candidate using existing skill tests.",
            "affected": ["Skill library"], "requires": ["Registered read-only tools", "Comparable task evidence"],
            "authorization": "Human review; existing skill permissions still apply",
            "complexity": "depends on the failed step",
            "validation": "Mock known failures and compare authorized live evidence when available",
            "acceptance": "Demonstrate safe branch coverage and comparable outcomes before replacing the existing version.",
        }
    return {
        **common, "problem": "Repeated supported lookups failed with the same recorded outcome.",
        "change": "Review the registered tool's input contract and add a focused reproduction based on the recorded outcome.",
        "affected": ["Tool input validation or lookup handling"],
        "requires": ["Human or authorized coding-agent inspection"],
        "authorization": "Approve this proposal for human handoff; separate authorization for any code change",
        "complexity": "unknown until inspection",
        "validation": "An isolated reproduction and targeted regression test",
        "acceptance": "Verify the failure cause and preserve existing authorization checks.",
    }


class Improvement:
    def __init__(self, learning):
        self.learning = learning

    def _enabled(self, db):
        return bool(self.learning._setting(db, "improvement_enabled", 0))

    def enabled(self):
        if not self.learning.path.is_file():
            return False
        with self.learning._db() as db:
            return self._enabled(db) and bool(self.learning._setting(db, "enabled", 1))

    def assessment_due(self):
        with self.learning._db() as db:
            interval = self.learning._setting(db, "improvement_interval", 12)
            return (self._enabled(db) and not db.execute("""SELECT 1 FROM improvement_jobs
                    WHERE kind='assessment' AND started>=?""", (_now(hours=-interval),)).fetchone())

    def _audit(self, db, proposal, action, actor, detail):
        db.execute("INSERT INTO improvement_audit(proposal,action,actor,detail,created) VALUES(?,?,?,?,?)",
                   (proposal, action, actor, _encode(detail), _now()))

    def _inventory(self, db, inventory):
        if inventory is None:
            return
        observations = {}
        for row in db.execute("""SELECT dimension,outcome,sum(observations) AS total FROM meta_metrics
            WHERE strategy='experience' AND day>=? GROUP BY dimension,outcome""", (_now(days=-6)[:10],)):
            observations.setdefault(row["dimension"], {})[row["outcome"]] = row["total"]
        names = set()
        for name, raw in inventory.items():
            if not TOOL.fullmatch(name):
                continue
            names.add(name)
            # These are static adapter labels, never tool descriptions or user data.
            kind = raw.get("origin")
            origin = kind if kind in {"builtin", "action", "plugin", "google", "productivity"} else "unknown"
            counts = observations.get(name, {})
            passes = counts.get("verified_result", 0)
            task_failures = sum(counts.get(cause, 0) for cause in ("no_match", "invalid_input", "unknown"))
            dependency = "missing_local_index" if raw.get("available") is False and name == "knowledge_search" else None
            status = ("unavailable" if raw.get("available") is False else
                      "degraded" if task_failures >= 3 and task_failures > passes else
                      "verified" if passes else "untested")
            properties = {
                "origin": origin, "registered": True, "missing_dependency": dependency,
                "category": ("indexed_reference" if name == "knowledge_search" else "public_reference"
                             if name in {"wikipedia", "open_library"} else "system_observation"
                             if name == "system_status" else origin),
                "permission": "Google service scope and desktop confirmation when required" if origin == "google"
                else "Existing connection and tool authorization" if origin in {"plugin", "productivity"}
                else "Existing tool and operating-system authorization",
                "recent_observations_7d": counts or None,
            }
            db.execute("""INSERT INTO capability_registry VALUES(?,?,?,?)
                ON CONFLICT(name) DO UPDATE SET properties=excluded.properties,
                    status=excluded.status,assessed=excluded.assessed""", (name, _encode(properties), status, _now()))
        for row in db.execute("SELECT name,properties FROM capability_registry").fetchall():
            if row["name"] not in names:
                props = json.loads(row["properties"])
                props["registered"] = False
                db.execute("UPDATE capability_registry SET status='unavailable',properties=?,assessed=? WHERE name=?",
                           (_encode(props), _now(), row["name"]))

    def capabilities(self, inventory=None, selector=""):
        with self.learning._db() as db:
            self._inventory(db, inventory)
            rows = db.execute("""SELECT * FROM capability_registry WHERE (?='' OR name=?)
                ORDER BY (status='degraded') DESC,name LIMIT 32""", (selector, selector))
            tools = [{"name": r["name"], "status": r["status"], "assessed": r["assessed"],
                      **json.loads(r["properties"])} for r in rows]
            names = {row["name"] for row in db.execute("SELECT name,properties FROM capability_registry WHERE status!='unavailable'")
                     if json.loads(row["properties"])["registered"]}
            skills = []
            if not selector:
                for row in db.execute("""SELECT * FROM learning_records WHERE category='skill' AND active=1
                    ORDER BY id DESC LIMIT 12"""):
                    plan, unavailable = procedural.Skills.validate(row, names.__contains__)
                    skills.append({"id": row["id"], "name": row["context"], "status": row["verification"] if plan else "unavailable",
                                   "condition": unavailable, "verified_uses": row["successes"], "failed_uses": row["failures"]})
            counts = dict(db.execute("SELECT status,count(*) FROM capability_registry GROUP BY status"))
            return _report({"tools": tools, "counts": counts, "active_skills": skills,
                            "accuracy_of_answers": None, "permission_checks": "Performed by the existing tool at execution"})

    def _reserve(self, kind, automatic):
        with self.learning._db() as db:
            db.execute("BEGIN IMMEDIATE")
            setting = self.learning._setting
            if not setting(db, "enabled", 1) or (automatic and not self._enabled(db)):
                return None
            db.execute("UPDATE improvement_jobs SET status='cancelled' WHERE status='running' AND started<?", (_now(minutes=-2),))
            if db.execute("SELECT 1 FROM improvement_jobs WHERE status='running'").fetchone():
                return None
            if (db.execute("SELECT 1 FROM knowledge_gaps WHERE status='running' AND updated>=?",
                           (_now(minutes=-2),)).fetchone()
                    or db.execute("SELECT 1 FROM skill_trials WHERE status='running' AND started>=?",
                                  (_now(minutes=-2),)).fetchone()):
                return None
            used = db.execute("SELECT count(*) FROM improvement_jobs WHERE kind=? AND started>=?",
                              (kind, _now(days=-1))).fetchone()[0]
            if used >= (2 if kind == "assessment" else 3):
                return None
            if kind == "assessment":
                interval = setting(db, "improvement_interval", 12)
                if automatic and db.execute("SELECT 1 FROM improvement_jobs WHERE kind=? AND started>=?",
                                            (kind, _now(hours=-interval))).fetchone():
                    return None
            return db.execute("INSERT INTO improvement_jobs(kind,mode,status,started) VALUES(?,?,'running',?)",
                              (kind, "idle" if automatic else "manual", _now())).lastrowid

    def _running(self, job):
        with closing(sqlite3.connect(self.learning.path, timeout=0.25)) as db:
            return bool(db.execute("SELECT 1 FROM improvement_jobs WHERE id=? AND status='running'", (job,)).fetchone())

    def _gap(self, db, key, category, priority, evidence, status):
        now = _now()
        db.execute("""INSERT INTO capability_gaps VALUES(?,?,?,?,?,?,?)
            ON CONFLICT(key) DO UPDATE SET priority=excluded.priority,evidence=excluded.evidence,
                status=excluded.status,last_seen=excluded.last_seen""",
                   (key, category, priority, _encode(evidence), status, now, now))
        if status != "actionable":
            return None
        previous = db.execute("SELECT id,status,evidence FROM improvement_proposals WHERE gap=? ORDER BY id DESC LIMIT 1",
                              (key,)).fetchone()
        if previous:
            if previous["status"] in {"proposed", "deferred", "awaiting_authorization"}:
                return previous["id"]
            if previous["evidence"] == _encode(evidence) or previous["status"] in {"approved", "applied"}:
                return None
        identifier = db.execute("""INSERT INTO improvement_proposals
            (gap,category,plan,evidence,status,created,updated) VALUES(?,?,?,?,'proposed',?,?)""",
                                (key, category, _encode(_design(category)), _encode(evidence), now, now)).lastrowid
        self._audit(db, identifier, "proposed", "evidence_review", {"gap": key, "priority": priority})
        return identifier

    def review(self, inventory=None, *, automatic=False, idle=lambda: True):
        if not idle() or (job := self._reserve("assessment", automatic)) is None:
            return "No assessment started. Sierra is busy, disabled, or at the review limit."
        with self.learning._db() as db:
            db.execute("BEGIN IMMEDIATE")
            if not idle() or not self._running(job) or not self.learning._setting(db, "enabled", 1):
                db.execute("UPDATE improvement_jobs SET status='cancelled' WHERE id=?", (job,))
                return "Capability assessment cancelled."
            self._inventory(db, inventory)
            feedback = db.execute("""SELECT count(*) AS labels,count(DISTINCT sample) AS samples,max(id) AS latest
                FROM meta_feedback WHERE label IN ('irrelevant','incorrect') AND created>=?""", (_now(days=-7),)).fetchone()
            if feedback["samples"] >= 2:
                self._gap(db, "retrieval_feedback", "C", 70 + min(feedback["samples"], 20), dict(feedback), "actionable")
            for row in db.execute("""SELECT dimension,outcome,sum(observations) AS count FROM meta_metrics
                WHERE strategy='experience' AND day>=? AND outcome IN ('permission','unavailable','no_match','invalid_input')
                GROUP BY dimension,outcome HAVING sum(observations)>=2 ORDER BY count DESC LIMIT 12""",
                                  (_now(days=-6)[:10],)).fetchall():
                name, outcome, count = row
                if not TOOL.fullmatch(name):
                    continue
                restriction = outcome in {"permission", "unavailable"}
                self._gap(db, f"tool:{name}:{outcome}", "D", 20 + min(count, 20), dict(row),
                          "restricted" if restriction else "actionable")
            for row in db.execute("""SELECT id,key,failures,successes FROM learning_records
                WHERE category='skill' AND active=1 AND verification='degraded' LIMIT 8""").fetchall():
                self._gap(db, f"skill:{row['id']}", "B", 55, dict(row), "actionable")
            active = [row["id"] for row in db.execute("""SELECT p.id FROM improvement_proposals p
                JOIN capability_gaps g ON g.key=p.gap WHERE p.status IN ('proposed','deferred','awaiting_authorization')
                ORDER BY g.priority DESC,p.id DESC LIMIT 10""")]
            monitoring = {row["id"]: self._save_monitor(db, row) for row in db.execute("""
                SELECT * FROM improvement_proposals WHERE status='applied' ORDER BY id DESC LIMIT 4
            """).fetchall()}
            if not idle():
                db.rollback()
                db.execute("UPDATE improvement_jobs SET status='cancelled' WHERE id=? AND status='running'", (job,))
                return "Capability assessment cancelled."
            summary = {"assessment": job, "open_proposals_by_priority": active,
                       "post_change_monitoring": monitoring, "response_relevance_and_accuracy": "No direct measurement",
                       "observations": "See learning metrics for measured strategy outcomes, latency, and source reservations."}
            db.execute("UPDATE improvement_jobs SET status='completed',summary=? WHERE id=? AND status='running'",
                       (_encode(summary), job))
        return _report(summary)

    def test(self, identifier, *, automatic=False, idle=lambda: True):
        with self.learning._db() as db:
            proposal = db.execute("SELECT * FROM improvement_proposals WHERE id=?", (identifier,)).fetchone()
            if not proposal or proposal["status"] not in {"proposed", "deferred"}:
                return "There is no proposal awaiting evaluation with that ID."
            if proposal["category"] != "C":
                return "This proposal needs human evaluation. No workflow or software changes were run."
        if not idle() or (job := self._reserve("validation", automatic)) is None:
            return "No evaluation started. Sierra is busy or adaptive evaluation is disabled."
        started = monotonic()

        def checkpoint():
            return monotonic() - started < 15 and idle() and self._running(job)

        try:
            message = self.learning.meta.review(idle=checkpoint, preview=True)
            compared = json.loads(message) if message.startswith("{") else None
            with self.learning._db() as db:
                db.execute("BEGIN IMMEDIATE")
                if not checkpoint():
                    db.execute("UPDATE improvement_jobs SET status='cancelled' WHERE id=?", (job,))
                    return "Improvement evaluation cancelled."
                if compared:
                    state = {"supported": "awaiting_authorization", "insufficient_evidence": "deferred"}.get(
                        compared["decision"], "rejected")
                    changed = db.execute("""UPDATE improvement_proposals SET status=?,review_id=?,updated=?
                        WHERE id=? AND status IN ('proposed','deferred')""", (state, compared["review"], _now(), identifier))
                    if changed.rowcount:
                        self._audit(db, identifier, "evaluated", "historical_replay",
                                    {"review": compared["review"], "decision": compared["decision"]})
                db.execute("UPDATE improvement_jobs SET status='completed' WHERE id=? AND status='running'", (job,))
            return message
        except (OSError, sqlite3.Error, ValueError, KeyError):
            with self.learning._db() as db:
                db.execute("UPDATE improvement_jobs SET status='failed' WHERE id=? AND status='running'", (job,))
            return "Improvement evaluation could not complete."

    def approve(self, identifier, *, automatic=False, generation=None, idle=lambda: True):
        if not idle():
            return "Approval deferred while Sierra is busy."
        with self.learning._db() as db:
            db.execute("BEGIN IMMEDIATE")
            if not idle():
                return "Approval deferred while Sierra is busy."
            if not self.learning._setting(db, "enabled", 1) or (automatic and (
                not self._enabled(db) or generation != self.learning._setting(db, "improvement_generation", 0)
            )):
                return "Adaptive improvement is disabled."
            proposal = db.execute("SELECT * FROM improvement_proposals WHERE id=?", (identifier,)).fetchone()
            if not proposal:
                return "No proposal with that ID."
            actor = "enabled_bounded_adaptation" if automatic else "typed_proposal_approval"
            if proposal["category"] in {"B", "D"}:
                if automatic or proposal["status"] != "proposed":
                    return "This proposal needs specific human approval for handoff."
                db.execute("UPDATE improvement_proposals SET status='approved',authorization=?,updated=? WHERE id=?",
                           (actor, _now(), identifier))
                self._audit(db, identifier, "handoff_approved", actor, {"scope": "recommendation_only"})
                return "Handoff approved. No workflow, software, or permissions were changed."
            if proposal["category"] != "C" or proposal["status"] != "awaiting_authorization":
                return "A supported evaluation is required before approval."
            review = db.execute("SELECT mode,status,evaluation FROM meta_reviews WHERE id=?", (proposal["review_id"],)).fetchone()
            if not review or review["mode"] != "improvement_preview" or review["status"] != "evaluated":
                return "The proposal has no completed preview."
            try:
                evidence = json.loads(review["evaluation"])
            except (TypeError, ValueError):
                return "The saved evaluation is invalid."
            revision, current = meta.configuration(db)
            if not _supported(evidence):
                return "The proposal contains an unsupported configuration."
            candidate = evidence["candidate"]
            if revision != evidence.get("baseline_revision") or current != evidence.get("baseline"):
                db.execute("UPDATE improvement_proposals SET status='deferred',updated=? WHERE id=?", (_now(), identifier))
                self._audit(db, identifier, "stale_baseline", actor, {"current_revision": revision})
                return "The retrieval baseline changed. Re-evaluate this proposal."
            if candidate == current or candidate["record_limit"] > current["record_limit"]:
                return "The proposal is outside the allowed change bounds."
            version = db.execute("""INSERT INTO meta_configuration(created,previous,current,reason,review_id)
                VALUES(?,?,?,?,?)""", (_now(), _encode(current), _encode(candidate),
                                      f"Phase 6 proposal {identifier}: {actor}", proposal["review_id"])).lastrowid
            sample = db.execute("SELECT coalesce(max(id),0) FROM meta_retrievals").fetchone()[0]
            feedback = db.execute("SELECT coalesce(max(id),0) FROM meta_feedback").fetchone()[0]
            db.execute("""UPDATE improvement_proposals SET status='applied',authorization=?,applied_version=?,
                sample_floor=?,feedback_floor=?,updated=? WHERE id=?""", (actor, version, sample, feedback, _now(), identifier))
            self._audit(db, identifier, "applied", actor, {"revision": version, "previous_revision": revision,
                                                          "preview": proposal["review_id"]})
            return f"Applied proposal {identifier} as retrieval configuration {version}."

    def rollback(self, identifier):
        with self.learning._db() as db:
            db.execute("BEGIN IMMEDIATE")
            proposal = db.execute("SELECT status,applied_version FROM improvement_proposals WHERE id=?", (identifier,)).fetchone()
            revision, current = meta.configuration(db)
            if not proposal or proposal["status"] != "applied" or not revision or revision != proposal["applied_version"]:
                return "This proposal is not the current applied configuration."
            prior = json.loads(db.execute("SELECT previous FROM meta_configuration WHERE id=?", (revision,)).fetchone()[0])
            if not meta.valid_config(prior):
                return "The saved rollback target is invalid."
            version = db.execute("""INSERT INTO meta_configuration(created,previous,current,reason,restored_id)
                VALUES(?,?,?,?,?)""", (_now(), _encode(current), _encode(prior), f"Rollback of proposal {identifier}", revision)).lastrowid
            db.execute("UPDATE improvement_proposals SET status='reverted',reverted_version=?,updated=? WHERE id=?",
                       (version, _now(), identifier))
            self._audit(db, identifier, "reverted", "typed_proposal_rollback", {"revision": version, "restores_previous_of": revision})
            return f"Proposal {identifier} reverted as retrieval configuration {version}."

    @staticmethod
    def _monitor(db, proposal):
        if not proposal["applied_version"]:
            return None
        version = db.execute("SELECT previous,current FROM meta_configuration WHERE id=?", (proposal["applied_version"],)).fetchone()
        samples = {}
        for row in db.execute("""SELECT r.id,r.candidates,r.budget,r.selected,f.record,f.label
            FROM meta_retrievals r JOIN meta_feedback f ON f.sample=r.id
            WHERE r.id>? AND f.id>? AND r.config_revision=? ORDER BY r.id,f.id LIMIT 240""",
                              (proposal["sample_floor"], proposal["feedback_floor"], str(proposal["applied_version"]))):
            case = samples.setdefault(row["id"], {"candidates": row["candidates"], "budget": row["budget"],
                                                  "selected": row["selected"], "labels": []})
            case["labels"].append((row["record"], row["label"]))
        if not version or len(samples) < 6:
            return {"status": "inconclusive", "labeled_samples": len(samples), "minimum": 6}
        prior = json.loads(version["previous"])
        baseline = meta._score(tuple(samples.values()), prior)
        actual = {"positive_kept": 0, "negative_selected": 0, "lost_baseline_positive": 0, "context_chars": 0}
        for sample in samples.values():
            items = json.loads(sample["candidates"])
            before = set(meta.select(items, prior, sample["budget"]))
            selected = set(json.loads(sample["selected"]))
            actual["context_chars"] += sum(item["size"] for item in items if item["id"] in selected)
            for record, label in sample["labels"]:
                if label in {"useful", "missed"}:
                    actual["positive_kept"] += record in selected
                    actual["lost_baseline_positive"] += record in before and record not in selected
                else:
                    actual["negative_selected"] += record in selected
        regression = (actual["lost_baseline_positive"] >= 2 or
                      actual["negative_selected"] >= baseline["negative_selected"] + 2)
        improvement = (baseline["positive_labels"] >= 2 and baseline["negative_labels"] >= 2
                       and actual["lost_baseline_positive"] == 0 and actual["context_chars"] <= baseline["context_chars"]
                       and actual["negative_selected"] + 2 <= baseline["negative_selected"])
        return {"status": "regression_signal" if regression else "favorable_signal" if improvement else "inconclusive",
                "labeled_samples": len(samples), "baseline_replay": baseline, "observed_selection": actual,
                "recommendation": "Review rollback; no automatic rollback was applied." if regression else None}

    def _save_monitor(self, db, proposal):
        result = self._monitor(db, proposal)
        if result is not None and _encode(result) != proposal["monitoring"]:
            prior = json.loads(proposal["monitoring"]) if proposal["monitoring"] else {}
            db.execute("UPDATE improvement_proposals SET monitoring=? WHERE id=?", (_encode(result), proposal["id"]))
            if result["status"] != prior.get("status"):
                self._audit(db, proposal["id"], "post_change_monitoring", "observed_feedback", result)
        return result

    def cycle(self, inventory, idle):
        with self.learning._db() as db:
            generation = self.learning._setting(db, "improvement_generation", 0)
        result = self.review(inventory, automatic=True, idle=idle)
        if not result.startswith("{"):
            return result
        for identifier in json.loads(result)["open_proposals_by_priority"]:
            with self.learning._db() as db:
                row = db.execute("SELECT category,status FROM improvement_proposals WHERE id=?", (identifier,)).fetchone()
            if row and row["category"] == "C":
                if row["status"] != "awaiting_authorization":
                    self.test(identifier, automatic=True, idle=idle)
                return self.approve(identifier, automatic=True, generation=generation, idle=idle)
        return result

    def command(self, text, *, inventory=None, idle=lambda: True):
        match = COMMAND.fullmatch(text.strip())
        if not match:
            return None
        verb, arg = match[1].casefold(), (match[2] or "").strip()
        if verb == "capabilities" and (not arg or TOOL.fullmatch(arg)):
            return self.capabilities(inventory, arg)
        if verb == "improvement" and arg.casefold() == "review":
            return self.review(inventory, idle=idle)
        operation = re.fullmatch(r"(inspect|test|approve|reject|rollback|delete) ([0-9]{1,18})", arg, re.I)
        if verb == "improvement" and operation:
            action, identifier = operation[1].casefold(), int(operation[2])
            if action == "test":
                return self.test(identifier, idle=idle)
            if action == "approve":
                return self.approve(identifier, idle=idle)
            if action == "rollback":
                return self.rollback(identifier)
            with self.learning._db() as db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute("SELECT * FROM improvement_proposals WHERE id=?", (identifier,)).fetchone()
                if not row:
                    return "No proposal with that ID."
                if action == "inspect":
                    review = db.execute("SELECT evaluation FROM meta_reviews WHERE id=?", (row["review_id"],)).fetchone()
                    return _report({**dict(row), "plan": json.loads(row["plan"]), "evidence": json.loads(row["evidence"]),
                                    "evaluation": json.loads(review[0]) if review and review[0] else None,
                                    "monitoring": self._save_monitor(db, row)})
                if action == "reject" and row["status"] in {"proposed", "deferred", "awaiting_authorization"}:
                    db.execute("UPDATE improvement_proposals SET status='rejected',updated=? WHERE id=?", (_now(), identifier))
                    self._audit(db, identifier, "rejected", "typed_user", {})
                    return "Proposal rejected."
                if action == "delete" and row["status"] != "applied":
                    db.execute("DELETE FROM improvement_proposals WHERE id=?", (identifier,))
                    self._audit(db, identifier, "record_removed", "typed_user", {"status": row["status"]})
                    return "Proposal removed. Transition audit and configuration history retained."
                return "This proposal state cannot be changed with that command."
        with self.learning._db() as db:
            if verb == "capability" and arg.casefold() == "gaps":
                return _report([dict(row) for row in db.execute("SELECT * FROM capability_gaps ORDER BY priority DESC LIMIT 15")])
            if verb == "improvements" and not arg:
                return _report([dict(row) for row in db.execute("""SELECT p.id,p.category,p.gap,p.status,g.priority,p.applied_version
                    FROM improvement_proposals p JOIN capability_gaps g ON g.key=p.gap
                    ORDER BY g.priority DESC,p.id DESC LIMIT 15""")])
            if verb == "improvement" and arg.casefold() == "history":
                return _report([dict(row) for row in db.execute("SELECT * FROM improvement_audit ORDER BY id DESC LIMIT 20")])
            if verb == "improvement" and arg.casefold() == "status":
                return _report({"adaptive": self._enabled(db), "interval_hours": self.learning._setting(db, "improvement_interval", 12),
                                "assessment_limit_24h": 2, "validation_budget": "Shared Phase 5 review limit",
                                "config_revision": meta.configuration(db)[0]})
            if verb == "improvement" and arg.casefold() in {"on", "off", "cancel"}:
                action = arg.casefold()
                if action != "cancel":
                    db.execute("INSERT OR REPLACE INTO learning_settings VALUES('improvement_enabled',?)", (action == "on",))
                if action != "on":
                    db.execute("UPDATE improvement_jobs SET status='cancelled' WHERE status='running'")
                    db.execute("""INSERT INTO learning_settings VALUES('improvement_generation',1)
                        ON CONFLICT(name) DO UPDATE SET value=value+1""")
                return ("Idle reviews and bounded retrieval adaptation enabled." if action == "on" else
                        "Improvement cycle disabled." if action == "off" else "Running improvement jobs cancelled.")
            match = re.fullmatch(r"interval (6|12|24)", arg, re.I)
            if verb == "improvement" and match:
                db.execute("INSERT OR REPLACE INTO learning_settings VALUES('improvement_interval',?)", (int(match[1]),))
                return "Idle improvement review interval updated."
        return ("Use learning capabilities [tool], learning capability gaps, learning improvements, "
                "learning improvement review/status/history/on/off/cancel, or "
                "learning improvement inspect/test/approve/reject/rollback/delete <id>.")
