from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from actions.financial_validation import run
from core import financial_validation as v


_START = datetime(2024, 3, 1, tzinfo=timezone.utc)
_COHORT = ("ar_reference", "v1", "NSE:TEST-EQ", "up_at_close", 3600)


def hour(value):
    return _START + timedelta(hours=value)


def at(value):
    return hour(value).isoformat()


def samples(n, delay=1):
    return [{"origin_at": at(i), "label_available_at": at(i + delay)} for i in range(n)]


def indices(ranges):
    return {i for start, end in ranges for i in range(start, end)}


class SplitTests(unittest.TestCase):
    def test_purged_splits_never_share_label_window(self):
        result = v.validation_splits(samples(16, 1.5), folds=4, embargo_seconds=3600)
        self.assertEqual(result["total_splits"], 4)
        for split in result["splits"]:
            training = indices(split["train_ranges"])
            test = indices(split["test_ranges"])
            expected = {i for i in range(16) if i not in test and not any(
                j <= i + 1.5 and i <= j + 2.5 for j in test
            )}
            self.assertEqual(training, expected)
            self.assertEqual(split["train_count"], len(expected))

    def test_combinatorial_pagination_and_temporal_split(self):
        result = v.validation_splits(samples(30), folds=5, mode="combinatorial", test_folds=2, offset=2, limit=3)
        self.assertEqual(result["total_splits"], 10)
        self.assertEqual(result["next_offset"], 5)
        self.assertEqual(result["splits"][0]["test_folds_zero_based"], [0, 3])
        for row in v.validation_splits(samples(30), folds=5, mode="walk_forward")["splits"]:
            training = indices(row["train_ranges"])
            test = indices(row["test_ranges"])
            self.assertLess(max(training) + 1, min(test))
        with self.assertRaises(ValueError):
            v.validation_splits(list(reversed(samples(30))), folds=5)

    def test_tool_rejects_static_operation_and_wrong_fields(self):
        self.assertIn("Unsupported", run({"operation":"place_order"}))
        self.assertIn("Unexpected", run({"operation":"validation_splits","intervals":samples(20), "token":"fake"}))
        result = json.loads(run({"operation":"validation_splits","intervals":samples(20)}))
        self.assertEqual(result["result"]["total_splits"], 5)


class ConformalTests(unittest.TestCase):
    def test_exact_finite_sample_rank_and_future_rejection(self):
        rows = [{"issued_at":at(i),"known_at":at(i+1),"prediction":100,"actual":100+i}
                for i in range(1,10)]
        result = v.conformal_interval(rows, 50, at(12), alpha=.2)
        self.assertEqual(result["rank"],8)
        self.assertEqual(result["interval"],[42,58])
        self.assertEqual(v.conformal_interval(rows,50,at(12),.01)["status"],"PROBABILITY_UNAVAILABLE")
        with self.assertRaisesRegex(ValueError,"inference time"):
            v.conformal_interval(rows,50,at(10),.2)


class ForecastLedgerTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory(prefix="sierra finance tests ")
        self.addCleanup(folder.cleanup)
        self.db = Path(folder.name) / "test ledger.sqlite3"

    def forecast(self, i, probability=.8):
        with patch.object(v,"_now",return_value=hour(i+.5)):
            return v.log_forecast(f"forecast-{i}", *_COHORT, at(i), at(i-.25),
                                  probability, path=self.db)

    def outcome(self, i, actual=1, recorded_after=2):
        with patch.object(v,"_now",return_value=hour(i+recorded_after)):
            return v.log_outcome(f"forecast-{i}", actual, at(i+1), path=self.db)

    def test_immutable_entries_and_retry(self):
        self.assertEqual(self.forecast(0)["status"],"recorded")
        with patch.object(v,"_now",return_value=hour(4)):
            retry = v.log_forecast("forecast-0", *_COHORT, at(0), at(-.25), .8, path=self.db)
            self.assertEqual(retry["status"],"already_recorded")
            with self.assertRaisesRegex(ValueError,"immutable"):
                v.log_forecast("forecast-0", *_COHORT, at(0), at(-.25), .9, path=self.db)
            with self.assertRaisesRegex(ValueError,"before its target"):
                v.log_forecast("late", *_COHORT, at(0), at(0), .8, path=self.db)
        self.assertEqual(self.outcome(0)["status"],"recorded")
        self.assertEqual(self.outcome(0)["status"],"already_recorded")
        with self.assertRaisesRegex(ValueError,"immutable"):
            self.outcome(0,actual=0)
        with patch.object(v,"_now",return_value=hour(.75)):
            with self.assertRaisesRegex(ValueError,"already has a forecast"):
                v.log_forecast("different-id", *_COHORT, at(0), at(0), .8, path=self.db)

    def test_as_of_excludes_backfilled_outcome_in_brier(self):
        for i in range(12):
            self.forecast(i, .8 if i % 2 else .2)
        for i in range(11):
            self.outcome(i, i % 2, recorded_after=2 if i < 10 else 10)
        with patch.object(v,"_now",return_value=hour(24)):
            early = v.forecast_audit(*_COHORT,as_of=at(12),path=self.db)
            self.assertEqual(early["total_records"],12)
            self.assertIsNone(early["records"][-2]["actual"])
            late = v.forecast_audit(*_COHORT,as_of=at(21),path=self.db)
            self.assertEqual(late["records"][-2]["actual"],0)
            score = v.evaluate_forecasts(*_COHORT,as_of=at(12),path=self.db)
            self.assertEqual(score["outcomes_observed"],10)
            self.assertAlmostEqual(score["metrics"]["brier_score"],.04)
            for endpoint in score["brier_block_bootstrap_95"]:
                self.assertAlmostEqual(endpoint,.04)
            self.assertEqual(
                v.evaluate_forecasts(*_COHORT,as_of=at(4),path=self.db)["status"],
                "PROBABILITY_UNAVAILABLE",
            )
            with self.assertRaisesRegex(ValueError,"cutoff"):
                v.evaluate_forecasts(*_COHORT,as_of=at(100),path=self.db)

    def test_concurrent_idempotent_record_and_early_outcome(self):
        with patch.object(v,"_now",return_value=hour(.5)), ThreadPoolExecutor(max_workers=4) as pool:
            statuses = list(pool.map(lambda _: v.log_forecast(
                "same", *_COHORT, at(0), at(0), .6, path=self.db)["status"], range(8)))
            self.assertEqual(statuses.count("recorded"),1)
            self.assertEqual(statuses.count("already_recorded"),7)
            with self.assertRaisesRegex(ValueError,"at or after the target"):
                v.log_outcome("same",1,at(.5),path=self.db)

    def test_failed_initial_insert_does_not_break_audit(self):
        with patch.object(v,"_now",return_value=hour(2)):
            with self.assertRaisesRegex(ValueError,"before its target"):
                v.log_forecast("late", *_COHORT, at(0), at(0), .8, path=self.db)
            self.assertEqual(v.forecast_audit(*_COHORT,path=self.db)["total_records"],0)
