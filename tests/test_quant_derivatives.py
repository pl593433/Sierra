import math
import unittest

import numpy as np

from core.financial_analysis import european_option
from core import quant_derivatives_ext as qd


class QuantDerivativesTests(unittest.TestCase):
    def test_full_bsm_greeks_agree_with_finite_differences(self):
        s, k, t, r, v, q = 105.0, 100.0, 0.75, 0.05, 0.22, 0.01
        g = qd.bsm_full_greeks(s, k, t, r, v, "call", q)

        ds, dv, dt = 1e-3, 1e-5, 1e-5
        # Vanna = dDelta/dVol
        vanna_fd = (european_option(s, k, t, r, v + dv, "call", q)["delta"]
                    - european_option(s, k, t, r, v - dv, "call", q)["delta"]) / (2 * dv)
        self.assertAlmostEqual(g["vanna"], vanna_fd, places=4)

        # Vomma = dVega/dVol
        vomma_fd = (european_option(s, k, t, r, v + dv, "call", q)["vega_per_unit_volatility"]
                    - european_option(s, k, t, r, v - dv, "call", q)["vega_per_unit_volatility"]) / (2 * dv)
        self.assertAlmostEqual(g["vomma"], vomma_fd, places=2)

        # Speed = dGamma/dS
        speed_fd = (european_option(s + ds, k, t, r, v, "call", q)["gamma"]
                    - european_option(s - ds, k, t, r, v, "call", q)["gamma"]) / (2 * ds)
        self.assertAlmostEqual(g["speed"], speed_fd, places=5)

        # Zomma = dGamma/dVol
        zomma_fd = (european_option(s, k, t, r, v + dv, "call", q)["gamma"]
                    - european_option(s, k, t, r, v - dv, "call", q)["gamma"]) / (2 * dv)
        self.assertAlmostEqual(g["zomma"], zomma_fd, places=4)

        # Charm = -dDelta/dt (with T decreasing as time passes -> (delta(t-dt)-delta(t+dt))/(2dt))
        charm_fd = (european_option(s, k, t - dt, r, v, "call", q)["delta"]
                    - european_option(s, k, t + dt, r, v, "call", q)["delta"]) / (2 * dt)
        self.assertAlmostEqual(g["charm"], charm_fd, places=4)

        pg = qd.portfolio_greeks(
            [{"kind": "call", "strike": 100, "years": 0.5, "volatility": 0.2, "quantity": 1},
             {"kind": "put", "strike": 100, "years": 0.5, "volatility": 0.2, "quantity": -1}],
            spot=102.0, rate=0.05, spot_shifts=[95.0, 105.0],
        )
        self.assertAlmostEqual(pg["portfolio_greeks"]["delta"], 1.0, places=5)

    def test_black76_bachelier_trees_pde_lsm_heston_merton_and_exotics(self):
        bsm_call = european_option(100.0, 100.0, 1.0, 0.05, 0.2, "call", 0.0)["price"]
        fwd = 100.0 * math.exp(0.05)
        b76 = qd.black76_option(fwd, 100.0, 1.0, 0.05, 0.2, "call")["price"]
        self.assertAlmostEqual(b76, bsm_call, places=9)

        bach_c = qd.bachelier_option(100.0, 100.0, 1.0, 0.05, 20.0, "call")["price"]
        bach_p = qd.bachelier_option(100.0, 100.0, 1.0, 0.05, 20.0, "put")["price"]
        self.assertAlmostEqual(bach_c, bach_p, places=9)

        crr_eu = qd.binomial_tree_option(100.0, 100.0, 1.0, 0.05, 0.2, "put", steps=150, american=False)["price"]
        bsm_put = european_option(100.0, 100.0, 1.0, 0.05, 0.2, "put")["price"]
        self.assertAlmostEqual(crr_eu, bsm_put, delta=0.05)

        crr_am = qd.binomial_tree_option(100.0, 100.0, 1.0, 0.05, 0.2, "put", steps=150, american=True)["price"]
        self.assertGreater(crr_am, crr_eu)

        tri_am = qd.trinomial_tree_option(100.0, 100.0, 1.0, 0.05, 0.2, "put", steps=80, american=True)["price"]
        self.assertAlmostEqual(tri_am, crr_am, delta=0.05)

        pde_eu = qd.crank_nicolson_option_pde(100.0, 100.0, 1.0, 0.05, 0.2, "call", nx=120, nt=100)["price"]
        self.assertAlmostEqual(pde_eu, bsm_call, delta=0.05)

        lsm = qd.lsm_american_option(100.0, 100.0, 1.0, 0.05, 0.2, "put", paths=1500, steps=30, seed=1)
        self.assertAlmostEqual(lsm["price"], crr_am, delta=0.35)

        # Heston near-zero vol-of-vol recovers BSM
        hes = qd.heston_option(100.0, 100.0, 1.0, 0.05, 0.04, 2.0, 0.04, 1e-4, 0.0, "call")["price"]
        self.assertAlmostEqual(hes, bsm_call, delta=0.02)

        # Merton zero jump intensity recovers BSM
        mjd = qd.merton_jump_option(100.0, 100.0, 1.0, 0.05, 0.2, 0.0, 0.0, 0.1, "call")["price"]
        self.assertAlmostEqual(mjd, bsm_call, places=9)

        # Digital call + digital put = e^{-rT}
        dc = qd.exotic_option("digital_call", 100.0, 100.0, 1.0, 0.05, 0.2)["price"]
        dp = qd.exotic_option("digital_put", 100.0, 100.0, 1.0, 0.05, 0.2)["price"]
        self.assertAlmostEqual(dc + dp, math.exp(-0.05), places=9)

        # Down-and-out + down-and-in = vanilla
        do = qd.exotic_option("barrier_call", 100.0, 100.0, 1.0, 0.05, 0.2, barrier=85.0, barrier_kind="down_out")["price"]
        di = qd.exotic_option("barrier_call", 100.0, 100.0, 1.0, 0.05, 0.2, barrier=85.0, barrier_kind="down_in")["price"]
        self.assertAlmostEqual(do + di, bsm_call, places=8)

        asian = qd.exotic_option("geometric_asian_call", 100.0, 100.0, 1.0, 0.05, 0.2)["price"]
        self.assertTrue(0.0 < asian < bsm_call)

    def test_sabr_svi_bipower_var_swap_and_implied_corr(self):
        ks = [80.0, 90.0, 100.0, 110.0, 120.0]
        ivs = [qd.sabr_implied_vol(100.0, k, 1.0, 0.25, 0.5, -0.3, 0.4) for k in ks]
        cal = qd.sabr_calibrate(100.0, 1.0, ks, ivs, beta=0.5)
        self.assertLess(cal["rmse_iv"], 0.01)

        k_log = [-0.3, -0.15, 0.0, 0.15, 0.3]
        w_true = [0.04 + 0.08 * (-0.3 * k + math.sqrt(k * k + 0.04)) for k in k_log]
        svi = qd.svi_fit(k_log, w_true)
        self.assertLess(svi["rmse_total_variance"], 0.005)
        self.assertEqual(svi["butterfly_violations"], 0)

        rng = np.random.default_rng(1)
        rets = rng.normal(0.0, 0.01, 100)
        rets[50] = 0.08
        bv = qd.bipower_jump_variation(rets.tolist())
        self.assertGreater(bv["jump_variation"], 0.0)

        # Variance swap & implied correlation
        strikes = [80.0, 90.0, 100.0, 110.0, 120.0]
        otm_mids = [
            european_option(100.0, k, 1.0, 0.05, 0.2, "put" if k < 100.0 else "call")["price"]
            for k in strikes
        ]
        vs = qd.variance_swap_strike(100.0 * math.exp(0.05), 1.0, 0.05, strikes, otm_mids)
        self.assertTrue(0.10 < vs["fair_volatility_strike"] < 0.35)

        ic = qd.implied_correlation(0.15, [0.20, 0.20], [0.5, 0.5])
        self.assertAlmostEqual(ic["implied_correlation"], 0.125, places=6)
