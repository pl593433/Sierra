import json
import math
import unittest

from actions import financial_risk as tool
from core import financial_risk as risk


class PerformanceTests(unittest.TestCase):
    def test_compounding_and_benchmark_scaling(self):
        values = [.10, -.25, .1, .05]
        result = risk.performance(values, periods=4, benchmark=values)
        expected = math.prod(1 + value for value in values) - 1
        self.assertAlmostEqual(result["total_return"], expected)
        self.assertAlmostEqual(result["annualized_geometric_return"], expected)
        self.assertAlmostEqual(result["max_drawdown_loss"], .25)
        self.assertEqual(result["longest_drawdown_periods"], 3)
        self.assertEqual(result["benchmark"]["beta"], 1)
        self.assertEqual(result["benchmark"]["jensen_alpha_annual_arithmetic"], 0)
        self.assertEqual(result["benchmark"]["annualized_tracking_error"], 0)
        self.assertIsNone(result["benchmark"]["information_ratio"])
        self.assertGreater(result["ulcer_index"], 0)

    def test_zero_deviation_and_benchmark_alignment(self):
        data = [.01, .01]
        result = risk.performance(data, benchmark=[0, 0])
        self.assertIsNone(result["sharpe"])
        self.assertIsNone(result["sortino"])
        self.assertIsNone(result["calmar"])
        self.assertIsNone(result["benchmark"]["beta"])
        with self.assertRaises(ValueError):
            risk.performance(data, benchmark=[0, 0, 0])
        with self.assertRaises(ValueError):
            risk.performance([-.1, -1])

    def test_trade_expectancy_profit_factor_and_flats(self):
        result = risk.trade_metrics([10, 0, -5, 15, -10])
        self.assertEqual(result["trades"], 5)
        self.assertEqual(result["win_rate"], .4)
        self.assertEqual(result["average_win"], 12.5)
        self.assertEqual(result["average_loss_magnitude"], 7.5)
        self.assertEqual(result["expectancy_per_trade"], 2)
        self.assertAlmostEqual(result["profit_factor"], 25 / 15)
        self.assertAlmostEqual(result["payoff_ratio"], 12.5 / 7.5)
        self.assertIsNone(risk.trade_metrics([1, 1])["profit_factor"])


class PortfolioTests(unittest.TestCase):
    def test_covariance_optimization_and_contributions(self):
        # Equal-period orthogonal demeaned returns with a 9:1 variance ratio.
        result = risk.portfolio([[.01, -.01, .01, -.01], [.03, .03, -.03, -.03]], [.5, .5],
                                periods=1, shrinkage=.25)
        self.assertAlmostEqual(result["annual_covariance"][0][0], 4 * .01**2 / 3)
        self.assertAlmostEqual(result["annual_covariance"][1][1], 4 * .03**2 / 3)
        self.assertAlmostEqual(result["annual_covariance"][0][1], 0)
        self.assertAlmostEqual(sum(result["variance_contributions"]),
                               result["annualized_portfolio_volatility"] ** 2)
        self.assertAlmostEqual(sum(result["variance_contribution_fractions"]), 1)
        minimum = result["minimum_variance_research"]
        self.assertTrue(minimum["converged"])
        self.assertAlmostEqual(minimum["weights"][0], .9, places=7)

    def test_zero_variance_and_single_asset_stress(self):
        result = risk.portfolio([[.01, .01], [.02, .02]], [.5, .5])
        self.assertIsNone(result["sample_correlations"][0][0])
        self.assertEqual(result["minimum_variance_research"]["annualized_volatility"], 0)
        result = risk.portfolio_stress([.6, .4], [[-.1, .02], [.04, .05]])
        self.assertAlmostEqual(result["scenario_returns"][0], -.052)
        self.assertEqual(result["worst_scenario_index_zero_based"], 0)
        self.assertEqual(risk.portfolio_stress([1], [[-1]])["scenario_returns"], [-1])
        with self.assertRaises(ValueError):
            risk.portfolio([[0, 0], [0, 0]], [1.2, -.2])
        with self.assertRaises(ValueError):
            risk.portfolio_stress([1], [[-1.1]])

    def test_tail_analytic_and_seeded_bootstrap(self):
        gaussian = risk.portfolio_tail([-.01, .01], "gaussian", .95)
        self.assertAlmostEqual(gaussian["var_loss"], 1.64485362695 * math.sqrt(.0002))
        self.assertGreater(gaussian["expected_shortfall_loss"], gaussian["var_loss"])
        options = {"method": "bootstrap", "simulations": 1000, "seed": 42, "horizon": 2}
        result = risk.portfolio_tail([-.1, 0, .1], **options)
        self.assertEqual(result, risk.portfolio_tail([-.1, 0, .1], **options))
        self.assertLessEqual(result["expected_shortfall_loss"], .19 + 1e-12)
        with self.assertRaises(ValueError):
            risk.portfolio_tail([-.1, .1], "bootstrap", confidence=.9999, simulations=100)


class ValuationTests(unittest.TestCase):
    def test_bond_yield_and_analytic_duration(self):
        priced = risk.bond(1000, .05, 5, yield_rate=.05)
        self.assertAlmostEqual(priced["price"], 1000)
        self.assertAlmostEqual(priced["macaulay_duration_years"],
                               priced["modified_duration_years"] * 1.025)
        up = risk.bond(1000, .05, 5, yield_rate=.05001)["price"]
        down = risk.bond(1000, .05, 5, yield_rate=.04999)["price"]
        self.assertAlmostEqual((down - up) / .00002 / priced["price"],
                               priced["modified_duration_years"], places=6)
        self.assertAlmostEqual((down + up - 2 * priced["price"]) / .00001**2 / priced["price"],
                               priced["convexity_per_unit_annual_yield_squared"], places=4)
        inferred = risk.bond(1000, .05, 5, market_price=priced["price"])
        self.assertAlmostEqual(inferred["nominal_annual_yield_to_maturity"], .05)
        negative = risk.bond(1000, 0, 2, market_price=1100)
        self.assertLess(negative["nominal_annual_yield_to_maturity"], 0)
        with self.assertRaises(ValueError):
            risk.bond(1000, .05, 5.1, yield_rate=.03)

    def test_curve_and_compounding_reference(self):
        curve = risk.spot_curve([1, 2], [.04, .05])
        self.assertAlmostEqual(curve["discount_factors"][1], 1 / 1.05**2)
        self.assertAlmostEqual(curve["adjacent_forwards"][0]["forward_rate_annual_effective"], 1.05**2 / 1.04 - 1)
        self.assertTrue(risk.spot_curve([1, 2], [.05, .04])["end_below_front"])
        result = risk.compounding(100, .05, 2, frequency=2)
        self.assertAlmostEqual(result["simple_future_value"], 110)
        self.assertAlmostEqual(result["continuous_future_value"], 100 * math.exp(.1))
        self.assertAlmostEqual(result["periodic_future_value"], 100 * 1.025**4)
        self.assertAlmostEqual(result["periodic_discount_factor"], 1 / 1.025**4)

    def test_dcf_wacc_irr_xirr(self):
        self.assertAlmostEqual(risk.cost_of_capital(.1, .05, 60, 40, .25)["wacc"], .075)
        expected = 100 / 1.1 + 110 / 1.1**2 + 110 * 1.03 / .07 / 1.1**2
        result = risk.dcf([100, 110], .1, .03, cash=5, debt=20, shares=10)
        self.assertAlmostEqual(result["enterprise_value"], expected)
        self.assertAlmostEqual(result["value_per_share"], (expected - 15) / 10)
        self.assertAlmostEqual(risk.internal_rate([-100, 110])["irr_per_period"], .1)
        self.assertAlmostEqual(
            risk.internal_rate([-100, 110], ["2025-01-01", "2026-01-01"])["xirr_annual_effective"], .1)
        with self.assertRaises(ValueError):
            risk.internal_rate([-100, 230, -132])
        with self.assertRaises(ValueError):
            risk.dcf([100, 110], .10, .1)
        with self.assertRaises(ValueError):
            risk.internal_rate([-100, 110], ["20250101", "20260101"])


class EvaluationTests(unittest.TestCase):
    def test_binary_ordering_ties_and_calibration(self):
        result = risk.binary_forecast([.9, .9, .1, .1], [1, 0, 1, 0], bins=2)
        self.assertAlmostEqual(result["brier_score"], .41)
        self.assertAlmostEqual(result["roc_auc"], .5)
        self.assertAlmostEqual(result["average_precision"], .5)
        self.assertAlmostEqual(result["precision_recall_auc_trapezoidal"], .625)
        self.assertEqual(result["precision"], .5)
        self.assertEqual(result["recall"], .5)
        self.assertEqual(result["f1"], .5)
        self.assertEqual(result["false_negative_rate"], .5)
        self.assertEqual(result["false_positive_rate"], .5)
        self.assertEqual(len(result["reliability_bins"]), 2)
        self.assertEqual(result["reliability_bins"][0]["observed_frequency"], .5)
        impossible = risk.binary_forecast([1], [0])
        self.assertIsNone(impossible["log_loss"])
        self.assertTrue(impossible["log_loss_infinite"])
        self.assertIsNone(impossible["roc_auc"])
        self.assertAlmostEqual(risk.binary_forecast([.8], [0])["log_loss"], -math.log(.2))

    def test_forecast_error_and_reference_coverage(self):
        score = risk.point_forecast([11, 8, 5], [12, 7, 5], [10, 10, 5], [10, 10, 5])
        self.assertAlmostEqual(score["mean_absolute_error"], 2 / 3)
        self.assertAlmostEqual(score["root_mean_squared_error"], math.sqrt(2 / 3))
        self.assertEqual(score["mean_forecast_minus_actual"], 0)
        self.assertEqual(score["directional_accuracy_with_flat_as_class"], 1)
        self.assertLess(score["rmse_ratio_to_benchmark"], 1)
        self.assertEqual(risk.quantile_forecast([1, 3], [2, 2], .75)["mean_pinball_loss"], .5)
        interval = risk.interval_forecast([0, 0], [2, 2], [2, 3], confidence=.5)
        self.assertEqual(interval["empirical_coverage"], .5)
        self.assertEqual(interval["mean_width"], 2)
        self.assertEqual(interval["mean_winkler_score"], 4)

    def test_public_tool_validation_and_strict_results(self):
        for args in ([], {"operation": "place_order"}, {"operation": "bond"},
                     {"operation": "performance", "returns": [0, True]}):
            result = tool.run(args)
            self.assertTrue(result.startswith(("Supply", "Unsupported", "Missing", "Calculation")))
        result = json.loads(tool.run({"operation": "trade_metrics", "trade_pnl": [0, 1]}))
        self.assertEqual(result["input_source"], "caller-supplied")
        self.assertIsNone(result["result"]["profit_factor"])
