import math
import unittest

import numpy as np

from core.quant_backtesting import (
    parameter_sensitivity_grid,
    regime_performance_breakdown,
    survivorship_bias_check,
)
from core.quant_ml_forecasting import (
    bias_variance_bootstrap,
    breakout_reversal_probabilities,
    gmm_multidim_em,
    kernel_svm_rbf,
    mlp_backprop,
    q_learning_tabular,
    scaled_dot_product_attention,
)
from core.quant_risk_portfolio_fi import (
    arrow_debreu_sdf,
    calibrate_svensson,
    hull_white_bond_option,
    incremental_var,
    key_rate_duration,
    liquidity_adjusted_var,
    reverse_stress_test,
    robust_turnover_mvo,
    yield_to_call,
)
from core.quant_strategies_hft import (
    epps_correlation_curve,
    glosten_milgrom_spread,
    lee_ready_classify,
    momentum_carry_rank,
    simulate_exchange_lob,
)


class QuantBatch4Tests(unittest.TestCase):
    def test_strategies_and_hft_batch4(self) -> None:
        rng = np.random.default_rng(7)
        rets = (rng.normal(0.002, 0.02, size=(20, 3)) + np.array([0.01, 0.0, -0.005])).tolist()
        mom = momentum_carry_rank(
            rets,
            lookback=10,
            forwards=[100.0, 102.0, 105.0],
            spots=[102.0, 102.0, 101.0],
        )
        self.assertEqual(mom["status"], "research_only")
        self.assertAlmostEqual(sum(mom["long_short_weights"]), 0.0, places=6)
        self.assertAlmostEqual(sum(abs(w) for w in mom["long_short_weights"]), 1.0, places=6)
        self.assertEqual(sorted(mom["ranks"]), [1, 2, 3])

        gm = glosten_milgrom_spread(0.5, 0.4, 110.0, 90.0, trade_sequence=["buy", "buy", "sell"])
        self.assertAlmostEqual(gm["initial"]["mid"], 100.0, places=6)
        self.assertGreater(gm["initial"]["ask"], gm["initial"]["mid"])
        self.assertLess(gm["initial"]["bid"], gm["initial"]["mid"])
        # Two buys followed by one sell increases net belief in high value relative to prior 0.5
        self.assertGreater(gm["final"]["belief_high"], 0.5)

        req = lee_ready_classify()
        self.assertEqual(req["status"], "DATA_REQUIRED")
        lr = lee_ready_classify([100.2, 99.8, 100.0, 100.0], [99.9, 99.9, 99.9, 99.9], [100.1, 100.1, 100.1, 100.1])
        self.assertEqual(lr["classifications"][:2], [1, -1])

        t1 = np.arange(0.0, 200.0, 1.0)
        t2 = np.arange(0.3, 200.0, 1.3)
        factor = np.cumsum(rng.normal(0.0, 0.2, size=200))
        v1 = 100.0 + factor
        v2 = 50.0 + np.interp(t2, t1, factor) * 0.8
        epps = epps_correlation_curve(t1.tolist(), v1.tolist(), t2.tolist(), v2.tolist(), [0.5, 5.0])
        c_fast, c_slow = epps["curve"][0]["correlation"], epps["curve"][1]["correlation"]
        self.assertGreater(c_slow, c_fast)

        lob = simulate_exchange_lob(
            orders=[
                {"order_type": "limit", "side": "buy", "price": 100.0, "qty": 5.0, "order_id": "b1"},
                {"order_type": "limit", "side": "sell", "price": 101.0, "qty": 4.0, "order_id": "a1"},
                {"order_type": "market", "side": "buy", "qty": 3.0, "order_id": "m1"},
                {"order_type": "cancel", "order_id": "b1"},
            ],
        )
        self.assertEqual(lob["status"], "simulation_only")
        self.assertEqual(lob["trade_count"], 1)
        self.assertEqual(lob["trades"][0]["price"], 101.0)
        self.assertEqual(lob["trades"][0]["qty"], 3.0)
        self.assertEqual(len(lob["resting_bids"]), 0)
        self.assertAlmostEqual(lob["resting_asks"][0]["qty"], 1.0, places=6)

    def test_risk_portfolio_fi_batch4(self) -> None:
        cov = [[0.04, 0.01], [0.01, 0.09]]
        w = [0.6, 0.4]
        rst = reverse_stress_test(w, cov, loss_threshold=0.25)
        self.assertAlmostEqual(rst["implied_loss"], 0.25, places=8)
        self.assertGreater(rst["mahalanobis_sigma_distance"], 1.0)

        rng = np.random.default_rng(11)
        rets = rng.normal(0.0005, 0.015, size=120).tolist()
        lvar = liquidity_adjusted_var(rets, avg_spread_pct=0.004, spread_vol_pct=0.001, confidence=0.95)
        self.assertGreater(lvar["liquidity_adjusted_var"], lvar["parametric_var"])

        ivar = incremental_var(w, cov, asset_index=0, confidence=0.95)
        self.assertAlmostEqual(
            ivar["incremental_var"],
            ivar["portfolio_var"] - ivar["portfolio_var_without_asset"],
            places=8,
        )

        mvo = robust_turnover_mvo(
            expected_returns=[0.08, 0.12, 0.05],
            covariance=[[0.04, 0.01, 0.0], [0.01, 0.09, 0.01], [0.0, 0.01, 0.02]],
            prev_weights=[0.5, 0.3, 0.2],
            turnover_limit=0.25,
            uncertainty_kappa=0.3,
        )
        self.assertEqual(mvo["status"], "hypothetical_only")
        self.assertAlmostEqual(sum(mvo["weights"]), 1.0, places=5)
        self.assertLessEqual(mvo["turnover"], 0.25 + 1e-4)

        ytc = yield_to_call(1000.0, 0.08, years_to_call=5.0, call_price=1040.0, market_price=1060.0)
        self.assertLess(ytc["pricing_error"], 1e-4)
        self.assertLess(ytc["yield_to_call"], 0.08)

        krd = key_rate_duration([1.0, 3.0, 5.0], [0.04, 0.045, 0.05], [50.0, 50.0, 1050.0])
        self.assertGreater(krd["sum_key_rate_durations"], 3.0)
        self.assertGreater(krd["key_rate_durations"][2]["key_rate_duration"], krd["key_rate_durations"][0]["key_rate_duration"])

        mats = [0.5, 1.0, 2.0, 5.0, 10.0]
        rates = [0.04, 0.042, 0.045, 0.05, 0.054]
        call_hw = hull_white_bond_option(0.1, 0.015, mats, rates, 1.0, 5.0, 0.80, kind="call")
        put_hw = hull_white_bond_option(0.1, 0.015, mats, rates, 1.0, 5.0, 0.80, kind="put")
        # Analytical zero-coupon bond option put-call parity: C - P = P(0,S) - K * P(0,T)
        lhs = call_hw["price"] - put_hw["price"]
        rhs = call_hw["p_0_S"] - 0.80 * call_hw["p_0_T"]
        self.assertAlmostEqual(lhs, rhs, places=8)

        nss = calibrate_svensson([0.5, 1.0, 2.0, 5.0, 10.0, 20.0], [0.04, 0.043, 0.046, 0.051, 0.055, 0.056])
        self.assertLess(nss["in_sample_rate_rmse"], 5e-4)

        # Complete 2-state market payoff [[1, 1], [1.2, 0.8]]
        sdf = arrow_debreu_sdf([[1.0, 1.0], [1.2, 0.8]], [0.95, 0.99], physical_probs=[0.5, 0.5])
        self.assertTrue(sdf["arbitrage_free_positive"])
        self.assertLess(sdf["pricing_residual_l2"], 1e-4)
        self.assertAlmostEqual(sum(sdf["state_prices"]), 0.95, places=3)

    def test_ml_forecasting_and_backtesting_batch4(self) -> None:
        # Non-linear concentric XOR-like data where RBF SVM & MLP shine
        x_cls = [[-1.0, -1.0], [1.0, 1.0], [-1.0, 1.0], [1.0, -1.0], [-0.9, -0.8], [0.9, 0.9], [-0.8, 1.0], [0.8, -0.9]]
        y_cls = [0, 0, 1, 1, 0, 0, 1, 1]
        svm = kernel_svm_rbf(x_cls, y_cls, gamma=1.5, c_reg=5.0, query_features=[[0.95, 0.95], [-0.95, 0.95]])
        self.assertGreaterEqual(svm["train_accuracy"], 0.875)
        self.assertEqual(svm["query_predictions"], [0, 1])

        mlp = mlp_backprop(x_cls, y_cls, hidden_units=8, epochs=600, learning_rate=0.2, seed=42)
        self.assertGreaterEqual(mlp["train_accuracy"], 0.875)

        att = scaled_dot_product_attention([[1.0, 0.0], [0.0, 1.0]], [[1.0, 0.0], [0.0, 1.0]], [[10.0], [20.0]])
        for row in att["attention_weights"]:
            self.assertAlmostEqual(sum(row), 1.0, places=8)
        self.assertGreater(att["output"][1][0], att["output"][0][0])

        rng = np.random.default_rng(19)
        c1 = rng.normal([0.0, 0.0], 0.3, size=(25, 2))
        c2 = rng.normal([4.0, 4.0], 0.4, size=(25, 2))
        gmm = gmm_multidim_em(np.vstack((c1, c2)).tolist(), n_components=2, seed=7)
        self.assertEqual(len(gmm["means"]), 2)
        self.assertAlmostEqual(sum(gmm["weights"]), 1.0, places=6)

        ql = q_learning_tabular(
            transitions=[[0, 0, 0.0, 0, False], [0, 1, 10.0, 1, True], [1, 0, 0.0, 1, True]],
            n_states=2,
            n_actions=2,
            gamma=0.9,
            alpha=0.5,
            epochs=100,
        )
        self.assertEqual(ql["greedy_policy"][0], 1)
        self.assertGreater(ql["state_values"][0], 9.0)

        x_bv = np.linspace(-2.0, 2.0, 40).tolist()
        y_bv = [0.5 * x * x - 0.3 * x + 0.05 * math.sin(3 * x) for x in x_bv]
        bv = bias_variance_bootstrap(x_bv, y_bv, degrees=[1, 2], n_bootstrap=30, seed=4)
        for item in bv["decomposition"]:
            self.assertLess(item["decomposition_gap"], 1e-10)

        unavail = breakout_reversal_probabilities(prices=[100.0] * 10, resistance=105.0)
        self.assertEqual(unavail["status"], "PROBABILITY_UNAVAILABLE")

        px_series = (100.0 * np.cumprod(1.0 + rng.normal(0.001, 0.015, size=60))).tolist()
        cur = px_series[-1]
        brk = breakout_reversal_probabilities(px_series, resistance=cur * 1.05, support=cur * 0.95, horizon_bars=12)
        self.assertEqual(brk["status"], "calibrated")
        self.assertAlmostEqual(brk["probability_sum"], 1.0, places=8)

        grid = parameter_sensitivity_grid((100.0 * np.cumprod(1.0 + rng.normal(0.002, 0.01, size=80))).tolist(), [3, 5], [10, 15, 20], cost_bps=5.0)
        self.assertEqual(grid["combinations_tested"], 6)

        reg = regime_performance_breakdown(rng.normal(0.001, 0.012, size=80).tolist(), vol_window=15)
        self.assertEqual(
            reg["regimes"]["low_volatility"]["count"] + reg["regimes"]["high_volatility"]["count"],
            reg["evaluated_periods"],
        )

        act_r = [[0.01] * 24, [0.015] * 24]
        dead_r = [[-0.01] * 24, [-0.005] * 24]
        surv = survivorship_bias_check(act_r, dead_r, delisting_return=-0.4, periods=12)
        self.assertGreater(surv["annualized_survivorship_bias"], 0.0)


if __name__ == "__main__":
    unittest.main()
