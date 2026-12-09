import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from memory.learning import Learning
from memory import meta_learning as meta


class ImprovementTests(unittest.TestCase):
    def setUp(self):
        scratch = self.enterContext(TemporaryDirectory())
        self.path = Path(scratch) / "history.sqlite3"
        self.learning = Learning(self.path)
        self.inventory = {
            "knowledge_search": {"origin": "action", "available": False},
            "wikipedia": {"origin": "action", "available": None},
            "google_docs_append": {"origin": "google", "available": None},
        }

    def command(self, text, **options):
        return self.learning.command("learning " + text, tool_inventory=self.inventory, **options)

    def proposal(self):
        self.command("improvement review")
        rows = json.loads(self.command("improvements"))
        return next(row["id"] for row in rows if row["category"] == "C")

    def samples(self, prefix, *, cases=12, reject=False, revision=None, config=None, post=False):
        """Synthetic rankings and explicit labels in distinct cohorts."""
        with self.learning._db() as db:
            for case in range(cases):
                items = []
                for rank in range(5):
                    identifier = self.learning._save(
                        db, "synthetic", f"{prefix}:{case}:{rank}", "Test fixture", "Test context",
                        "fixture", "user_assertion", 0.8,
                    )
                    items.append({"id": identifier, "score": 10 - rank, "confidence": 0.8, "successes": 0,
                                  "updated": meta._now(), "size": 90, "weak": False})
                meta.snapshot(db, items, 900, meta.select(items, config or meta.DEFAULT, 900), 1, revision)
                sample = db.execute("SELECT max(id) FROM meta_retrievals").fetchone()[0]
                labels = ((0, "useful"), (3, "irrelevant"), (4, "irrelevant"))
                if reject and case >= cases // 2 or post:
                    labels = ((4, "missed" if post else "useful"), (1, "irrelevant"), (2, "irrelevant"))
                for position, label in labels:
                    db.execute("INSERT INTO meta_feedback(sample,record,label,created) VALUES(?,?,?,?)",
                               (sample, items[position]["id"], label, meta._now()))

    def test_inventory_tracks_registration_dependency_and_measured_results(self):
        self.learning.record_outcome("wikipedia", "topic", "")
        result = json.loads(self.command("capabilities"))
        tools = {row["name"]: row for row in result["tools"]}
        self.assertEqual(tools["wikipedia"]["status"], "verified")
        self.assertEqual(tools["knowledge_search"]["missing_dependency"], "missing_local_index")
        self.assertEqual(tools["google_docs_append"]["status"], "untested")
        self.assertIsNone(result["accuracy_of_answers"])
        self.inventory.pop("wikipedia")
        single, = json.loads(self.command("capabilities wikipedia"))["tools"]
        self.assertEqual(single["status"], "unavailable")
        self.assertFalse(single["registered"])

    def test_deduplicates_and_prioritizes_actionable_gaps(self):
        self.samples("development", cases=3)
        for _ in range(3):
            self.learning.record_outcome("wikipedia", "topic", "invalid_input")
            self.learning.record_outcome("open_library", "topic", "permission")
        self.command("improvement review")
        self.command("improvement review")
        gaps = json.loads(self.command("capability gaps"))
        self.assertEqual(gaps[0]["key"], "retrieval_feedback")
        self.assertEqual(next(row for row in gaps if row["key"].endswith("permission"))["status"], "restricted")
        proposals = json.loads(self.command("improvements"))
        self.assertEqual([row["category"] for row in proposals], ["C", "D"])
        handoff = proposals[1]["id"]
        self.assertIn("human evaluation", self.command(f"improvement test {handoff}"))
        self.assertIn("Handoff approved", self.command(f"improvement approve {handoff}"))
        self.assertEqual(json.loads(self.command(f"improvement inspect {handoff}"))["status"], "approved")
        self.assertIsNone(json.loads(self.command("improvement status"))["config_revision"])

    def test_explicit_assessment_preview_application_monitoring_and_rollback(self):
        self.samples("initial")
        identifier = self.proposal()
        self.assertIn("evaluation is required", self.command(f"improvement approve {identifier}"))
        # Existing Phase 5 opt-in cannot cause a Phase 6 preview to apply.
        self.command("meta on")
        trial = json.loads(self.command(f"improvement test {identifier}"))
        self.assertEqual((trial["status"], trial["decision"]), ("evaluated", "supported"))
        self.assertIsNone(json.loads(self.command("improvement status"))["config_revision"])
        self.assertIn("Applied", self.command(f"improvement approve {identifier}"))
        fresh = Learning(self.path)
        applied = json.loads(fresh.command(f"learning improvement inspect {identifier}"))
        self.assertEqual(applied["authorization"], "typed_proposal_approval")
        self.assertEqual(applied["monitoring"]["status"], "inconclusive")
        self.samples("after", cases=6, revision=applied["applied_version"],
                     config=trial["candidate"], post=True)
        monitored = json.loads(fresh.command(f"learning improvement inspect {identifier}"))
        self.assertEqual(monitored["monitoring"]["status"], "regression_signal")
        self.assertEqual(monitored["monitoring"]["observed_selection"]["lost_baseline_positive"], 6)
        self.assertIn("reverted", fresh.command(f"learning improvement rollback {identifier}"))
        self.assertEqual(json.loads(self.command("meta status"))["config"], meta.DEFAULT)
        history = json.loads(self.command("improvement history"))
        self.assertIn("post_change_monitoring", {event["action"] for event in history})
        self.assertIn("reverted", {event["action"] for event in history})

    def test_rejects_holdout_failure_and_malicious_change_request(self):
        self.samples("unreliable", reject=True)
        identifier = self.proposal()
        trial = json.loads(self.command(f"improvement test {identifier}"))
        self.assertEqual(trial["decision"], "rejected")
        self.assertIn("evaluation is required", self.command(f"improvement approve {identifier}"))
        self.assertIn("Use learning", self.command("improvement approve 1 && modify production source"))
        self.assertIsNone(json.loads(self.command("improvement status"))["config_revision"])

    def test_stale_preview_cannot_overwrite_newer_configuration(self):
        self.samples("before-change")
        identifier = self.proposal()
        self.command(f"improvement test {identifier}")
        with self.learning._db() as db:
            db.execute("INSERT INTO meta_configuration(created,previous,current,reason) VALUES(?,?,?,?)",
                       (meta._now(), json.dumps(meta.DEFAULT), json.dumps({**meta.DEFAULT, "record_limit": 4}),
                        "Independent change fixture"))
        self.assertIn("baseline changed", self.command(f"improvement approve {identifier}"))
        self.assertEqual(json.loads(self.command("meta status"))["config"]["record_limit"], 4)

    def test_optional_cycle_applies_only_supported_bounded_changes(self):
        self.samples("automatic")
        self.assertIn("No assessment", self.learning.improvement.cycle(self.inventory, lambda: True))
        self.command("improvement on")
        self.assertIn("Applied", self.learning.improvement.cycle(self.inventory, lambda: True))
        rows = json.loads(self.command("improvements"))
        row = json.loads(self.command(f"improvement inspect {rows[0]['id']}"))
        self.assertEqual(row["authorization"], "enabled_bounded_adaptation")
        self.assertFalse(self.learning.improvement.assessment_due())

    def test_cancellation_and_assessment_budget(self):
        self.command("improvement on")
        self.assertIn("cancelled", self.command("improvement review", idle=Mock(side_effect=[True, False])))
        self.command("improvement review")
        self.assertIn("review limit", self.command("improvement review"))
        with self.learning._db() as db:
            statuses = [r[0] for r in db.execute("SELECT status FROM improvement_jobs ORDER BY id")]
        self.assertEqual(statuses, ["cancelled", "completed"])

    def test_durable_cancellation_of_validation(self):
        self.samples("cancel-validation")
        identifier = self.proposal()

        def cancel(**kwargs):
            self.command("improvement cancel")
            self.assertFalse(kwargs["idle"]())
            return "Cancelled test"

        self.learning.meta.review = cancel
        self.assertIn("cancelled", self.command(f"improvement test {identifier}"))
        self.assertEqual(json.loads(self.command(f"improvement inspect {identifier}"))["status"], "proposed")

    def test_unallowlisted_config_cannot_be_applied(self):
        self.samples("altered-candidate")
        identifier = self.proposal()
        trial = json.loads(self.command(f"improvement test {identifier}"))
        trial["candidate"]["allow_external"] = True
        with self.learning._db() as db:
            db.execute("UPDATE meta_reviews SET evaluation=? WHERE id=?", (json.dumps(trial), trial["review"]))
        self.assertIn("unsupported configuration", self.command(f"improvement approve {identifier}"))
        self.assertIsNone(json.loads(self.command("improvement status"))["config_revision"])

    def test_backfills_cohorts_without_losing_phase_five_feedback(self):
        self.samples("legacy", cases=2)
        with self.learning._db() as db:
            db.execute("ALTER TABLE meta_retrievals DROP COLUMN cohort")
            db.execute("ALTER TABLE meta_retrievals DROP COLUMN config_revision")
        with Learning(self.path)._db() as db:
            rows = db.execute("SELECT candidates,cohort FROM meta_retrievals ORDER BY id").fetchall()
            self.assertEqual([row["cohort"] for row in rows],
                             [meta.cohort_key(json.loads(row["candidates"])) for row in rows])
            self.assertEqual(db.execute("SELECT count(*) FROM meta_feedback").fetchone()[0], 6)
