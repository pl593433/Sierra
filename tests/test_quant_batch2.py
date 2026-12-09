import math
import unittest

import numpy as np

from core import quant_probability as qp
from core import quant_statistics as qs
from core import quant_stochastic as qst


class QuantBatch2Tests(unittest.TestCase):
    def test_multinomial_skewt_stable_negbin_gev_vine_and_copula_sim(self):
        mn = qp.multinomial_evaluate(4, [0.5, 0.5], counts_list=[[2, 2]], sample_size=10, seed=1)
        self.assertAlmostEqual(mn["pmfs"][0], 0.375, places=9)

        nb = qp.extended_distribution("negative_binomial", [2, 0.5], points=[1], probabilities=[0.5], sample_size=5, seed=1)
        self.assertAlmostEqual(nb["points"][0]["cdf"], 0.5, places=9)

        st = qp.extended_distribution("skew_t", [0.0, 1.0, 1.5, 6.0], points=[0.0], probabilities=[0.5], sample_size=10, seed=1)
        self.assertTrue(0.0 < st["points"][0]["cdf"] < 1.0)

        stb = qp.extended_distribution("levy_alpha_stable", [1.5, 0.0, 1.0, 0.0], points=[0.0], probabilities=[0.5], sample_size=20, seed=2)
        self.assertAlmostEqual(stb["points"][0]["cdf"], 0.5, delta=0.03)

        rng = np.random.default_rng(7)
        maxima = [float(np.max(rng.exponential(1.0, 20))) for _ in range(40)]
        gev = qp.block_maxima_gev_fit(maxima, return_periods=[10.0, 50.0])
        self.assertGreater(gev["return_levels"][1]["return_level"], gev["return_levels"][0]["return_level"])

        u3 = np.clip(rng.uniform(0.05, 0.95, size=(20, 3)), 0.01, 0.99).tolist()
        vc = qp.vine_copula_3d(u3, ["gaussian", "clayton", "gaussian"], [0.3, 1.2, 0.2])
        self.assertTrue(math.isfinite(vc["log_likelihood"]))

        csim = qp.copula_portfolio_sim(
            [{"name": "normal", "params": [0.0, 1.0]}, {"name": "student_t", "params": [5.0]}],
            [[1.0, 0.6], [0.6, 1.0]], family="student_t", df=5.0, n_sims=400, seed=3,
        )
        self.assertGreater(csim["simulated_corr"][0][1], 0.3)

    def test_statistics_poly_glm_ancova_gmm_and_white(self):
        x = [float(i) for i in range(-4, 5)]
        y = [1.0 + 2.0 * v + 3.0 * v * v for v in x]
        poly = qs.polynomial_regression(y, x, degree=2)
        self.assertAlmostEqual(poly["coefficients_ascending"][2], 3.0, places=8)

        pois = qs.glm_poisson_gamma([1, 2, 3, 5, 7, 11], [[0.0], [0.3], [0.6], [0.9], [1.2], [1.5]], family="poisson")
        self.assertTrue(pois["converged"])
        self.assertGreater(pois["coefficients"][0], 0.0)

        anc = qs.ancova([10, 12, 14, 20, 22, 24], [0, 0, 0, 1, 1, 1], [1.0, 2.0, 3.0, 1.0, 2.0, 3.0])
        self.assertLess(anc["p_value"], 0.01)

        rng = np.random.default_rng(9)
        gm = qs.gmm_moment_estimator(rng.gamma(3.0, 2.0, 200).tolist(), family="gamma")
        self.assertTrue(1.5 < gm["shape"] < 6.0)

        wh = qs.white_heteroskedasticity_test([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], [[i] for i in range(1, 11)])
        self.assertTrue(0.0 <= wh["p_value"] <= 1.0)

    def test_stochastic_compound_vg_cox_fp_is_rej_gibbs_hmc_pf(self):
        cp = qst.simulate_advanced_process("compound_poisson", horizon=2.0, paths=300, seed=1, jump_intensity=3.0, jump_mean=1.0, jump_sd=0.5)
        self.assertAlmostEqual(cp["theoretical_mean"], 6.0)
        vg = qst.simulate_advanced_process("variance_gamma", horizon=1.0, paths=200, seed=2)
        self.assertGreater(vg["terminal_mean"], 50.0)
        cx = qst.simulate_advanced_process("cox_process", horizon=1.0, steps=20, paths=100, seed=3)
        self.assertGreater(cx["simulated_mean_count"], 0.0)

        fp = qst.fokker_planck_1d(drift_a=1.0, diffusion_b=0.5, x_min=-3.0, x_max=5.0, t_final=1.0, nx=81, nt=100, x0=0.0)
        self.assertAlmostEqual(fp["total_mass"], 1.0, delta=0.05)
        self.assertAlmostEqual(fp["density_mean"], 1.0, delta=0.15)

        imp = qst.importance_sampling("x^2", target_sd=1.0, proposal_mean=0.5, proposal_sd=1.2, samples=1000, seed=4)
        self.assertAlmostEqual(imp["estimate"], 1.0, delta=0.2)

        rej = qst.rejection_sampling("-0.5 * x^2", -3.0, 3.0, 0.0, n_target=200, seed=5)
        self.assertGreater(rej["accepted_count"], 100)

        gb = qst.gibbs_bivariate_normal(0.7, steps=800, burn_in=200, seed=6)
        self.assertAlmostEqual(gb["sample_correlation"], 0.7, delta=0.15)

        hmc = qst.hmc_sample("-0.5 * x^2", [0.0], steps=300, burn_in=50, step_size=0.25, leapfrog_steps=8, seed=7)
        self.assertGreater(hmc["acceptance_rate"], 0.5)
        self.assertAlmostEqual(hmc["posterior_mean"][0], 0.0, delta=0.25)

        pf = qst.particle_filter_1d([0.1, 0.4, 0.8, 1.0, 0.9, 1.2], n_particles=200, seed=8)
        self.assertEqual(len(pf["filtered_means"]), 6)
