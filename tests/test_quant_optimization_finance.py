import math
import unittest

from core import quant_finance_ext as qfe
from core import quant_optimization as qo


class QuantOptimizationAndFinanceTests(unittest.TestCase):
    def test_lp_qp_and_nonlinear_optimizers(self):
        # Max 3x + 2y s.t. x + y <= 4, x <= 2, y <= 3, x,y >= 0 -> opt at (2, 2) = 10? Wait: x<=2, y<=3, x+y<=4 -> (2, 2) gives 10; (1,3) gives 9 -> opt is (2, 2) = 10
        lp = qo.solve_lp([3.0, 2.0], a_ub=[[1.0, 1.0], [1.0, 0.0], [0.0, 1.0]], b_ub=[4.0, 2.0, 3.0], maximize=True)
        self.assertTrue(lp["converged"])
        self.assertAlmostEqual(lp["objective_value"], 10.0, places=8)
        self.assertLess(lp["constraint_violation"], 1e-8)

        # Two-phase with equality & >= constraint: min x + y s.t. x + 2y >= 4, x + y = 3 -> (2, 1) = 3
        lp2 = qo.solve_lp([1.0, 1.0], a_ub=[[-1.0, -2.0]], b_ub=[-4.0], a_eq=[[1.0, 1.0]], b_eq=[3.0], maximize=False)
        self.assertTrue(lp2["converged"])
        self.assertAlmostEqual(lp2["objective_value"], 3.0, places=8)

        # QP: min 0.5*(x1^2 + x2^2) s.t. x1 + x2 = 1, x >= 0 -> (0.5, 0.5), obj = 0.25
        qp = qo.solve_qp([[1.0, 0.0], [0.0, 1.0]], [0.0, 0.0], a_eq=[[1.0, 1.0]], b_eq=[1.0], lb=[0.0, 0.0], ub=[1.0, 1.0])
        self.assertTrue(qp["converged"])
        self.assertAlmostEqual(qp["x"][0], 0.5, places=5)
        self.assertAlmostEqual(qp["objective_value"], 0.25, places=6)

        for method in ("bfgs", "lbfgs", "gradient_descent", "coordinate_descent"):
            res = qo.optimize_nonlinear("(x1 - 2)^2 + (x2 + 3)^2", [0.0, 0.0], method=method)
            self.assertTrue(res["converged"], method)
            self.assertAlmostEqual(res["x"][0], 2.0, places=4, msg=method)
            self.assertAlmostEqual(res["x"][1], -3.0, places=4, msg=method)

        de = qo.optimize_nonlinear("(x1 - 1)^2 + (x2 - 2)^2", [0.0, 0.0], method="differential_evolution",
                                   bounds=[[-5.0, 5.0], [-5.0, 5.0]], seed=3)
        self.assertAlmostEqual(de["x"][0], 1.0, places=2)
        self.assertAlmostEqual(de["x"][1], 2.0, places=2)

    def test_game_theory_mdp_bandits_and_prospect(self):
        # Matching pennies: value = 0, p = [0.5, 0.5], q = [0.5, 0.5]
        mp = qo.zero_sum_game([[1.0, -1.0], [-1.0, 1.0]])
        self.assertAlmostEqual(mp["game_value"], 0.0, places=6)
        self.assertAlmostEqual(mp["row_strategy"][0], 0.5, places=5)

        mdp = qo.mdp_solve([[1.0, 0.0], [0.0, 2.0]], [[[1.0, 0.0], [0.0, 1.0]], [[0.0, 1.0], [0.0, 1.0]]], gamma=0.9)
        self.assertTrue(mdp["converged"])
        self.assertEqual(mdp["optimal_policy"], [1, 1])

        bandit = qo.bandit_simulate([0.1, 0.8], horizon=250, algorithm="ucb1", seed=4)
        self.assertGreater(bandit["arm_pulls"][1], bandit["arm_pulls"][0])

        pt = qo.prospect_theory_value([100.0, -100.0], [0.5, 0.5])
        self.assertLess(pt["prospect_value"], pt["expected_value"])  # loss aversion

    def test_kelly_utility_and_leverage(self):
        k = qfe.kelly_criterion("continuous", expected_return=0.12, volatility=0.20, risk_free_rate=0.04, fraction=0.5)
        self.assertAlmostEqual(k["full_kelly"], 2.0, places=9)
        self.assertAlmostEqual(k["fractional_kelly"], 1.0, places=9)

        kb = qfe.kelly_criterion("binary", win_prob=0.6, win_return=1.0, loss_return=1.0)
        self.assertAlmostEqual(kb["full_kelly"], 0.2, places=9)

        km = qfe.kelly_criterion("multi_asset", expected_returns=[0.10, 0.14], covariance=[[0.04, 0.0], [0.0, 0.09]], risk_free_rate=0.02)
        self.assertAlmostEqual(km["full_kelly_weights"][0], 2.0, places=8)

        util = qfe.utility_certainty_equivalent([80.0, 120.0], [0.5, 0.5], utility="crra", risk_aversion=2.0)
        self.assertLess(util["certainty_equivalent"], util["expected_wealth"])

        dl = qfe.drawdown_leverage_analysis(0.10, 0.20, [1.0, 3.0], drawdown_pct=0.50)
        self.assertAlmostEqual(dl["required_recovery_gain"], 1.0, places=9)
        self.assertGreater(dl["leverage_profiles"][1]["volatility_drag"], dl["leverage_profiles"][0]["volatility_drag"])
