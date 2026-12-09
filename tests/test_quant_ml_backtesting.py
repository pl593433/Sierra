import math
import unittest

import numpy as np

from core import quant_backtesting as qb
from core import quant_ml_forecasting as qml


class QuantMlAndBacktestingTests(unittest.TestCase):
    def test_ml_trees_gbdt_svm_kmeans_gmm_drift_shapley(self):
        rng = np.random.default_rng(1)
        x = rng.normal(size=(80, 2))
        y = (x[:, 0] + x[:, 1] > 0).astype(int)

        dt = qml.decision_tree_classify(x.tolist(), y.tolist(), x[:5].tolist(), max_depth=3, criterion="entropy")
        self.assertGreater(dt["train_accuracy"], 0.85)
        self.assertEqual(len(dt["test_predictions"]), 5)

        y_reg = (2.0 * x[:, 0] - 0.5 * x[:, 1]).tolist()
        gb = qml.gbdt_regress(x.tolist(), y_reg, x[:3].tolist(), n_estimators=20)
        self.assertLess(gb["train_rmse"], 0.5)

        svm = qml.linear_svm(x.tolist(), y.tolist(), x[:4].tolist(), epochs=100, seed=2)
        self.assertGreater(svm["train_accuracy"], 0.85)

        pts = np.vstack((rng.normal(-3, 0.3, (20, 2)), rng.normal(3, 0.3, (20, 2)))).tolist()
        km = qml.kmeans_cluster(pts, k=2, seed=3)
        self.assertEqual(len(set(km["labels"])), 2)

        gmm_x = np.concatenate((rng.normal(-2, 0.5, 40), rng.normal(2, 0.5, 40))).tolist()
        gm = qml.gmm_em(gmm_x, k=2, seed=4)
        self.assertTrue(gm["means"][0] < 0.0 < gm["means"][1])

        drift = qml.concept_drift_psi(rng.normal(0, 1, 100).tolist(), rng.normal(2, 1, 100).tolist())
        self.assertEqual(drift["drift_level"], "significant")

        shap = qml.shapley_linear_attribution([2.0, -1.0], [3.0, 4.0], [1.0, 2.0], intercept=0.5)
        self.assertLess(shap["efficiency_gap"], 1e-12)

    def test_forecasting_probabilities_and_brier_decomposition(self):
        unavail = qml.directional_scenario_probabilities()
        self.assertEqual(unavail["status"], "PROBABILITY_UNAVAILABLE")

        probs = qml.directional_scenario_probabilities(expected_return=0.10, volatility=0.20, horizon_days=5)
        self.assertAlmostEqual(probs["probability_sum"], 1.0, places=12)

        rng_px = qml.expected_price_range(100.0, 0.20, horizon_days=1)
        self.assertTrue(rng_px["lower_price"] < 100.0 < rng_px["upper_price"])

        bd = qml.brier_decomposition_reliability([0.1, 0.2, 0.8, 0.9, 0.5, 0.7], [0, 0, 1, 1, 1, 1], bins=3)
        self.assertAlmostEqual(bd["brier_score"], bd["decomposition_check"], places=10)

        platt = qml.platt_scaling([-2.0, -1.0, -0.5, 0.5, 1.0, 2.0], [0, 0, 0, 1, 1, 1], [0.0])
        self.assertTrue(0.2 < platt["calibrated_query_probs"][0] < 0.8)

    def test_backtesting_ratios_psr_dsr_pbo_and_leakage(self):
        rng = np.random.default_rng(7)
        strat = (0.001 + rng.normal(0, 0.01, 120)).tolist()
        bench = rng.normal(0.0003, 0.01, 120).tolist()
        perf = qb.extended_performance_metrics(strat, benchmark_returns=bench)
        self.assertIn("sortino_ratio", perf)
        self.assertIn("omega_ratio", perf)
        self.assertIn("information_ratio", perf)

        psr = qb.probabilistic_sharpe_ratio(strat, benchmark_sr=0.0)
        dsr = qb.deflated_sharpe_ratio(strat, num_trials=20)
        self.assertLess(dsr["dsr"], dsr["psr_vs_zero"])
        self.assertAlmostEqual(psr["psr"], dsr["psr_vs_zero"], places=10)

        # Pure noise trials -> PBO should be measurable
        noise_trials = rng.normal(0, 0.01, size=(60, 6)).tolist()
        pbo = qb.probability_backtest_overfitting(noise_trials, n_partitions=6)
        self.assertTrue(0.0 <= pbo["pbo"] <= 1.0)

        clean_lk = qb.leakage_audit([100, 200, 300], [100, 200, 300], [200, 300, 400])
        self.assertTrue(clean_lk["leakage_free"])
        bad_lk = qb.leakage_audit([150, 200], [100, 200], [200, 300])
        self.assertFalse(bad_lk["leakage_free"])
