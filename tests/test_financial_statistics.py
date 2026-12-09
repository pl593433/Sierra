"""Deterministic numerical fixtures and read-only action boundary tests."""

import json
import math
import unittest

import numpy as np

from actions.financial_statistics import run
from core import financial_distributions as dist
from core import financial_statistics as stats


class DistributionTests(unittest.TestCase):
    def test_known_mass_and_density_values(self):
        cases = [
            ("bernoulli", [.25], 1, "pmf", .25),
            ("binomial", [4, .5], 2, "pmf", .375),
            ("hypergeometric", [5, 2, 2], 1, "pmf", .6),
            ("geometric", [.25], 2, "pmf", .1875),
            ("poisson", [2], 1, "pmf", 2 * math.exp(-2)),
            ("negative_binomial", [2, .5], 1, "pmf", .25),
            ("normal", [0, 1], 0, "pdf", 1 / math.sqrt(2 * math.pi)),
            ("lognormal", [0, 1], 1, "pdf", 1 / math.sqrt(2 * math.pi)),
            ("uniform", [0, 2], 1, "pdf", .5),
            ("exponential", [2], 2, "pdf", math.exp(-1) / 2),
            ("weibull", [2, 2], 2, "pdf", math.exp(-1)),
            ("cauchy", [1, 2], 1, "pdf", 1 / (2 * math.pi)),
            ("pareto", [2, 3], 2, "pdf", 1.5),
            ("gamma", [2, 1], 1, "pdf", math.exp(-1)),
            ("beta", [2, 2], .5, "pdf", 1.5),
            ("student_t", [1], 0, "pdf", 1 / math.pi),
            ("chi_square", [2], 2, "pdf", math.exp(-1) / 2),
            ("f", [2, 2], 1, "pdf", .25),
            ("empirical", [1, 1, 2, 3], 1, "pmf", .5),
        ]
        for family, params, point, key, expected in cases:
            with self.subTest(family=family):
                found = dist.evaluate(family, params, points=[point])["points"][0][key]
                self.assertAlmostEqual(found, expected, places=11)
                self.assertEqual(dist.sample(family, params, 4, 17), dist.sample(family, params, 4, 17))

    def test_invert_continuous_cdfs_and_keep_tail_precision(self):
        for family, params in (
            ("normal", [1, 2]), ("lognormal", [.1, .3]), ("uniform", [-4, 6]),
            ("exponential", [3]), ("weibull", [.7, 5]), ("cauchy", [-1, 3]), ("pareto", [2, 3]),
        ):
            with self.subTest(family=family):
                cases = dist.evaluate(family, params, probabilities=[.01, .5, .95])["quantiles"]
                for case in cases:
                    point = dist.evaluate(family, params, points=[case["value"]])["points"][0]
                    self.assertAlmostEqual(point["cdf"], case["probability"], places=10)
                    self.assertAlmostEqual(point["cdf"] + point["survival"], 1.0)
        far = dist.evaluate("normal", [0, 1], points=[12])["points"][0]
        self.assertAlmostEqual(far["survival"] / 1.776482112077679e-33, 1.0, places=11)

    def test_discrete_quantiles_and_fit(self):
        result = dist.evaluate("binomial", [4, .5], points=[2, 2.5], probabilities=[.1, .5, .9])
        self.assertEqual([r["value"] for r in result["quantiles"]], [1, 2, 3])
        self.assertEqual(result["points"][1]["pmf"], 0.0)
        self.assertAlmostEqual(result["points"][0]["cdf"], .6875)
        self.assertAlmostEqual(result["points"][0]["survival"], .3125)
        self.assertEqual(dist.fit("normal", [1, 3])["params"], [2., 1.])
        self.assertEqual(dist.fit("bernoulli", [0, 1, 1])["params"], [2 / 3])
        self.assertEqual(dist.fit("exponential", [1, 3])["params"], [2.0])
        with self.assertRaisesRegex(ValueError, "unavailable"):
            dist.evaluate("gamma", [2, 1], probabilities=[.5])


class MatrixAndProbabilityTests(unittest.TestCase):
    def test_matrix_solve_and_decompositions(self):
        a = [[4, 2], [2, 3]]
        self.assertEqual(stats.matrix_operation("solve", a, vector=[8, 7])["solution"], [1.25, 1.5])
        lower = np.array(stats.matrix_operation("cholesky", a)["lower_triangular"])
        np.testing.assert_allclose(lower @ lower.T, a)
        svd = stats.matrix_operation("svd", a)
        np.testing.assert_allclose(np.asarray(svd["left_vectors"]) @ np.diag(svd["singular_values"])
                                   @ np.asarray(svd["right_vectors_transposed"]), a)
        eig = stats.matrix_operation("symmetric_eigen", a)
        vectors = np.array(eig["eigenvector_columns"])
        np.testing.assert_allclose(np.asarray(a) @ vectors, vectors @ np.diag(eig["ascending_eigenvalues"]))
        with self.assertRaises(ValueError):
            stats.matrix_operation("solve", [[1, 2], [2, 4]], vector=[1, 2])

    def test_integral_and_uniform_spectrum_reference(self):
        self.assertEqual(stats.numerical_integral([0, 2, 6], [0, 1, 3])["integral"], 9)
        samples = np.cos(2 * np.pi * np.arange(32) / 8).tolist()
        peak = stats.spectrum(samples)["peaks"][0]
        self.assertEqual(peak["frequency"], .125)
        self.assertAlmostEqual(peak["amplitude"], 1.)

    def test_probability_tables_bayes_and_combinatorics(self):
        table = stats.probability_table([[8, 0], [0, 8], [0, 0]])
        self.assertEqual(table["column_given_row"], [[1., 0.], [0., 1.], None])
        self.assertAlmostEqual(table["mutual_information_bits"], 1.)
        independent = stats.probability_table([[3, 6], [2, 4]])
        self.assertAlmostEqual(independent["mutual_information_bits"], 0.)
        posterior = stats.bayes_hypotheses([.2, .8], [.8, .1])
        self.assertAlmostEqual(posterior["evidence_probability"], .24)
        self.assertAlmostEqual(posterior["posterior"][0], 2 / 3)
        self.assertEqual(stats.bayes_hypotheses([.2, .8], [0, 0])["status"], "PROBABILITY_UNAVAILABLE")
        self.assertEqual(stats.combinatorics(5, 2), {"combinations": 10, "permutations": 20})


class InferenceTests(unittest.TestCase):
    def test_describe_correlation_and_regression(self):
        summary = stats.describe([1, 2, 3, 3, 6], [0, .5, 1])
        self.assertEqual(summary["modes"], [3])
        self.assertAlmostEqual(summary["sample_variance"], 3.5)
        self.assertEqual([r["value"] for r in summary["quantiles"]], [1, 3, 6])
        self.assertAlmostEqual(stats.association([1, 2, 3], [5, 2, -1])["correlation"], -1.)
        self.assertAlmostEqual(stats.association([1, 1, 2, 3], [1, 1, 4, 9], "spearman")["correlation"], 1.)
        design = [[0, 0], [1, 0], [0, 1], [1, 1], [2, 1]]
        fit = stats.regression([1, 3, 4, 6, 8], design)
        self.assertAlmostEqual(fit["intercept"], 1.)
        np.testing.assert_allclose(fit["coefficients"], [2, 3])
        self.assertAlmostEqual(fit["in_sample_r_squared"], 1.)
        self.assertAlmostEqual(stats.association([0, 1, 1, 2], [0, 2, 1, 3], "partial",
                                                 controls=[[0], [0], [1], [1]])["correlation"], 1.)
        with self.assertRaises(ValueError):
            stats.regression([1, 2, 3, 4], [[1, 2], [2, 4], [3, 6], [4, 8]])

    def test_ties_constant_values_and_outlier_fences(self):
        rank = stats.association([1, 1, 2], [1, 2, 3], "kendall")
        self.assertAlmostEqual(rank["correlation"], math.sqrt(2 / 3))
        with self.assertRaises(ValueError):
            stats.association([1e-99] * 10, list(range(10)))
        self.assertEqual(stats.describe([1e-99] * 10)["sample_sd"], 0.)
        flags = stats.outliers([0, 1, 2, 3, 100], "iqr")
        self.assertEqual(flags["zero_based_indices"], [4])
        self.assertEqual(stats.outliers([1e-99] * 10, "z_score")["outlier_count"], 0)

    def test_inference_and_multiple_testing_references(self):
        result = stats.z_test_mean([2, 2, 2, 2], 2)
        self.assertAlmostEqual(result["z"], 2.)
        self.assertAlmostEqual(result["two_sided_p"], 0.0455002638963584)
        p = [.01, .04, .03]
        np.testing.assert_allclose(stats.adjusted_p(p, "holm")["adjusted_p"], [.03, .06, .06])
        np.testing.assert_allclose(stats.adjusted_p(p, "benjamini_hochberg")["adjusted_p"], [.03, .04, .04])
        boot = stats.resample([3, 3, 3], "bootstrap_mean", seed=9)
        self.assertEqual(boot["percentile_interval"], [3., 3.])
        test = stats.resample([1, 1, 1], "permutation_mean_difference", paired_values=[1, 1], seed=4)
        self.assertEqual(test["two_sided_monte_carlo_p"], 1.)

    def test_action_contract_and_nonfinite_rejection(self):
        output = json.loads(run({"operation": "regression", "target": [1, 3, 5], "features": [[0], [1], [2]]}))
        self.assertAlmostEqual(output["result"]["coefficients"][0], 2.)
        self.assertIn("Unsupported", run({"operation": "place_live_order"}))
        self.assertIn("Unexpected", run({"operation": "describe", "values": [1, 2], "token": "secret"}))
        self.assertIn("unavailable", run({"operation": "describe", "values": [True, 2]}))
        self.assertIn("unavailable", run({"operation": "describe", "values": [math.nan, 2]}))
        self.assertIn("unavailable", run({"operation": "matrix", "method": "solve", "matrix": [[1], [2, 3]], "vector": [1, 2]}))
        self.assertIn("unavailable", run({"operation": "resample", "values": [1] * 5000,
                                           "method": "bootstrap_mean", "repetitions": 10000}))


if __name__ == "__main__":
    unittest.main()
