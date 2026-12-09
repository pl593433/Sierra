import math
import unittest

import numpy as np

from core import quant_derivatives_ext as qd
from core import quant_econometrics_ext as qee
from core import quant_signal as qsig


class QuantBatch3Tests(unittest.TestCase):
    def test_econometrics_sarimax_vecm_figarch_ekf_ukf_decompose_dfm(self):
        rng = np.random.default_rng(1)
        t = np.arange(48)
        y = 10.0 + 2.0 * np.sin(2 * math.pi * t / 4.0) + 0.1 * t + rng.normal(0, 0.2, 48)
        sx = qee.sarimax_fit_forecast(y.tolist(), p=1, d=0, seasonal_p=1, season_len=4, holdout=8)
        self.assertLess(sx["holdout_rmse"], sx["naive_holdout_rmse"])

        rw = np.cumsum(rng.normal(0, 1.0, 80))
        y2 = 2.0 * rw + rng.normal(0, 0.2, 80)
        vc = qee.vecm_fit(np.column_stack((rw, y2)).tolist(), lags=1)
        self.assertEqual(len(vc["error_correction_speeds_alpha"]), 2)

        fig = qee.figarch_filter(rng.normal(0, 0.015, 60).tolist(), d_frac=0.4)
        self.assertGreater(fig["next_variance_forecast"], 0.0)

        ukf = qee.ekf_ukf_filter([0.1, 0.2, 0.15, 0.3, 0.25], state_expr="0.9*x", obs_expr="x", method="ukf")
        ekf = qee.ekf_ukf_filter([0.1, 0.2, 0.15, 0.3, 0.25], state_expr="0.9*x", obs_expr="x", method="ekf")
        self.assertAlmostEqual(ukf["filtered_states"][-1], ekf["filtered_states"][-1], delta=0.05)

        dec = qee.seasonal_decompose(y.tolist(), period=4, model="additive")
        self.assertEqual(len(dec["seasonal"]), 48)

        panel = np.column_stack((y, 2 * y + rng.normal(0, 0.1, 48), -y + rng.normal(0, 0.1, 48))).tolist()
        dfm = qee.dynamic_factor_extract(panel, n_factors=1)
        self.assertGreater(dfm["explained_variance_ratio"][0], 0.85)

    def test_signal_apen_diff_entropy_and_z_transform(self):
        apen = qsig.information_metrics("approximate_entropy", values=[math.sin(i * 0.4) for i in range(40)], m=2)
        self.assertGreaterEqual(apen["approximate_entropy"], 0.0)
        de = qsig.information_metrics("differential_entropy", values=np.random.default_rng(2).normal(0, 1, 200).tolist())
        # Normal(0,1) differential entropy = 0.5*ln(2*pi*e) ~ 1.4189 nats
        self.assertAlmostEqual(de["differential_entropy_nats"], 0.5 * math.log(2 * math.pi * math.e), delta=0.25)

        zt = qsig.laplace_z_transform([1.0], [1.0, -0.5], [[1.0, 0.0]], kind="z")
        self.assertTrue(zt["bibo_stable"])
        self.assertAlmostEqual(zt["evaluations"][0]["real"], 2.0, places=9)

    def test_derivatives_bates_vg_dupire_psor_bachelier_iv_ssvi_fwd_vol_rk(self):
        # Bates with 0 jumps matches Heston
        hes = qd.heston_option(100.0, 100.0, 1.0, 0.05, 0.04, 2.0, 0.04, 0.3, -0.5, "call")["price"]
        bat = qd.bates_option(100.0, 100.0, 1.0, 0.05, 0.04, 2.0, 0.04, 0.3, -0.5, 0.0, 0.0, 0.1, "call")["price"]
        self.assertAlmostEqual(bat, hes, places=8)

        vg_c = qd.variance_gamma_option(100.0, 100.0, 1.0, 0.05, 0.2, 0.2, -0.1, "call")["price"]
        self.assertTrue(5.0 < vg_c < 20.0)

        dup = qd.dupire_local_vol(100.0, 100.0, 1.0, 0.05, 0.02, 0.08, -0.3, 0.0, 0.2)
        self.assertGreater(dup["local_volatility"], 0.05)

        psor = qd.american_pde_psor(100.0, 100.0, 1.0, 0.05, 0.2, "put", nx=60, nt=60)
        crr = qd.binomial_tree_option(100.0, 100.0, 1.0, 0.05, 0.2, "put", steps=100, american=True)["price"]
        self.assertAlmostEqual(psor["price"], crr, delta=0.1)

        b_px = qd.bachelier_option(100.0, 102.0, 0.5, 0.03, 18.0, "call")["price"]
        b_iv = qd.bachelier_implied_vol(100.0, 102.0, 0.5, 0.03, b_px, "call")
        self.assertAlmostEqual(b_iv["normal_implied_vol"], 18.0, places=6)

        ssvi = qd.ssvi_surface_and_arbitrage([-0.2, 0.0, 0.2], [0.25, 1.0], [0.01, 0.04], rho=-0.3, eta=0.8, gamma_p=0.5)
        self.assertEqual(ssvi["calendar_arbitrage_violations"], 0)

        fv = qd.forward_volatility(0.5, 0.20, 1.0, 0.24)
        self.assertGreater(fv["forward_volatility"], 0.24)

        rk = qd.realized_kernel_vol(np.random.default_rng(5).normal(0, 0.01, 60).tolist(), bandwidth=3)
        self.assertGreater(rk["annualized_vol"], 0.0)
