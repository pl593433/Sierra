import math
import unittest

import numpy as np

from core.financial_allocation import hierarchical_risk_parity, risk_budgeting


class RiskBudgetingTests(unittest.TestCase):
    def test_diagonal_equal_and_unequal_budget_reference(self):
        covariance = [[.04, 0], [0, .16]]
        equal = risk_budgeting(covariance)
        self.assertAlmostEqual(equal["weights"][0], 2 / 3)
        self.assertAlmostEqual(equal["risk_shares"][0], .5)
        unequal = risk_budgeting(covariance, [.8, .2])
        self.assertAlmostEqual(unequal["weights"][0], .8)
        self.assertAlmostEqual(unequal["risk_shares"][0], .8)
        self.assertAlmostEqual(sum(unequal["volatility_contributions"]), unequal["portfolio_volatility"])

    def test_correlated_budget_converges_and_covariance_scale_is_preserved(self):
        covariance = np.array([[.09,.024,-.008],[.024,.04,.001],[-.008,.001,.01]])
        budget = [.2,.3,.5]
        report = risk_budgeting(covariance.tolist(), budget)
        weights = np.array(report["weights"])
        self.assertAlmostEqual(float(weights.sum()), 1)
        self.assertGreaterEqual(float(weights.min()), 0)
        np.testing.assert_allclose(report["risk_shares"], budget, atol=1e-8)
        self.assertAlmostEqual(report["portfolio_variance"], float(weights @ covariance @ weights))
        scaled = risk_budgeting((covariance * 100).tolist(), budget)
        np.testing.assert_allclose(scaled["weights"], weights, atol=1e-8)
        self.assertAlmostEqual(scaled["portfolio_volatility"], 10 * report["portfolio_volatility"])

    def test_zero_budget_excludes_asset_and_unstable_covariance_needs_shrinkage(self):
        report = risk_budgeting([[1,.2],[.2,1]], [1,0])
        self.assertEqual(report["weights"], [1,0])
        self.assertEqual(report["risk_shares"], [1,0])
        with self.assertRaisesRegex(ValueError, "singular"):
            risk_budgeting([[1,1],[1,1]])
        stabilized = risk_budgeting([[1,1],[1,1]], shrinkage=.1)
        self.assertEqual(stabilized["weights"], [.5,.5])
        self.assertAlmostEqual(stabilized["portfolio_volatility"], math.sqrt(.95))

    def test_invalid_inputs_are_rejected(self):
        for matrix in ([[1,2],[2,1]], [[1,.5],[.1,1]], [[1,0],[0,0]],
                       [[True]], [[1,float("inf")],[0,1]], [[1],[1]]):
            with self.subTest(matrix=matrix), self.assertRaises(ValueError):
                risk_budgeting(matrix)
        with self.assertRaises(ValueError):
            risk_budgeting([[1,0],[0,1]], [0,0])
        with self.assertRaisesRegex(ValueError, "shrinkage"):
            risk_budgeting([[1]], shrinkage=2)


class HierarchicalParityTests(unittest.TestCase):
    def test_block_covariance_reference_and_tree(self):
        matrix = [[1,.7,0,0],[.7,1,0,0],[0,0,4,2.8],[0,0,2.8,4]]
        report = hierarchical_risk_parity(matrix)
        np.testing.assert_allclose(report["weights"], [.4,.4,.1,.1])
        self.assertEqual(report["leaf_order"], [0,1,2,3])
        self.assertEqual([(row["left"],row["right"]) for row in report["merges"]],
                         [(0,1),(2,3),(4,5)])
        self.assertAlmostEqual(report["merges"][-1]["distance"], math.sqrt(.5))
        self.assertAlmostEqual(sum(report["risk_shares"]), 1)
        self.assertAlmostEqual(sum(report["variance_contributions"]), report["portfolio_variance"])

    def test_single_asset_and_input_order_independent_without_ties(self):
        single = hierarchical_risk_parity([[.09]])
        self.assertEqual(single["weights"], [1])
        self.assertEqual(single["merges"], [])
        self.assertAlmostEqual(single["portfolio_volatility"], .3)
        original = np.array([[1,.8,.2,0],[.8,1,0,0],[.2,0,4,1.2],[0,0,1.2,4]])
        weights = hierarchical_risk_parity(original.tolist())["weights"]
        ordering = [2,3,0,1]
        reordered = hierarchical_risk_parity(original[np.ix_(ordering, ordering)].tolist())["weights"]
        np.testing.assert_allclose(reordered, np.array(weights)[ordering], atol=1e-12)
