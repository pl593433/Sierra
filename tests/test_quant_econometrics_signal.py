import math
import unittest

import numpy as np

from core import quant_econometrics_ext as qee
from core import quant_signal as qsig


class QuantEconometricsAndSignalTests(unittest.TestCase):
    def test_pp_johansen_granger_arma_har_cusum_hurst_did(self):
        rng = np.random.default_rng(12)
        # Stationary AR(1) -> Phillips-Perron should reject unit root
        stat = np.zeros(120)
        for t in range(1, 120):
            stat[t] = 0.4 * stat[t - 1] + rng.normal(0, 0.5)
        pp = qee.phillips_perron(stat.tolist())
        self.assertTrue(pp["reject_unit_root_5pct"])

        # Cointegrated pair: x random walk, y = 2*x + stationary
        rw = np.cumsum(rng.normal(0, 1.0, 150))
        y = 2.0 * rw + rng.normal(0, 0.2, 150)
        joh = qee.johansen_cointegration(np.column_stack((rw, y)).tolist(), lags=1)
        self.assertTrue(joh["reject_no_cointegration_5pct"])

        # Granger causality: x_{t-1} drives y_t
        x = rng.normal(size=120)
        eff = np.zeros(120)
        for t in range(1, 120):
            eff[t] = 0.8 * x[t - 1] + rng.normal(0, 0.2)
        gr = qee.granger_causality(x.tolist(), eff.tolist(), lags=1)
        self.assertTrue(gr["granger_causes_5pct"])

        arma = qee.arma_fit_forecast(stat.tolist(), p=1, q=1, d=0, holdout=15)
        self.assertLess(arma["holdout_rmse"], arma["naive_holdout_rmse"])

        rv = (0.0002 + 0.0001 * np.abs(rng.normal(size=80))).tolist()
        har = qee.har_rv(rv, holdout=10)
        self.assertGreater(har["next_forecast"], 0.0)

        es = qee.exponential_smoothing([10.0, 12.0, 14.0, 16.0, 18.0, 20.0, 22.0, 24.0], alpha=0.5, beta=0.5, horizon=2)
        self.assertEqual(len(es["forecasts"]), 2)

        # Level shift at index 30 -> CUSUM detects break near 30
        shifted = np.concatenate((rng.normal(0, 0.2, 30), rng.normal(3.0, 0.2, 30))).tolist()
        cus = qee.cusum_structural_break(shifted)
        self.assertTrue(cus["break_detected_5pct"])

        hu = qee.hurst_exponent(np.cumsum(rng.normal(size=128)).tolist(), method="dfa")
        self.assertTrue(0.1 < hu["hurst_exponent"] < 1.8)

        # DiD: treatment effect = 2.0
        did = qee.causal_panel_methods(
            "diff_in_diff",
            outcomes=[1.0, 1.1, 1.0, 1.1, 2.0, 2.1, 4.0, 4.1],
            treated=[0, 0, 1, 1, 0, 0, 1, 1],
            post=[0, 0, 0, 0, 1, 1, 1, 1],
        )
        self.assertAlmostEqual(did["att_estimate"], 2.0, delta=0.1)

    def test_signal_causal_filter_psd_wavelet_and_info_theory(self):
        # Strictly causal: changing future point does not alter earlier filtered outputs
        sig1 = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]
        sig2 = [1.0, 2.0, 3.0, 4.0, 5.0, 100.0]
        f1 = qsig.causal_filter(sig1, "lowpass_ema", alpha=0.3)["filtered"]
        f2 = qsig.causal_filter(sig2, "lowpass_ema", alpha=0.3)["filtered"]
        self.assertEqual(f1[:5], f2[:5])

        psd = qsig.power_spectral_density(np.sin(np.linspace(0, 8 * np.pi, 64)).tolist(), segments=2)
        self.assertGreater(max(psd["psd"]), 0.0)

        wt = qsig.haar_wavelet_transform([1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0])
        self.assertLess(wt["reconstruction_error"], 1e-12)

        cc = qsig.cross_correlation([0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0], [0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0], max_lag=2)
        lag0 = [row["correlation"] for row in cc["lags"] if row["lag"] == 0][0]
        self.assertAlmostEqual(lag0, 1.0, places=9)

        kl = qsig.information_metrics("kl_divergence", p=[0.5, 0.5], q=[0.5, 0.5])
        self.assertAlmostEqual(kl["bits"], 0.0, places=12)
        js = qsig.information_metrics("jensen_shannon", p=[1.0, 0.0], q=[0.0, 1.0])
        self.assertAlmostEqual(js["bits"], 1.0, places=12)

        pe = qsig.information_metrics("permutation_entropy", values=list(range(20)), order=3)
        self.assertAlmostEqual(pe["normalized_entropy"], 0.0, places=12)

        se = qsig.information_metrics("sample_entropy", values=[math.sin(i * 0.5) for i in range(40)], m=2)
        self.assertIsNotNone(se["sample_entropy"])

        rng = np.random.default_rng(7)
        s = rng.normal(size=100)
        t = np.roll(s, 1) + rng.normal(0, 0.1, size=100)
        te = qsig.information_metrics("transfer_entropy", source=s.tolist(), target=t.tolist(), bins=4)
        self.assertGreater(te["transfer_entropy_bits"], 0.05)
