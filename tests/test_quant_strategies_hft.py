import math
import unittest

import numpy as np

from core import quant_strategies_hft as qsh


class QuantStrategiesAndHftTests(unittest.TestCase):
    def test_pairs_ou_neutralize_alpha_decay_and_capacity(self):
        rng = np.random.default_rng(14)
        x = np.cumsum(rng.normal(0, 1.0, 120)) + 100.0
        # Mean-reverting spread with AR(1) phi = 0.7 -> half-life ~ -ln(2)/ln(0.7) = 1.94
        spread = np.zeros(120)
        for t in range(1, 120):
            spread[t] = 0.7 * spread[t - 1] + rng.normal(0, 0.2)
        y = 1.5 * x + spread
        ou = qsh.pairs_spread_ou(y.tolist(), x.tolist(), dt=1.0)
        self.assertAlmostEqual(ou["hedge_ratio"], 1.5, delta=0.1)
        self.assertTrue(ou["mean_reverting"])
        self.assertTrue(0.5 < ou["half_life"] < 5.0)

        neut = qsh.factor_neutralize([1.0, 4.0, 2.0, 8.0, 5.0], [[1.0], [2.0], [3.0], [4.0], [5.0]])
        self.assertLess(neut["residual_exposure_norm"], 1e-10)

        sigs = rng.normal(size=(20, 6))
        rets_h1 = 0.5 * sigs + rng.normal(0, 0.1, size=(20, 6))
        rets_h2 = 0.1 * sigs + rng.normal(0, 0.5, size=(20, 6))
        dec = qsh.alpha_decay_profile(sigs.tolist(), [rets_h1.tolist(), rets_h2.tolist()])
        self.assertGreater(dec["horizon_profile"][0]["mean_ic"], dec["horizon_profile"][1]["mean_ic"])

        cap = qsh.strategy_capacity_estimate(0.20, 1e7, 0.05)
        self.assertGreater(cap["binding_daily_capacity"], 0.0)

    def test_microstructure_queues_ofi_liquidity_ac_as_and_data_required(self):
        mm1 = qsh.queueing_metrics(3.0, 5.0, servers=1)
        self.assertTrue(mm1["stable"])
        self.assertAlmostEqual(mm1["utilization"], 0.6)
        self.assertAlmostEqual(mm1["expected_queue_length"], 0.9, places=9)

        mm2 = qsh.queueing_metrics(6.0, 5.0, servers=2)
        self.assertTrue(mm2["stable"])
        self.assertAlmostEqual(mm2["utilization"], 0.6)

        ofi = qsh.orderbook_imbalance_ofi(100.0, 30.0, 100.1, 10.0, 100.0, 20.0, 100.1, 15.0)
        self.assertGreater(ofi["microprice"], ofi["mid_price"])
        self.assertAlmostEqual(ofi["order_flow_imbalance"], 15.0)

        self.assertEqual(qsh.microstructure_liquidity_metrics("roll_spread")["status"], "DATA_REQUIRED")
        self.assertEqual(qsh.microstructure_liquidity_metrics("kyle_lambda")["status"], "DATA_REQUIRED")

        kyle = qsh.microstructure_liquidity_metrics(
            "kyle_lambda",
            price_changes=[0.01, -0.02, 0.03, -0.01, 0.02],
            signed_volumes=[100, -200, 300, -100, 200],
        )
        self.assertAlmostEqual(kyle["kyle_lambda"], 1e-4, places=7)

        vpin = qsh.microstructure_liquidity_metrics("vpin", bucket_buy_vols=[70, 30], bucket_sell_vols=[30, 70])
        self.assertAlmostEqual(vpin["vpin"], 0.4)

        hy = qsh.microstructure_liquidity_metrics(
            "hayashi_yoshida",
            times1=[0.0, 1.0, 2.0, 3.0], values1=[10.0, 11.0, 12.0, 13.0],
            times2=[0.5, 1.5, 2.5, 3.5], values2=[20.0, 22.0, 24.0, 26.0],
        )
        self.assertGreater(hy["hy_correlation"], 0.5)

        ac_twap = qsh.almgren_chriss(1000.0, 1.0, 5, 0.2, 0.01, risk_aversion=0.0)
        self.assertAlmostEqual(ac_twap["trade_schedule"][0], 200.0, places=6)
        self.assertAlmostEqual(sum(ac_twap["trade_schedule"]), 1000.0, places=6)

        as_mm = qsh.avellaneda_stoikov(100.0, inventory=5.0, risk_aversion=0.1, volatility=0.5, time_remaining=1.0, order_intensity_k=1.5)
        self.assertLess(as_mm["reservation_price"], 100.0)  # long inventory lowers quotes
        self.assertGreater(as_mm["ask_quote"], as_mm["bid_quote"])
