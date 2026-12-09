import math
import unittest

import numpy as np

from core.financial_volatility import filter_volatility, fit_volatility


class FinancialVolatilityTests(unittest.TestCase):
    def test_garch_variance_path_and_conditional_forecast(self):
        result = filter_volatility(
            [0.2, -0.1], "garch", {"omega": 0.01, "alpha": 0.2, "beta": 0.5}, 0.04,
            horizon=60,
        )
        np.testing.assert_allclose(result["conditional_variances"], [0.04, 0.038])
        forecasts = result["forecast"]
        self.assertAlmostEqual(forecasts[0]["expected_variance"], 0.031)
        self.assertAlmostEqual(forecasts[1]["expected_variance"], 0.0317)
        self.assertAlmostEqual(forecasts[-1]["expected_variance"], 0.01 / 0.3)
        expected_loss = (math.log(0.04) + 0.04 / 0.04 + math.log(0.038) + 0.01 / 0.038) / 2
        self.assertAlmostEqual(result["gaussian_qlike"], expected_loss)

    def test_gjr_negative_shocks_and_symmetric_innovation_forecast(self):
        params = {"omega": 0.01, "alpha": 0.1, "beta": 0.4, "gamma": 0.2}
        positive = filter_volatility([0.2], "gjr_garch", params, 0.04)
        negative = filter_volatility([-0.2], "gjr_garch", params, 0.04)
        self.assertAlmostEqual(positive["forecast"][0]["expected_variance"], 0.030)
        self.assertAlmostEqual(negative["forecast"][0]["expected_variance"], 0.038)
        self.assertAlmostEqual(negative["forecast"][1]["expected_variance"], 0.0328)
        self.assertAlmostEqual(negative["persistence"], 0.6)

    def test_egarch_log_filter_and_gaussian_variance_forecast(self):
        params = {"omega": -1.1, "alpha": 0, "beta": 0.5, "gamma": -0.3}
        result = filter_volatility([0.1], "egarch", params, 0.04, horizon=3)
        expected_first = -1.1 + 0.5 * math.log(0.04) - 0.3 * 0.5
        expected_second = -1.1 + 0.5 * expected_first
        expected_third = -1.1 + 0.5 * expected_second
        path = result["forecast"]
        np.testing.assert_allclose(
            [step["expected_log_variance"] for step in path],
            [expected_first, expected_second, expected_third],
        )
        np.testing.assert_allclose(
            [step["expected_variance"] for step in path],
            [math.exp(expected_first), math.exp(expected_second + 0.045),
             math.exp(expected_third + 0.045 * 1.25)],
        )

    def test_egarch_centered_absolute_shocks_and_innovation_moment(self):
        params = {"omega": -1.0, "alpha": 0.4, "beta": 0.5, "gamma": 0.0}
        result = filter_volatility([-0.2], "egarch", params, 0.04, horizon=2)
        center = math.sqrt(2 / math.pi)
        first_log = -1 + 0.4 * (1 - center) + 0.5 * math.log(0.04)
        next_log = -1 + first_log / 2
        expected_mgf = math.exp(0.4 ** 2 / 2 - 0.4 * center) * (1 + math.erf(0.4 / math.sqrt(2)))
        self.assertAlmostEqual(result["forecast"][0]["expected_variance"], math.exp(first_log))
        self.assertAlmostEqual(result["forecast"][1]["expected_variance"], math.exp(next_log) * expected_mgf)

    def test_egarch_asymmetric_gaussian_forecast_matches_quadrature(self):
        parameters = {"omega": -4.4, "alpha": 0.7, "beta": -0.35, "gamma": -0.4}
        result = filter_volatility([0.02, 0.11], "egarch", parameters, 0.04, horizon=4)
        nodes, weights = np.polynomial.legendre.leggauss(100)
        positive_nodes = 5 * (nodes + 1)
        symmetric_nodes = np.concatenate((-positive_nodes, positive_nodes))
        density = np.exp(-symmetric_nodes ** 2 / 2) / math.sqrt(2 * math.pi)
        integration_weights = 5 * np.tile(weights, 2) * density
        innovations = (0.7 * (np.abs(symmetric_nodes) - math.sqrt(2 / math.pi))
                       - 0.4 * symmetric_nodes)
        future_moment = 1.0
        for index, step in enumerate(result["forecast"]):
            expected_variance = math.exp(step["expected_log_variance"]) * future_moment
            self.assertAlmostEqual(step["expected_variance"], expected_variance, places=12)
            future_moment *= float(np.exp((-0.35) ** index * innovations) @ integration_weights)

    @staticmethod
    def fixture():
        gaussian = np.random.default_rng(20278).normal(size=600)
        variance = 0.0004
        values = []
        for innovation in gaussian:
            shock = math.sqrt(variance) * float(innovation)
            values.append(shock)
            variance = 0.00002 + 0.18 * shock ** 2 + 0.76 * variance
        return values

    def test_seeded_fit_improves_training_baseline_and_round_trips(self):
        values = self.fixture()
        for model in ("garch", "egarch", "gjr_garch"):
            with self.subTest(model=model):
                fitted = fit_volatility(values, model, holdout=100, horizon=4)
                replay = filter_volatility(
                    values, model, fitted["parameters"], fitted["initial_variance"],
                    mean=fitted["mean"], horizon=4,
                )
                self.assertEqual(fitted["conditional_variances"], replay["conditional_variances"])
                self.assertEqual(fitted["forecast"], replay["forecast"])
                baseline_qlike = math.log(fitted["initial_variance"]) + 1
                self.assertLess(fitted["fit"]["training_gaussian_qlike"], baseline_qlike - 0.02)
                self.assertLess(abs(fitted["persistence"]), 1)
                self.assertTrue(all(value > 0 for value in fitted["conditional_variances"]))
                self.assertEqual(fitted["fit"]["training_observations"], 500)
                self.assertEqual(fitted["holdout"]["observations"], 100)
                if model == "garch":
                    self.assertTrue(fitted["fit"]["converged"])

    def test_holdout_fits_only_training_and_uses_causal_forecast(self):
        values = self.fixture()[:240]
        first = fit_volatility(values, holdout=20, estimate_mean=True, max_iterations=80)
        changed = values[:220] + [0.2] + values[221:]
        second = fit_volatility(changed, holdout=20, estimate_mean=True, max_iterations=80)
        self.assertEqual(first["parameters"], second["parameters"])
        self.assertEqual(first["fit"], second["fit"])
        self.assertEqual(first["mean"], second["mean"])
        self.assertEqual(first["conditional_variances"][:221], second["conditional_variances"][:221])
        self.assertNotEqual(first["holdout"]["gaussian_qlike"], second["holdout"]["gaussian_qlike"])
        train = filter_volatility(
            values[:220], "garch", first["parameters"], first["initial_variance"], first["mean"]
        )
        self.assertAlmostEqual(train["forecast"][0]["expected_variance"], first["conditional_variances"][220])

    def test_iteration_exhaustion_is_disclosed(self):
        result = fit_volatility(self.fixture()[:140], max_iterations=1)
        self.assertFalse(result["fit"]["converged"])
        self.assertEqual(result["fit"]["selected_start_iterations"], 1)

    def test_rejects_invalid_and_beyond_bound_inputs(self):
        params = {"omega": 0.01, "alpha": 0.2, "beta": 0.5}
        cases = (
            lambda: fit_volatility([0.01] * 40),
            lambda: fit_volatility(self.fixture()[:40], holdout=1),
            lambda: fit_volatility(self.fixture()[:40], estimate_mean=1),
            lambda: fit_volatility(self.fixture()[:40], max_iterations=251),
            lambda: filter_volatility([float("nan")], "garch", params, 0.04),
            lambda: filter_volatility([-1], "garch", params, 0.04),
            lambda: filter_volatility([0.1], "dcc_garch", params, 0.04),
            lambda: filter_volatility([0.1], "garch", params, 0.04, horizon=61),
            lambda: filter_volatility([0.1], "garch", params, 0.0),
            lambda: filter_volatility([0.1], "garch", dict(params, beta=0.8), 0.04),
            lambda: filter_volatility([0.1], "gjr_garch", dict(params, gamma=-0.3), 0.04),
            lambda: filter_volatility([0.1], "egarch", dict(params, beta=1.0, gamma=0), 0.04),
            lambda: filter_volatility([0], "egarch", {"omega": 20, "alpha": 0, "beta": 0.9,
                                                      "gamma": 0}, 1, horizon=60),
        )
        for index, calculate in enumerate(cases):
            with self.subTest(index=index), self.assertRaises(ValueError):
                calculate()


if __name__ == "__main__":
    unittest.main()
