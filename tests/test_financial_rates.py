import json
import math
import unittest

from actions.financial_risk import run
from core.financial_rates import bootstrap_curve, curve_price, fit_zero_curve


class FixedIncomeResearchTests(unittest.TestCase):
    def setUp(self):
        self.instruments = [
            {"full_price": 96, "cashflows": [[1, 100]]},
            {"full_price": 5 * .96 + 105 * .91, "cashflows": [[1, 5], [2, 105]]},
        ]

    def test_bootstrap_recovers_known_factors_and_forward(self):
        result = bootstrap_curve(self.instruments)
        for actual, expected in zip(result["discount_factors"], [.96, .91]):
            self.assertAlmostEqual(actual, expected)
        self.assertAlmostEqual(result["continuously_compounded_adjacent_forwards"][0], math.log(.96 / .91))
        invalid = [self.instruments[0], {"full_price": 100, "cashflows": [[1.5, 5], [2, 105]]}]
        with self.assertRaisesRegex(ValueError, "previously solved maturity"):
            bootstrap_curve(invalid)

    def test_key_rate_and_parallel_dv01_reconcile(self):
        args = {"maturities": [1, 2], "discount_factors": [.96, .91], "cashflows": [[1.5, 100]]}
        result = curve_price(**args)
        self.assertAlmostEqual(result["full_present_value"], 100 * math.sqrt(.96 * .91))
        self.assertAlmostEqual(result["effective_duration_years"], 1.5)
        self.assertAlmostEqual(result["effective_convexity"], 2.25)
        dv01 = result["parallel_dv01_first_order"]
        self.assertAlmostEqual(dv01, sum(row["dv01"] for row in result["key_rate_dv01_first_order"]))
        up = curve_price(**args, shift_bps=1)["full_present_value"]
        down = curve_price(**args, shift_bps=-1)["full_present_value"]
        self.assertAlmostEqual(dv01, (down - up) / 2, places=9)
        self.assertAlmostEqual(curve_price(**args, full_price=up)["z_spread_bps"], 1)

    def test_fixed_decay_models_and_action_entry_point(self):
        years = [0.25, .5, 1, 2, 4, 7, 10, 20, 30]
        def weights(years, decay):
            x = years / decay
            slope = (1 - math.exp(-x)) / x
            return slope, slope - math.exp(-x)

        for secondary, expected in ((None, [.04, -.025, .012]), (5, [.04, -.025, .012, -.007])):
            with self.subTest(secondary=secondary):
                zero_rates = []
                for year in years:
                    slope, curvature = weights(year, 2)
                    rate = .04 - .025 * slope + .012 * curvature
                    if secondary is not None:
                        rate -= .007 * weights(year, secondary)[1]
                    zero_rates.append(rate)
                response = json.loads(run({"operation": "fit_zero_curve", "maturities": years,
                    "zero_rates": zero_rates, "decay_years": 2, "secondary_decay_years": secondary,
                    "evaluate_maturities": [1, 10, 40]}))["result"]
                self.assertTrue(response["evaluation_includes_extrapolation"])
                for actual, target in zip(response["coefficients"], expected):
                    self.assertAlmostEqual(actual, target)
                self.assertLess(response["in_sample_rate_rmse"], 1e-10)
        with self.assertRaisesRegex(ValueError, "independent model factors"):
            fit_zero_curve(years, zero_rates, 2, 2)
