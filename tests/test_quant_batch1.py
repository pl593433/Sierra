import math
import unittest

from core import quant_core_math as qcm
from core import quant_optimization as qo


class QuantBatch1Tests(unittest.TestCase):
    def test_core_math_sets_sparse_taylor_2d_improper_fem_richardson(self):
        st = qcm.set_operations("intersection", [1, 2, 3], [2, 3, 4])
        self.assertEqual(st["elements"], [2, 3])
        gr = qcm.asymptotic_growth([10, 100])
        self.assertGreater(gr["comparisons"][1]["O_n2"], gr["comparisons"][1]["O_n_log_n"])

        # Sparse 3x3 diagonal/tridiagonal solve: [[2, -1, 0], [-1, 2, -1], [0, -1, 2]] x = [1, 0, 1] -> [1, 1, 1]
        sp = qcm.sparse_csr_solve(3, [[0, 0, 2], [0, 1, -1], [1, 0, -1], [1, 1, 2], [1, 2, -1], [2, 1, -1], [2, 2, 2]], [1.0, 0.0, 1.0])
        self.assertTrue(sp["converged"])
        for val in sp["solution"]:
            self.assertAlmostEqual(val, 1.0, places=6)

        tay = qcm.taylor_expansion("exp(x)", center=0.0, degree=4, eval_x=0.2)
        self.assertAlmostEqual(tay["taylor_coefficients"][2], 0.5, places=4)
        self.assertLess(tay["abs_error"], 1e-4)

        m2d = qcm.multiple_integral_2d("x * y", [0.0, 2.0], [0.0, 3.0], nx=6, ny=6)
        self.assertAlmostEqual(m2d["integral"], 9.0, places=9)

        imp = qcm.improper_integral("exp(-x)", a=0.0, upper_infinite=True, n=24)
        self.assertAlmostEqual(imp["integral"], 1.0, places=4)

        # -u'' = 2 on [0, 1], u(0)=u(1)=0 -> exact u(x) = x*(1-x), u(0.5)=0.25
        fem = qcm.fem_1d_poisson("2", length=1.0, n_elements=20)
        self.assertAlmostEqual(fem["u"][10], 0.25, places=4)

        rich = qcm.richardson_extrapolation("x^3", 0.0, 2.0, n=8)
        self.assertAlmostEqual(rich["integral"], 4.0, places=9)
        self.assertLess(qcm.floating_point_diagnostics()["machine_epsilon"], 1e-15)

    def test_optimization_milp_sqp_bo_ga_bimatrix_stopping_voi(self):
        # Max 5x1 + 4x2 s.t. x1 + x2 <= 3.5, 2x1 + x2 <= 5.5, x1, x2 integer >= 0 -> (2, 1) -> 14
        milp = qo.solve_milp_branch_bound([5.0, 4.0], [[1.0, 1.0], [2.0, 1.0]], [3.5, 5.5], [0, 1], maximize=True)
        self.assertTrue(milp["converged"])
        self.assertAlmostEqual(milp["objective_value"], 14.0, places=6)

        # Min x1^2 + x2^2 s.t. x1 + x2 - 2 = 0 -> (1, 1), obj = 2
        sqp = qo.sqp_penalty_nlp("x1^2 + x2^2", [0.0, 0.0], eq_exprs=["x1 + x2 - 2"])
        self.assertTrue(sqp["converged"])
        self.assertAlmostEqual(sqp["objective_value"], 2.0, delta=0.05)

        bo = qo.bayesian_optimize("(x - 1.5)^2", [[0.0, 3.0]], n_init=5, n_iter=10, seed=1)
        self.assertAlmostEqual(bo["x"][0], 1.5, delta=0.35)

        ga = qo.genetic_algorithm("(x1 - 1)^2 + (x2 + 1)^2", [[-3.0, 3.0], [-3.0, 3.0]], pop_size=20, generations=30, seed=2)
        self.assertLess(ga["objective_value"], 0.1)

        # Prisoner's Dilemma: unique pure Nash at (Defect=1, Defect=1)
        pd = qo.bimatrix_nash([[3.0, 0.0], [5.0, 1.0]], [[3.0, 5.0], [0.0, 1.0]])
        self.assertEqual(pd["equilibria_found"], 1)
        self.assertEqual(pd["equilibria"][0]["row_strategy"], [0.0, 1.0])

        stop = qo.optimal_stopping_tree(100.0, 100.0, 1.0, 0.05, 0.2, steps=40, kind="put")
        self.assertGreater(stop["optimal_stopping_value"], 5.5)

        voi = qo.value_of_information([[10.0, 0.0], [0.0, 10.0]], [0.5, 0.5], [[0.9, 0.1], [0.1, 0.9]])
        self.assertAlmostEqual(voi["evpi"], 5.0, places=9)
        self.assertAlmostEqual(voi["evsi"], 4.0, places=9)
