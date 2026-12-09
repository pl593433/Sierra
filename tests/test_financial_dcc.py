import json
import math
import unittest

import numpy as np

from core.financial_dcc import filter_dcc, fit_dcc


class FinancialDynamicCorrelationTests(unittest.TestCase):
    @staticmethod
    def fixture(rows=520):
        target = np.array([[1.0, 0.25], [0.25, 1.0]])
        state = target
        panel = []
        generator = np.random.default_rng(813)
        for _ in range(rows):
            scale = np.sqrt(np.diag(state))
            correlation = state / np.outer(scale, scale)
            shock = np.linalg.cholesky(correlation) @ generator.normal(size=2)
            panel.append(shock.tolist())
            state = 0.1 * target + 0.32 * np.outer(shock, shock) + 0.58 * state
        return panel

    def test_filter_matches_hand_calculated_path_loss_and_forecast(self):
        result = filter_dcc([[1, 2], [-1, 0.5]], [[1, 0.3], [0.3, 1]], 0.1, 0.8)
        first = np.array([[1, 0.3], [0.3, 1]])
        second_correlation = 0.47 / math.sqrt(1.3)
        second = np.array([[1, second_correlation], [second_correlation, 1]])
        next_correlation = 0.356 / math.sqrt(1.165)
        forecast = [[1, next_correlation], [next_correlation, 1]]
        np.testing.assert_allclose(result["correlation_path"], [first, second])
        np.testing.assert_allclose(result["correlation_forecast"], forecast)
        x, y = np.array([1, 2]), np.array([-1, 0.5])
        direct = (np.log(np.linalg.det(first)) + x @ np.linalg.solve(first, x)
                  + np.log(np.linalg.det(second)) + y @ np.linalg.solve(second, y)) / 2
        self.assertAlmostEqual(result["gaussian_correlation_loss"], direct)

    def test_zero_alpha_preserves_correlation_and_recent_is_bounded(self):
        target = [[4, 0.6], [0.6, 1]]
        panel = [[2, 3], [1, -4], [3, -2]]
        result = filter_dcc(panel, target, 0, 0.5, recent=1)
        np.testing.assert_allclose(result["correlation_path"], [[[1, 0.3], [0.3, 1]]])
        np.testing.assert_allclose(result["correlation_forecast"], [[1, 0.3], [0.3, 1]])
        self.assertEqual(result["path_start_index"], 2)
        empty = filter_dcc(panel, target, 0, 0.5, recent=0)
        self.assertEqual(empty["correlation_path"], [])
        self.assertEqual(empty["path_start_index"], 3)

    def test_fit_and_filter_agree_and_correlations_are_positive_definite(self):
        panel = self.fixture()
        result = fit_dcc(panel, holdout=100, recent=100)
        self.assertEqual(result["fit"]["selected_candidate"], "dynamic_correlation")
        self.assertTrue(result["fit"]["dynamic_optimizer_converged"])
        self.assertLess(result["fit"]["training_gaussian_correlation_loss"],
                        result["fit"]["constant_correlation_training_loss"] - 0.02)
        self.assertLess(result["persistence"], 1)
        self.assertEqual(result["holdout"]["observations"], 100)
        matrices = np.array(result["correlation_path"] + [result["correlation_forecast"]])
        np.testing.assert_allclose(np.diagonal(matrices, axis1=-2, axis2=-1), 1)
        self.assertGreater(float(np.linalg.eigvalsh(matrices).min()), 0)
        replay = filter_dcc(panel, result["target"], result["alpha"], result["beta"], recent=100)
        self.assertEqual(result["correlation_path"], replay["correlation_path"])
        self.assertEqual(result["correlation_forecast"], replay["correlation_forecast"])
        json.dumps(result, allow_nan=False)

    def test_holdout_changes_only_forecasts_after_changed_observation(self):
        panel = self.fixture(rows=210)
        original = fit_dcc(panel, holdout=20, recent=20)
        changed_panel = panel[:190] + [[3, -3]] + panel[191:]
        changed = fit_dcc(changed_panel, holdout=20, recent=20)
        self.assertEqual(original["target"], changed["target"])
        self.assertEqual(original["fit"], changed["fit"])
        self.assertEqual(original["alpha"], changed["alpha"])
        self.assertEqual(original["beta"], changed["beta"])
        self.assertEqual(original["correlation_path"][0], changed["correlation_path"][0])
        self.assertNotEqual(original["correlation_path"][1], changed["correlation_path"][1])
        self.assertNotEqual(original["holdout"]["gaussian_correlation_loss"],
                            changed["holdout"]["gaussian_correlation_loss"])
        train = filter_dcc(panel[:190], original["target"], original["alpha"], original["beta"])
        self.assertEqual(train["correlation_forecast"], original["correlation_path"][0])

    def test_iteration_budget_status_is_disclosed(self):
        result = fit_dcc(self.fixture(rows=100), max_iterations=1)
        self.assertFalse(result["fit"]["dynamic_optimizer_converged"])
        self.assertEqual(result["fit"]["selected_start_iterations"], 1)

    def test_invalid_bounds_rank_and_shapes_are_rejected(self):
        panel = [[1, 0], [0, 1]]
        target = [[1, 0], [0, 1]]
        cases = (
            lambda: filter_dcc(panel, target, -0.1, 0.8),
            lambda: filter_dcc(panel, target, 0.2, 0.8),
            lambda: filter_dcc(panel, [[1, 0.1], [0.2, 1]], 0.1, 0.8),
            lambda: filter_dcc(panel, [[1, 1], [1, 1]], 0.1, 0.8),
            lambda: filter_dcc(panel, [[1, 1e308], [1e308, 1]], 0.1, 0.8),
            lambda: filter_dcc(panel, [[1, 0, 0], [0, 1, 0]], 0.1, 0.8),
            lambda: filter_dcc([[1, 0], [0]], target, 0.1, 0.8),
            lambda: filter_dcc([[1, float("nan")]], target, 0.1, 0.8),
            lambda: filter_dcc([[1001, 0]], target, 0.1, 0.8),
            lambda: filter_dcc(panel * 1001, target, 0.1, 0.8),
            lambda: filter_dcc(panel, target, 0.1, 0.8, recent=101),
            lambda: fit_dcc([[1, 1], [-1, -1]] * 20),
            lambda: fit_dcc(panel * 20, holdout=1),
            lambda: fit_dcc(panel * 20, max_iterations=161),
        )
        for index, calculate in enumerate(cases):
            with self.subTest(index=index), self.assertRaises(ValueError):
                calculate()


if __name__ == "__main__":
    unittest.main()
