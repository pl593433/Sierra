import math
import unittest

import numpy as np

from core import quant_risk_portfolio_fi as qrp


class QuantRiskPortfolioFiTests(unittest.TestCase):
    def test_risk_cornish_fisher_euler_var_ruin_merton_and_ee(self):
        rng = np.random.default_rng(1)
        rets = rng.normal(0.001, 0.02, 200).tolist()
        cf = qrp.cornish_fisher_var_es(rets, 0.95)
        self.assertGreater(cf["gaussian_es_loss"], cf["gaussian_var_loss"])

        dec = qrp.portfolio_var_decomposition([0.6, 0.4], [[0.04, 0.01], [0.01, 0.09]], confidence=0.95)
        self.assertAlmostEqual(dec["euler_sum_check"], dec["portfolio_var"], places=10)
        self.assertAlmostEqual(sum(dec["component_share"]), 1.0, places=10)

        ror_pos = qrp.risk_of_ruin(0.6, 1.5, 0.05, ruin_drawdown=0.5)
        self.assertTrue(0.0 <= ror_pos["risk_of_ruin"] < 0.5)
        ror_neg = qrp.risk_of_ruin(0.3, 1.0, 0.05, ruin_drawdown=0.5)
        self.assertEqual(ror_neg["risk_of_ruin"], 1.0)

        mc = qrp.merton_credit_model(120.0, 80.0, 0.25, 0.05, 1.0)
        self.assertAlmostEqual(mc["equity_value"] + mc["debt_value"], 120.0, places=9)
        self.assertGreater(mc["risk_neutral_default_prob"], 0.0)

        ee = qrp.counterparty_ee_pfe(0.0, 0.0, 0.1, 1.0, steps=10, paths=300, seed=2)
        self.assertGreater(ee["peak_pfe"], ee["epe"])

    def test_portfolio_mvo_bl_min_cvar_and_attribution(self):
        mu = [0.08, 0.12, 0.15]
        cov = [[0.04, 0.005, 0.0], [0.005, 0.09, 0.01], [0.0, 0.01, 0.16]]
        mv = qrp.mean_variance_optimize(mu, cov, objective="min_variance", risk_free_rate=0.02)
        self.assertAlmostEqual(sum(mv["weights"]), 1.0, places=5)
        ms = qrp.mean_variance_optimize(mu, cov, objective="max_sharpe", risk_free_rate=0.02)
        self.assertGreaterEqual(ms["sharpe_ratio"], mv["sharpe_ratio"])
        md = qrp.mean_variance_optimize(mu, cov, objective="max_diversification")
        self.assertGreaterEqual(md["diversification_ratio"], 1.0)
        ef = qrp.mean_variance_optimize(mu, cov, objective="efficient_frontier", frontier_points=5)
        self.assertEqual(len(ef["frontier"]), 5)

        bl = qrp.black_litterman([0.5, 0.3, 0.2], cov, [[0.0, 1.0, -1.0]], [0.04])
        self.assertAlmostEqual(sum(bl["unconstrained_posterior_weights"]), 1.0, places=8)

        rng = np.random.default_rng(11)
        asset_rets = rng.normal(0.001, 0.02, size=(40, 3)).tolist()
        cvar_p = qrp.min_cvar_portfolio(asset_rets, confidence=0.95)
        self.assertAlmostEqual(sum(cvar_p["weights"]), 1.0, places=5)
        self.assertTrue(all(w >= -1e-7 for w in cvar_p["weights"]))

        facs = rng.normal(0.0005, 0.01, size=(40, 2))
        rp = 0.0002 + 1.2 * facs[:, 0] - 0.5 * facs[:, 1]
        attr = qrp.factor_attribution(rp.tolist(), facs.tolist())
        self.assertAlmostEqual(attr["factor_betas"][0], 1.2, places=6)

    def test_fixed_income_irs_cds_vasicek_cir_and_ns_calibration(self):
        dfs = [math.exp(-0.05 * t) for t in (0.5, 1.0, 1.5, 2.0)]
        irs = qrp.interest_rate_swap(1_000_000.0, 0.05, [0.5, 1.0, 1.5, 2.0], dfs)
        irs_at_par = qrp.interest_rate_swap(1_000_000.0, irs["par_swap_rate"], [0.5, 1.0, 1.5, 2.0], dfs)
        self.assertAlmostEqual(irs_at_par["swap_npv"], 0.0, places=5)

        cds = qrp.credit_hazard_cds(0.02, 0.4, 5.0, payment_freq=4, risk_free_rate=0.04)
        self.assertAlmostEqual(cds["par_cds_spread"], 0.02 * 0.6, delta=0.001)

        vas = qrp.short_rate_bond("vasicek", 0.05, 0.5, 0.05, 0.01, 5.0)
        cir = qrp.short_rate_bond("cir", 0.05, 0.5, 0.05, 0.01, 5.0)
        self.assertTrue(0.0 < vas["bond_price"] < 1.0)
        self.assertTrue(cir["feller_satisfied"])

        mats = [0.5, 1.0, 2.0, 5.0, 10.0, 20.0]
        # Synthetic NS curve at lambda=1.5
        lam = 1.5
        rates = [
            0.05 - 0.015 * ((1 - math.exp(-t / lam)) / (t / lam))
            + 0.02 * (((1 - math.exp(-t / lam)) / (t / lam)) - math.exp(-t / lam))
            for t in mats
        ]
        cal = qrp.calibrate_nelson_siegel(mats, rates)
        self.assertLess(cal["in_sample_rate_rmse"], 1e-4)
