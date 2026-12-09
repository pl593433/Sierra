import json
import unittest

from actions.financial_risk import run as risk
from actions.financial_timeseries import run as timeseries
from actions.financial_validation import run as validate


class ResearchRoutingTests(unittest.TestCase):
    def test_volatility_horizon_and_last_variances(self):
        result = json.loads(timeseries({"operation": "filter_volatility", "model": "garch",
            "returns": [.02, -.03, .01], "parameters": {"omega": .00001, "alpha": .1, "beta": .8},
            "initial_variance": .0004, "horizon": 2.0, "conditional_limit": 1}))["result"]
        self.assertEqual(len(result["forecast"]), 2)
        self.assertEqual(result["omitted_oldest_conditional_variances"], 2)
        self.assertEqual(len(result["conditional_variances"]), 1)

    def test_feature_page_preserves_full_cohort_rank(self):
        at = "2024-08-03T12:05:00Z"
        result = json.loads(validate({"operation": "feature_panel", "snapshots": [at], "page_limit": 1,
            "memberships": [{"instrument": name, "effective_from": at, "known_at": at} for name in "AB"],
            "observations": [{"instrument": name, "feature": "size", "unit": "USD",
                              "observed_at": at, "known_at": at, "value": value}
                             for name, value in [("A", 1), ("B", 2)]],
            "features": [{"feature": "size", "unit": "USD", "transform": "rank"}]}))["result"]
        self.assertEqual(result["panel_total"], 2)
        self.assertEqual(result["next_page_offset"], 1)
        self.assertEqual(result["panel"][0]["features"][0]["value"], 0)

    def test_risk_budgeting_through_existing_action(self):
        output = json.loads(risk({"operation": "risk_budgeting", "covariance": [[.04, 0], [0, .16]]}))
        self.assertAlmostEqual(output["result"]["weights"][0], 2 / 3)
