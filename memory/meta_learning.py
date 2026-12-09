"""Bounded, local evaluation of Sierra's learning strategies and retrieval."""

from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import re
from time import monotonic


SCHEMA = """
CREATE TABLE IF NOT EXISTS meta_metrics (
    day TEXT NOT NULL, strategy TEXT NOT NULL, outcome TEXT NOT NULL, dimension TEXT NOT NULL,
    observations INTEGER NOT NULL, timed INTEGER NOT NULL, total_ms REAL NOT NULL,
    PRIMARY KEY(day,strategy,outcome,dimension)
);
CREATE TABLE IF NOT EXISTS meta_retrievals (
    id INTEGER PRIMARY KEY AUTOINCREMENT, signature TEXT NOT NULL UNIQUE,
    created TEXT NOT NULL, budget INTEGER NOT NULL, candidates TEXT NOT NULL, selected TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS meta_feedback (
    id INTEGER PRIMARY KEY AUTOINCREMENT, sample INTEGER NOT NULL, record INTEGER NOT NULL,
    label TEXT NOT NULL, created TEXT NOT NULL, UNIQUE(sample,record)
);
CREATE TABLE IF NOT EXISTS meta_reviews (
    id INTEGER PRIMARY KEY AUTOINCREMENT, started TEXT NOT NULL, mode TEXT NOT NULL,
    status TEXT NOT NULL, cutoff INTEGER NOT NULL DEFAULT 0, evaluation TEXT
);
CREATE TABLE IF NOT EXISTS meta_configuration (
    id INTEGER PRIMARY KEY AUTOINCREMENT, created TEXT NOT NULL,
    previous TEXT NOT NULL, current TEXT NOT NULL, reason TEXT NOT NULL,
    review_id INTEGER, restored_id INTEGER
);
"""
COMMAND = re.compile(r"learning (health|metrics|strategies|mistakes|quality|feedback|meta)(?:\s+(.*))?", re.I)
DEFAULT = {"record_limit": 5, "evidence_penalty": 0}
LIMITS = {"record_limit": (3, 5), "evidence_penalty": (0, 2)}
WEAK_EVIDENCE = {"needs_review", "disputed", "mock_validated", "degraded"}
REGISTRY = {
    "conversation": ("Explicit or natural user statements", "User-reported evidence", "Local rules"),
    "correction": ("Direct correction or version update", "User-reported evidence", "Local rules"),
    "reflection": ("Ambiguous grounded user statements with opt-in", "Grounded user assertion", "Existing Gemini budget"),
    "experience": ("Structured outcomes from supported read-only tools", "Tool-observed", "Existing tool execution"),
    "failure_recovery": ("Changed input followed by a verified match", "Observed association", "Existing tool execution"),
    "knowledge": ("Qualified local or permitted public evidence", "Attributed source", "Research budget"),
    "procedure": ("Candidate and version creation", "Proposed until tested", "Local rules"),
    "skill_mock": ("Synthetic procedural tests", "Simulated", "Skill trial budget"),
    "skill_live": ("Explicit read-only skill execution", "Tool-observed", "Skill trial budget"),
    "retrieval": ("Eligible, scoped learning records", "Selection is observed; usefulness needs feedback", "Local SQLite"),
}
_PATTERNS = {"no_match", "invalid_input", "permission", "unavailable", "unknown"}
_LABELS = {"useful", "irrelevant", "missed", "incorrect"}


def _now(**offset):
    return (datetime.now(timezone.utc) + timedelta(**offset)).isoformat(timespec="seconds")


def metric(db, strategy, outcome, dimension="", ms=None):
    day = _now()[:10]
    db.execute("""DELETE FROM meta_metrics WHERE day<?
        AND NOT EXISTS (SELECT 1 FROM meta_metrics WHERE day=?)""", (_now(days=-30)[:10], day))
    db.execute("""
        INSERT INTO meta_metrics VALUES(?,?,?,?,1,?,?)
        ON CONFLICT(day,strategy,outcome,dimension) DO UPDATE SET
            observations=observations+1, timed=timed+excluded.timed, total_ms=total_ms+excluded.total_ms
    """, (day, strategy, outcome, dimension, int(ms is not None), ms or 0))


def valid_config(value):
    return isinstance(value, dict) and value.keys() == LIMITS.keys() and all(
        type(value[k]) is int and low <= value[k] <= high for k, (low, high) in LIMITS.items()
    )


def configuration(db):
    row = db.execute("SELECT id,current FROM meta_configuration ORDER BY id DESC LIMIT 1").fetchone()
    if row:
        value = json.loads(row["current"])
        if valid_config(value):
            return row["id"], value
    return None, dict(DEFAULT)


def cohort_key(items):
    cohort = json.dumps(sorted(item["id"] for item in items))
    return sha256(cohort.encode()).hexdigest()


def backfill_cohorts(db):
    rows = db.execute("SELECT id,candidates FROM meta_retrievals WHERE cohort IS NULL").fetchall()
    db.executemany("UPDATE meta_retrievals SET cohort=? WHERE id=?",
                   ((cohort_key(json.loads(row["candidates"])), row["id"]) for row in rows))


def select(items, config, budget):
    """Score only already eligible records. Scope and byte budget stay upstream."""
    ordered = sorted(items, key=lambda item: (
        item["score"] - config["evidence_penalty"] * item["weak"],
        item["confidence"], item["successes"], item["updated"],
    ), reverse=True)
    selected = []
    for item in ordered:
        if item["size"] > budget:
            continue
        selected.append(item["id"])
        budget -= item["size"]
        if len(selected) >= config["record_limit"]:
            break
    return selected


def snapshot(db, items, budget, selected, ms, revision=None):
    metric(db, "retrieval", "selected" if selected else "empty", ms=ms)
    if not 1 <= len(items) <= 24:
        return
    ranking = json.dumps(items, sort_keys=True, separators=(",", ":"))
    cohort = cohort_key(items)
    signature = cohort
    # Post-change monitoring needs a fresh observation of the same eligible
    # records. Cohorts already used in replay are excluded by the replay query.
    if revision is not None:
        signature = sha256(f"{signature}:{revision}".encode()).hexdigest()
    db.execute("""INSERT OR IGNORE INTO meta_retrievals
        (signature,created,budget,candidates,selected,config_revision,cohort) VALUES(?,?,?,?,?,?,?)""",
               (signature, _now(), budget, ranking, json.dumps(selected), revision, cohort))
    # Keep the first dated sample and its original selection for each cohort.
    db.execute("""DELETE FROM meta_retrievals WHERE id IN (
        SELECT id FROM meta_retrievals ORDER BY id DESC LIMIT -1 OFFSET 240)""")
    db.execute("DELETE FROM meta_feedback WHERE sample NOT IN (SELECT id FROM meta_retrievals)")


def _score(samples, config, reference=None):
    total = {"positive_kept": 0, "negative_selected": 0, "positive_labels": 0,
             "negative_labels": 0, "context_chars": 0, "cases": len(samples), "lost_baseline_positive": 0}
    for sample in samples:
        items = json.loads(sample["candidates"])
        selected = set(select(items, config, sample["budget"]))
        reference_ids = set(select(items, reference, sample["budget"])) if reference else set()
        total["context_chars"] += sum(item["size"] for item in items if item["id"] in selected)
        for record, label in sample["labels"]:
            if label in {"useful", "missed"}:
                total["positive_labels"] += 1
                total["positive_kept"] += record in selected
                total["lost_baseline_positive"] += record in reference_ids and record not in selected
            else:
                total["negative_labels"] += 1
                total["negative_selected"] += record in selected
    return total


def _improves(before, after):
    # With sparse evidence, protect all positively labeled records; a smaller
    # selection alone never counts as improved relevance.
    return (before["positive_labels"] >= 2 and before["negative_labels"] >= 2
            and after["lost_baseline_positive"] == 0
            and after["positive_kept"] >= before["positive_kept"]
            and before["negative_selected"] - after["negative_selected"] >= 2
            and after["context_chars"] <= before["context_chars"])


def evaluate(samples, baseline):
    result = {"kind": "historical feedback replay", "cases": len(samples), "baseline": baseline}
    if len(samples) < 12:
        return {**result, "decision": "insufficient_evidence", "minimum_cases": 12}
    split = len(samples) // 2
    development, holdout = samples[:split], samples[split:]
    before = _score(development, baseline)
    alternatives = [
        {"record_limit": count, "evidence_penalty": penalty}
        for count in range(LIMITS["record_limit"][0], baseline["record_limit"] + 1)
        for penalty in range(LIMITS["evidence_penalty"][0], LIMITS["evidence_penalty"][1] + 1)
        if {"record_limit": count, "evidence_penalty": penalty} != baseline
    ]
    choices = []
    for candidate in alternatives:
        after = _score(development, candidate, baseline)
        if _improves(before, after):
            distance = sum(abs(candidate[k] - baseline[k]) for k in LIMITS)
            choices.append((after["negative_selected"], -after["positive_kept"], distance, candidate, after))
    if not choices:
        return {**result, "decision": "rejected", "reason": "No proposal improved development replay.",
                "development_before": before, "holdout_cases": len(holdout)}
    _, _, _, candidate, after = min(choices, key=lambda choice: choice[:3])
    validate_before, validate_after = _score(holdout, baseline), _score(holdout, candidate, baseline)
    return {**result, "candidate": candidate,
            "development_before": before, "development_after": after,
            "holdout_before": validate_before, "holdout_after": validate_after,
            "decision": "supported" if _improves(validate_before, validate_after) else "rejected"}


class MetaLearning:
    def __init__(self, learning):
        self.learning = learning

    @staticmethod
    def choose(*, deterministic=None, knowledge=None, procedure=False, reflection=False):
        if deterministic:
            return "correction" if deterministic[0] == "correction" else "conversation"
        if knowledge:
            return "knowledge"
        if procedure:
            return "procedure"
        return "reflection" if reflection else None

    def allow_reflection(self, db):
        if not self.learning._setting(db, "meta_enabled", 0):
            return True
        rows = db.execute("""SELECT outcome,sum(observations) AS total FROM meta_metrics
            WHERE strategy='reflection' AND day>=? GROUP BY outcome""", (_now(days=-6)[:10],))
        counts = {row["outcome"]: row["total"] for row in rows}
        # Skip optional work when recent structured evidence consistently failed
        # validation. The user's existing reflection budget is never raised.
        rejected = counts.get("rejected", 0)
        accepted = counts.get("grounded", 0)
        return rejected < 8 or accepted * 4 >= rejected

    @staticmethod
    def item_quality(db, records):
        if not records:
            return set()
        marks = ",".join("?" for _ in records)
        rows = db.execute(f"""
            SELECT record FROM meta_feedback WHERE record IN ({marks})
            GROUP BY record HAVING sum(label IN ('irrelevant','incorrect'))>=2
                AND sum(label IN ('irrelevant','incorrect'))>sum(label='useful')
        """, records)
        return {row["record"] for row in rows}

    def _feedback(self, record, label, sample_id):
        with self.learning._db() as db:
            if not self.learning._setting(db, "enabled", 1):
                return "Learning is off."
            rows = db.execute("SELECT * FROM meta_retrievals WHERE (? IS NULL OR id=?) ORDER BY id DESC LIMIT 20",
                              (sample_id, sample_id))
            for row in rows:
                included = record in json.loads(row["selected"])
                eligible = any(item["id"] == record for item in json.loads(row["candidates"]))
                if not eligible or included == (label == "missed"):
                    continue
                if db.execute("SELECT 1 FROM meta_feedback WHERE sample=? AND record=?",
                              (row["id"], record)).fetchone():
                    return "Feedback for that record and sample already exists."
                db.execute("INSERT INTO meta_feedback(sample,record,label,created) VALUES(?,?,?,?)",
                           (row["id"], record, label, _now()))
                return f"Recorded {label} feedback for retrieval sample {row['id']}."
        return "No matching retrieval sample. Use learning quality to see recent sample IDs."

    def _start(self, automatic, preview=False):
        with self.learning._db() as db:
            db.execute("BEGIN IMMEDIATE")
            flag = self.learning._setting
            if not flag(db, "enabled", 1) or (automatic and not flag(db, "meta_enabled", 0)):
                return None
            db.execute("UPDATE meta_reviews SET status='cancelled' WHERE status='running' AND started<?", (_now(minutes=-2),))
            if db.execute("SELECT 1 FROM meta_reviews WHERE status='running'").fetchone():
                return None
            if (db.execute("SELECT 1 FROM knowledge_gaps WHERE status='running' AND updated>=?",
                           (_now(minutes=-2),)).fetchone()
                    or db.execute("SELECT 1 FROM skill_trials WHERE status='running' AND started>=?",
                                  (_now(minutes=-2),)).fetchone()):
                return None
            if db.execute("SELECT count(*) FROM meta_reviews WHERE started>=?", (_now(days=-1),)).fetchone()[0] >= 3:
                return None
            if automatic and db.execute("SELECT 1 FROM meta_reviews WHERE started>=?", (_now(hours=-6),)).fetchone():
                return None
            cutoff = db.execute("SELECT coalesce(max(cutoff),0) FROM meta_reviews WHERE status IN ('applied','evaluated')").fetchone()[0]
            rows = db.execute("""
                SELECT r.id,r.cohort,r.candidates,r.budget,f.record,f.label,f.id AS feedback_id
                FROM meta_retrievals r JOIN meta_feedback f ON f.sample=r.id
                JOIN learning_records lesson ON lesson.id=f.record
                WHERE f.id>? AND NOT EXISTS (
                    SELECT 1 FROM meta_feedback seen JOIN meta_retrievals old ON old.id=seen.sample
                    WHERE (seen.sample=r.id OR old.cohort=r.cohort) AND seen.id<=?
                ) ORDER BY r.id,f.id LIMIT 480
            """, (cutoff, cutoff))
            samples = {}
            cohorts = {}
            last = cutoff
            for row in rows:
                last = max(last, row["feedback_id"])
                cohort = row["cohort"] or f"legacy:{row['id']}"
                if cohorts.setdefault(cohort, row["id"]) != row["id"]:
                    continue
                sample = samples.setdefault(row["id"], {"candidates": row["candidates"], "budget": row["budget"], "labels": []})
                sample["labels"].append((row["record"], row["label"]))
            if automatic and len(samples) < 12:
                return None
            identifier = db.execute("INSERT INTO meta_reviews(started,mode,status) VALUES(?,?,'running')",
                                    (_now(), "improvement_preview" if preview else "idle" if automatic else "manual")).lastrowid
            return identifier, tuple(samples.values()), last, configuration(db)

    def review(self, *, automatic=False, idle=lambda: True, preview=False):
        if not idle():
            return "Meta review paused while Sierra is busy."
        started = self._start(automatic, preview)
        if not started:
            return "No eligible meta review, or the daily review budget is exhausted."
        identifier, samples, cutoff, (version, baseline) = started
        began = monotonic()
        comparison = evaluate(samples, baseline)
        with self.learning._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT status FROM meta_reviews WHERE id=?", (identifier,)).fetchone()
            if row["status"] != "running" or not idle() or not self.learning._setting(db, "enabled", 1):
                db.execute("UPDATE meta_reviews SET status='cancelled' WHERE id=?", (identifier,))
                return "Meta review cancelled."
            state = "evaluated"
            if (not preview and comparison["decision"] == "supported" and configuration(db)[0] == version
                    and self.learning._setting(db, "meta_enabled", 0)
                    and valid_config(comparison["candidate"])):
                db.execute("""INSERT INTO meta_configuration(created,previous,current,reason,review_id)
                    VALUES(?,?,?,?,?)""", (_now(), json.dumps(baseline), json.dumps(comparison["candidate"]),
                                          "Held-out feedback replay met bounded relevance and context criteria", identifier))
                state = "applied"
            comparison["elapsed_ms"] = round((monotonic() - began) * 1000, 2)
            comparison["baseline_revision"] = version
            db.execute("UPDATE meta_reviews SET status=?,cutoff=?,evaluation=? WHERE id=?",
                       (state, cutoff if len(samples) >= 12 else 0, json.dumps(comparison), identifier))
            db.execute("DELETE FROM meta_metrics WHERE day<?", (_now(days=-30)[:10],))
        return json.dumps({"review": identifier, "status": state, **comparison}, indent=2)

    @staticmethod
    def _metrics(db):
        stats = [dict(row) for row in db.execute("""
            SELECT strategy,outcome,sum(observations) AS samples,sum(timed) AS latency_samples,
                round(sum(total_ms)/nullif(sum(timed),0),2) AS average_ms
            FROM meta_metrics WHERE day>=? GROUP BY strategy,outcome ORDER BY strategy,outcome
        """, (_now(days=-6)[:10],))]
        resources = db.execute("""SELECT count(*) AS research_attempts,coalesce(sum(requests),0) AS source_reservations,
            coalesce(sum(external),0) AS external_reservations FROM knowledge_attempts WHERE started>=?""",
                               (_now(days=-1),)).fetchone()
        skills = [dict(row) for row in db.execute("""SELECT mode,status,count(*) AS samples,
            round(avg(elapsed_ms),2) AS average_ms FROM skill_trials WHERE started>=? GROUP BY mode,status""",
                                                 (_now(days=-7),))]
        feedback = dict(db.execute("SELECT label,count(*) FROM meta_feedback GROUP BY label"))
        return {"observations_7d": stats, "skill_trials_7d": skills, "research_reservations_24h": dict(resources),
                "retained_explicit_feedback": feedback, "actual_answer_usefulness": None, "billed_cost": None,
                "model_reasoning_accuracy": None}

    @staticmethod
    def empirical_score(record):
        """Conservative ranking signal; never upgrades verification or source authority."""
        successes, failures = record["successes"], record["failures"]
        if record["category"] not in {"workflow", "skill"} or successes + failures < 3:
            return None
        return (successes + 1) / (successes + failures + 3)

    def command(self, text, *, idle=lambda: True):
        match = COMMAND.fullmatch(text.strip())
        if not match:
            return None
        verb, argument = match[1].casefold(), (match[2] or "").strip()
        if verb == "feedback":
            feedback = re.fullmatch(r"([0-9]{1,18}) (useful|irrelevant|missed|incorrect)(?: ([0-9]{1,18}))?", argument, re.I)
            if feedback:
                return self._feedback(int(feedback[1]), feedback[2].casefold(), int(feedback[3]) if feedback[3] else None)
        if verb == "meta" and argument.casefold() == "review":
            return self.review(idle=idle)
        with self.learning._db() as db:
            setting = self.learning._setting
            if verb == "meta":
                action = argument.casefold()
                if action in {"on", "off", "cancel"}:
                    if action != "cancel":
                        db.execute("INSERT OR REPLACE INTO learning_settings VALUES('meta_enabled',?)", (action == "on",))
                    if action != "on":
                        db.execute("UPDATE meta_reviews SET status='cancelled' WHERE status='running'")
                    return "Adaptive reviews enabled." if action == "on" else (
                        "Adaptive reviews disabled." if action == "off" else "Active meta review cancelled.")
                if action == "status":
                    revision, values = configuration(db)
                    used = db.execute("SELECT count(*) FROM meta_reviews WHERE started>=?", (_now(days=-1),)).fetchone()[0]
                    return json.dumps({"adaptive": bool(setting(db, "meta_enabled", 0)), "version": revision,
                                       "config": values, "reviews_24h": used, "daily_limit": 3}, indent=2)
                if action == "history":
                    reviews = [dict(row) for row in db.execute("SELECT * FROM meta_reviews ORDER BY id DESC LIMIT 10")]
                    versions = [dict(row) for row in db.execute("SELECT * FROM meta_configuration ORDER BY id DESC LIMIT 10")]
                    return json.dumps({"reviews": reviews, "configuration_versions": versions}, indent=2)
                rollback = re.fullmatch(r"rollback ([0-9]{1,18})", action)
                if rollback:
                    db.execute("BEGIN IMMEDIATE")
                    row = db.execute("SELECT previous FROM meta_configuration WHERE id=?", (int(rollback[1]),)).fetchone()
                    if not row or not valid_config(json.loads(row["previous"])):
                        return "No valid configuration change with that ID."
                    _, current = configuration(db)
                    db.execute("""INSERT INTO meta_configuration(created,previous,current,reason,restored_id)
                        VALUES(?,?,?,?,?)""", (_now(), json.dumps(current), row["previous"], "User requested rollback", int(rollback[1])))
                    db.execute("UPDATE meta_reviews SET status='cancelled' WHERE status='running'")
                    return "Previous retrieval configuration restored."
            if verb in {"health", "metrics", "strategies"} and not argument:
                value = self._metrics(db)
                if verb == "strategies":
                    value["registry"] = {
                        name: {"applicability": context, "evidence": evidence, "cost": cost, "version": 1}
                        for name, (context, evidence, cost) in REGISTRY.items()
                    }
                    value["retrieval_configuration"] = configuration(db)[1]
                if verb == "health":
                    value = {"learning": bool(setting(db, "enabled", 1)), "adaptive": bool(setting(db, "meta_enabled", 0)),
                             "configuration": configuration(db)[1],
                             "explicit_feedback": value["retained_explicit_feedback"],
                             "actual_answer_usefulness": None}
                return json.dumps(value, indent=2)
            if verb == "mistakes" and not argument:
                patterns = [dict(row) for row in db.execute("""
                    SELECT dimension AS tool,outcome AS recorded_cause,sum(observations) AS occurrences
                    FROM meta_metrics WHERE strategy='experience' AND day>=? AND outcome IN (?,?,?,?,?)
                    GROUP BY dimension,outcome HAVING sum(observations)>=2 ORDER BY occurrences DESC LIMIT 10
                """, (_now(days=-6)[:10], *sorted(_PATTERNS)))]
                return json.dumps({"repeated_observations": patterns, "underlying_reasoning_cause": None}, indent=2)
            if verb == "quality" and not argument:
                samples = [dict(row) for row in db.execute("SELECT id,selected,created FROM meta_retrievals ORDER BY id DESC LIMIT 8")]
                records = [dict(row) for row in db.execute("""
                    SELECT r.id,r.category,r.verification,r.confidence AS source_or_outcome_score,r.usage,
                        r.successes,r.failures,r.last_success,
                        sum(CASE WHEN f.label='useful' THEN 1 ELSE 0 END) AS useful_feedback,
                        sum(CASE WHEN f.label='incorrect' THEN 1 ELSE 0 END) AS incorrect_feedback,
                        sum(CASE WHEN f.label='irrelevant' THEN 1 ELSE 0 END) AS irrelevant_feedback,
                        sum(CASE WHEN f.label IN ('irrelevant','incorrect') THEN 1 ELSE 0 END) AS adverse_feedback
                    FROM learning_records r LEFT JOIN meta_feedback f ON f.record=r.id WHERE r.active=1
                    GROUP BY r.id HAVING adverse_feedback>0 OR r.failures>0 OR r.verification IN ('disputed','degraded')
                      OR (r.category='knowledge' AND (r.last_success IS NULL OR r.last_success<?))
                    ORDER BY adverse_feedback DESC,r.failures DESC,r.id DESC LIMIT 12
                """, (_now(days=-30),))]
                for record in records:
                    record["empirical_ranking_index"] = self.empirical_score(record)
                cross_sample = [dict(row) for row in db.execute("""
                    SELECT record,count(DISTINCT sample) AS useful_samples FROM meta_feedback
                    WHERE label='useful' GROUP BY record HAVING count(DISTINCT sample)>=2
                    ORDER BY useful_samples DESC LIMIT 5
                """)]
                conflicts = db.execute("SELECT count(*) FROM learning_records WHERE verification='user_conflict' AND active=0").fetchone()[0]
                return json.dumps({"review_candidates": records, "recent_samples": samples,
                                   "useful_across_samples": cross_sample, "retained_user_conflict_versions": conflicts},
                                  indent=2)
        return ("Use learning health/metrics/strategies/mistakes/quality, learning meta status/on/off/review/cancel/history, "
                "learning meta rollback <change-id>, or learning feedback <record-id> useful|irrelevant|missed|incorrect [sample-id].")
