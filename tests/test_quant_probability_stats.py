import math
import unittest

import numpy as np

from core import quant_probability as qp
from core import quant_statistics as qs


class QuantProbabilityAndStatsTests(unittest.TestCase):
    def test_probability_bounds_bayes_and_mgf_cf(self):
        mk = qp.probability_bounds("markov", mean=2.0, threshold=10.0)
        self.assertAlmostEqual(mk["upper_bound"], 0.2)
        ch = qp.probability_bounds("chebyshev", sd=2.0, deviation=6.0)
        self.assertAlmostEqual(ch["upper_bound"], 1.0 / 9.0)
        hf = qp.probability_bounds("hoeffding", n=100, low=0.0, high=1.0, deviation=0.1)
        self.assertAlmostEqual(hf["one_sided_bound"], math.exp(-2.0))
        jg = qp.probability_bounds("jensen_gap", values=[1.0, 2.0, 3.0], convex_fn="square")
        self.assertGreater(jg["jensen_gap"], 0.0)

        nb = qp.bayesian_conjugate("normal_normal", observations=[2.0, 4.0], known_sd=1.0, prior_mean=0.0, prior_sd=1.0)
        self.assertAlmostEqual(nb["posterior_mean"], 2.0)

        cf = qp.empirical_mgf_cf([0.0, 1.0], [0.0, 1.0])
        self.assertAlmostEqual(cf["evaluations"][0]["cf_real"], 1.0)

    def test_extended_distributions_cdf_quantile_and_ks_gof(self):
        # Chi-square(2) is Exponential(scale=2): CDF(2) = 1 - e^-1
        chi2 = qp.extended_distribution("chi_square", [2.0], points=[2.0], probabilities=[1.0 - math.exp(-1.0)])
        self.assertAlmostEqual(chi2["points"][0]["cdf"], 1.0 - math.exp(-1.0), places=9)
        self.assertAlmostEqual(chi2["quantiles"][0]["value"], 2.0, places=7)

        # Student-t symmetry and quantile round-trip
        st = qp.extended_distribution("student_t", [5.0], points=[0.0, 2.015048], probabilities=[0.5, 0.95])
        self.assertAlmostEqual(st["points"][0]["cdf"], 0.5, places=10)
        self.assertAlmostEqual(st["points"][1]["cdf"], 0.95, places=5)
        self.assertAlmostEqual(st["quantiles"][1]["value"], 2.015048, places=4)

        # Beta(2, 2): CDF(x) = 3x^2 - 2x^3; at 0.5 -> 0.5, at 0.2 -> 0.104
        bt = qp.extended_distribution("beta", [2.0, 2.0], points=[0.2], probabilities=[0.104])
        self.assertAlmostEqual(bt["points"][0]["cdf"], 0.104, places=9)
        self.assertAlmostEqual(bt["quantiles"][0]["value"], 0.2, places=7)

        # Gamma, F, Poisson, GEV, GPD, Inverse-Gaussian, Skew-Normal, Truncated-Normal
        for name, params, pt in (
            ("gamma", [3.0, 2.0], 6.0),
            ("f", [4.0, 10.0], 2.0),
            ("poisson", [3.5], 3),
            ("logistic", [0.0, 1.0], 1.2),
            ("laplace", [0.0, 1.0], -0.5),
            ("rayleigh", [2.0], 2.0),
            ("gumbel", [0.0, 1.0], 1.0),
            ("frechet", [2.5, 1.0, 0.0], 1.5),
            ("gev", [0.0, 1.0, 0.2], 0.8),
            ("gpd", [0.0, 1.0, 0.25], 1.5),
            ("inverse_gaussian", [2.0, 3.0], 1.5),
            ("inverse_gamma", [3.0, 2.0], 1.0),
            ("skew_normal", [0.0, 1.0, 2.0], 0.5),
            ("truncated_normal", [0.0, 1.0, -1.0, 1.0], 0.0),
            ("discrete_uniform", [1, 6], 3),
            ("beta_binomial", [5, 2.0, 3.0], 2),
        ):
            res = qp.extended_distribution(name, params, points=[pt], probabilities=[0.5], sample_size=10, seed=1)
            self.assertTrue(0.0 <= res["points"][0]["cdf"] <= 1.0, name)
            self.assertEqual(len(res["samples"]), 10, name)

        rng = np.random.default_rng(11)
        samples = rng.laplace(0.0, 1.0, 200).tolist()
        ks = qp.kolmogorov_smirnov_test(samples, "laplace", [0.0, 1.0])
        self.assertGreater(ks["asymptotic_p_value"], 0.05)

        mvn = qp.multivariate_normal_or_t("multivariate_t", [0.0, 0.0], [[1.0, 0.5], [0.5, 1.0]], points=[[0.0, 0.0]], df=5.0, sample_size=8, seed=2)
        self.assertEqual(len(mvn["samples"]), 8)

    def test_copulas_evt_and_esscher(self):
        cl = qp.copula_evaluate("clayton", [0.1, 0.5], [0.1, 0.5], theta=2.0, sample_size=20, seed=3)
        self.assertAlmostEqual(cl["lower_tail_dependence"], 2.0 ** (-0.5), places=9)
        self.assertEqual(cl["upper_tail_dependence"], 0.0)

        gb = qp.copula_evaluate("gumbel", [0.8], [0.8], theta=2.0)
        self.assertAlmostEqual(gb["upper_tail_dependence"], 2.0 - math.sqrt(2.0), places=9)

        t_cop = qp.copula_evaluate("student_t", [0.2], [0.2], theta=0.5, df=4.0, sample_size=10, seed=4)
        self.assertGreater(t_cop["lower_tail_dependence"], 0.0)

        rng = np.random.default_rng(19)
        losses = rng.pareto(3.0, size=400).tolist()
        evt = qp.evt_pot_gpd(losses, threshold=0.5, confidence=0.99)
        self.assertGreater(evt["evt_expected_shortfall"], evt["evt_var"])

        tilt = qp.esscher_tilt([-0.02, 0.0, 0.03, 0.05], theta=5.0)
        self.assertAlmostEqual(sum(tilt["radon_nikodym_weights"]), 1.0, places=10)
        self.assertGreater(tilt["tilted_mean"], tilt["physical_mean"])

    def test_extended_statistics_and_regressions(self):
        rob = qs.robust_stats([1.0, 2.0, 2.0, 3.0, 100.0])
        self.assertEqual(rob["median"], 2.0)

        t1 = qs.hypothesis_test("one_sample_t", values=[1.0, 2.0, 3.0, 4.0], null_mean=2.5)
        self.assertAlmostEqual(t1["two_sided_p"], 1.0, places=9)

        anova = qs.hypothesis_test("one_way_anova", groups=[[1.0, 2.0, 1.5], [5.0, 6.0, 5.5]])
        self.assertLess(anova["p_value"], 0.01)

        rng = np.random.default_rng(5)
        X = rng.normal(size=(80, 3))
        y = 1.0 + 2.0 * X[:, 0] - 1.5 * X[:, 1] + rng.normal(0, 0.1, size=80)
        lasso = qs.regularized_regression(y.tolist(), X.tolist(), method="lasso", alpha=0.05)
        self.assertAlmostEqual(lasso["coefficients"][0], 2.0, delta=0.2)
        self.assertAlmostEqual(lasso["coefficients"][2], 0.0, delta=0.1)

        y_bin = (X[:, 0] - X[:, 1] > 0).astype(float).tolist()
        log_reg = qs.logistic_regression(y_bin, X[:, :2].tolist(), l2=1e-2)
        self.assertGreater(log_reg["accuracy"], 0.9)

        qreg = qs.quantile_regression(y.tolist(), X[:, :2].tolist(), tau=0.5)
        self.assertAlmostEqual(qreg["coefficients"][0], 2.0, delta=0.2)

        diag = qs.regression_diagnostics_ext(y.tolist(), X.tolist())
        self.assertTrue(all(v < 5.0 for v in diag["vif"]))

        bb = qs.block_bootstrap(y.tolist(), block_length=4, repetitions=100, seed=1)
        self.assertEqual(len(bb["percentile_interval"]), 2)
        jk = qs.jackknife([1.0, 2.0, 3.0, 4.0])
        self.assertAlmostEqual(jk["jackknife_mean"], 2.5)
        kde = qs.kde_evaluate([0.0, 0.2, -0.2, 0.1, -0.1], [0.0, 5.0])
        self.assertGreater(kde["densities"][0], kde["densities"][1])
        pwr = qs.sample_size_power(0.5, alpha=0.05, power=0.8)
        self.assertGreaterEqual(pwr["n_per_group"], 60)
