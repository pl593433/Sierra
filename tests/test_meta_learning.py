import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from memory.learning import Learning, _WORKER
from memory import meta_learning as meta


class MetaLearningTests(unittest.TestCase):
    def setUp(self):
        scratch = self.enterContext(TemporaryDirectory())
        self.path = Path(scratch) / "history.sqlite3"
        self.learning = Learning(self.path)

    def command(self, command):
        return self.learning.command("learning " + command)

    def test_metrics_distinguish_actual_evidence_and_missing_measurements(self):
        self.assertIsNone(json.loads(self.command("metrics"))["actual_answer_usefulness"])
        self.assertEqual(json.loads(self.command("metrics"))["observations_7d"], [])
        self.learning.observe("I prefer short replies.")
        self.learning.observe("I prefer short replies.")
        self.learning.record_outcome("open_library", "objective A", "invalid_input", "attempt A", elapsed_ms=12)
        self.learning.record_outcome("open_library", "objective B", "invalid_input", "attempt B", elapsed_ms=28)
        self.learning.record_outcome("open_library", "objective A", "", "attempt C", "author")
        _WORKER.submit(lambda: None).result(timeout=3)
        metrics = json.loads(self.command("strategies"))
        stats = {(row["strategy"], row["outcome"]): row for row in metrics["observations_7d"]}
        self.assertEqual(stats["conversation", "duplicate"]["samples"], 1)
        self.assertEqual(stats["experience", "invalid_input"]["average_ms"], 20)
        self.assertIsNone(stats["conversation", "accepted"]["average_ms"])
        self.assertEqual(stats["failure_recovery", "accepted"]["samples"], 1)
        self.assertIn("skill_live", metrics["registry"])
        mistakes = json.loads(self.command("mistakes"))
        self.assertEqual(mistakes["repeated_observations"], [
            {"tool": "open_library", "recorded_cause": "invalid_input", "occurrences": 2},
        ])
        self.assertIsNone(mistakes["underlying_reasoning_cause"])

    def test_feedback_is_explicit_sample_scoped_and_idempotent(self):
        for text in ("I prefer short replies.", "For Project Atlas, detailed explanations work best."):
            self.learning.observe(text)
        _WORKER.submit(lambda: None).result(timeout=3)
        self.learning.retrieve("Summarize Project Atlas")
        self.learning.retrieve("Explain this unrelated topic")
        quality = json.loads(self.command("quality"))
        self.assertEqual(len(quality["recent_samples"]), 2)
        first, second = sorted(quality["recent_samples"], key=lambda entry: entry["id"])
        scoped = json.loads(first["selected"])[0]
        self.assertIn("No matching", self.command(f"feedback {scoped} irrelevant {second['id']}"))
        self.assertIn("Recorded", self.command(f"feedback {scoped} irrelevant {first['id']}"))
        self.assertIn("already exists", self.command(f"feedback {scoped} irrelevant {first['id']}"))
        self.assertEqual(json.loads(self.command("quality"))["review_candidates"][0]["adverse_feedback"], 1)

    def _replay_cases(self, *, reject_holdout=False, count=12):
        # Simulated labels and rankings. IDs and cohorts never share examples
        # between development and holdout.
        with self.learning._db() as db:
            for case in range(count):
                items = []
                for rank in range(5):
                    record = self.learning._save(db, "preferences_fixture", f"case {case} record {rank}", "Evidence fixture",
                                                 "Synthetic retrieval", "fixture", "user_assertion", 0.8)
                    items.append({"id": record, "score": 10 - rank, "confidence": 0.8,
                                  "successes": 0, "updated": meta._now(), "size": 90, "weak": False})
                meta.snapshot(db, items, 900, meta.select(items, meta.DEFAULT, 900), 1)
                sample = db.execute("SELECT max(id) FROM meta_retrievals").fetchone()[0]
                labels = ((0, "useful"), (3, "irrelevant"), (4, "irrelevant"))
                if reject_holdout and case >= count // 2:
                    labels = ((4, "useful"), (1, "irrelevant"), (2, "irrelevant"))
                for rank, label in labels:
                    db.execute("INSERT INTO meta_feedback(sample,record,label,created) VALUES(?,?,?,?)",
                               (sample, items[rank]["id"], label, meta._now()))

    def test_replay_persists_supported_change_and_rollback(self):
        self._replay_cases()
        self.command("meta on")
        result = json.loads(self.command("meta review"))
        self.assertEqual(result["status"], "applied")
        self.assertEqual(result["holdout_before"]["negative_selected"], 12)
        self.assertEqual(result["holdout_after"]["negative_selected"], 0)
        self.assertEqual(result["holdout_after"]["positive_kept"], 6)
        self.assertEqual(result["holdout_after"]["context_chars"], 1620)
        fresh = Learning(self.path)
        active = json.loads(fresh.command("learning meta status"))
        self.assertEqual(active["config"]["record_limit"], 3)
        with fresh._db() as db:
            for slot in range(5):
                fresh._save(db, "preference", f"style {slot}", "Preference fixture", "response style",
                            "user", "user_preference", 1.0)
            fresh._save(db, "scoped_preference", "atlas:length", "Private project fixture", "project Atlas",
                        "user", "user_preference", 1.0)
        self.assertEqual(len(fresh.retrieve("Explain the difference")), 3)
        self.assertNotIn("Private project fixture", str(fresh.retrieve("Explain the difference")))
        self.assertIn("restored", fresh.command(f"learning meta rollback {active['version']}"))
        self.assertEqual(json.loads(self.command("meta status"))["config"], meta.DEFAULT)
        self.assertEqual(len(fresh.retrieve("Explain the difference")), 5)
        self.assertEqual(json.loads(self.command("meta review"))["decision"], "insufficient_evidence")
        self.assertEqual(len(json.loads(self.command("meta history"))["configuration_versions"]), 2)

    def test_rejects_optimistic_development_results_and_consumes_holdout(self):
        self._replay_cases(reject_holdout=True)
        self.command("meta on")
        result = json.loads(self.command("meta review"))
        self.assertEqual(result["decision"], "rejected")
        self.assertEqual(result["holdout_after"]["lost_baseline_positive"], 6)
        self.assertEqual(json.loads(self.command("meta status"))["config"], meta.DEFAULT)
        self.assertEqual(json.loads(self.command("meta review"))["decision"], "insufficient_evidence")

    def test_off_never_promotes_and_daily_review_cap_applies(self):
        self._replay_cases()
        first = json.loads(self.command("meta review"))
        self.assertEqual((first["status"], first["decision"]), ("evaluated", "supported"))
        self.assertEqual(json.loads(self.command("meta status"))["config"], meta.DEFAULT)
        self.command("meta review")
        self.command("meta review")
        self.assertIn("budget", self.command("meta review"))
        self.assertFalse(meta.valid_config({"record_limit": 99, "evidence_penalty": 0}))
        self.assertFalse(meta.valid_config({**meta.DEFAULT, "allow_external": True}))

    def test_cancel_and_foreground_do_not_apply(self):
        self._replay_cases()
        self.command("meta on")
        idle = Mock(side_effect=[True, False])
        result = self.learning.meta.review(idle=idle)
        self.assertIn("cancelled", result)
        self.assertEqual(json.loads(self.command("meta status"))["config"], meta.DEFAULT)
        self.assertEqual(json.loads(self.command("meta history"))["reviews"][0]["status"], "cancelled")

    def test_context_selection_and_conservative_empirical_signal(self):
        choose = self.learning.meta.choose
        self.assertEqual(choose(deterministic=("correction",), reflection=True), "correction")
        self.assertEqual(choose(knowledge={"topic": "Photosynthesis"}, reflection=True), "knowledge")
        self.assertEqual(choose(procedure=True, reflection=True), "procedure")
        self.assertIsNone(choose())
        self.assertIsNone(meta.MetaLearning.empirical_score({"category": "skill", "successes": 0, "failures": 2}))
        self.assertLess(meta.MetaLearning.empirical_score({"category": "skill", "successes": 1, "failures": 4}), 0.5)
        self.assertIsNone(meta.MetaLearning.empirical_score({"category": "correction", "successes": 10, "failures": 0}))

    def test_opt_in_reflection_defers_after_observed_validation_failures(self):
        self.command("reflection 1")
        self.command("meta on")
        with self.learning._db() as db:
            for _ in range(8):
                meta.metric(db, "reflection", "rejected")
        extractor = Mock()
        self.learning.reflect_user("Our project data layer uses SQLite.", extractor)
        extractor.assert_not_called()
        stats = json.loads(self.command("metrics"))["observations_7d"]
        self.assertIn("deferred_low_grounding", {row["outcome"] for row in stats})
