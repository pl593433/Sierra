import math
import unittest

import numpy as np

from core import quant_core_math as qcm


class QuantCoreMathTests(unittest.TestCase):
    def test_fundamental_math_progressions_poly_complex_logic_graph_recurrence(self):
        ap = qcm.progression_analysis("arithmetic", 2, 3, 5)
        self.assertEqual(ap["nth_term"], 14.0)
        self.assertEqual(ap["partial_sum"], 40.0)

        gp = qcm.progression_analysis("geometric", 1.0, 0.5, 4)
        self.assertAlmostEqual(gp["infinite_sum"], 2.0)

        poly = qcm.polynomial_eval_roots([1, -5, 6], x=4.0)
        self.assertAlmostEqual(poly["value"], 2.0)
        roots = sorted(r["real"] for r in poly["roots"])
        self.assertAlmostEqual(roots[0], 2.0, places=9)
        self.assertAlmostEqual(roots[1], 3.0, places=9)

        c_mul = qcm.complex_operation("mul", [1, 2], [3, -4])
        self.assertEqual(c_mul, {"real": 11.0, "imag": 2.0})

        tt = qcm.logic_truth_table(["p", "q"], "p or not p")
        self.assertTrue(tt["tautology"])

        g = qcm.graph_analysis(["A", "B", "C"], [["A", "B", 2], ["B", "C", 3], ["A", "C", 10]], "A", "C", directed=True)
        self.assertEqual(g["target_distance"], 5.0)
        self.assertEqual(g["shortest_path"], ["A", "B", "C"])
        self.assertTrue(g["is_dag"])

        fib = qcm.linear_recurrence([1, 1], [0, 1], 10)
        self.assertEqual(fib["value"], 55.0)

    def test_linear_algebra_ext_psd_shrinkage_pca_ica(self):
        mat = [[4.0, 2.0], [1.0, 3.0]]
        diag = qcm.linear_algebra_ext("diagnostics", mat)
        self.assertEqual(diag["rank"], 2)
        self.assertAlmostEqual(diag["determinant"], 10.0)

        lu = qcm.linear_algebra_ext("lu", mat)
        self.assertLess(lu["reconstruction_error"], 1e-12)

        pinv = qcm.linear_algebra_ext("pseudoinverse", [[1.0, 2.0], [2.0, 4.0]])
        self.assertLess(pinv["reconstruction_error"], 1e-12)

        bad_corr = [[1.0, 0.9, 0.9], [0.9, 1.0, -0.9], [0.9, -0.9, 1.0]]
        psd = qcm.nearest_psd(bad_corr, unit_diagonal=True)
        self.assertGreaterEqual(psd["min_eigenvalue"], -1e-10)

        rng = np.random.default_rng(7)
        rets = rng.normal(0.0, 0.02, size=(40, 3)).tolist()
        lw = qcm.covariance_shrinkage(rets, target="constant_correlation")
        self.assertTrue(0.0 <= lw["shrinkage_intensity"] <= 1.0)
        self.assertGreater(lw["min_eigenvalue"], 0.0)

        # PCA & ICA on correlated signals
        s1 = np.sin(np.linspace(0, 6 * np.pi, 100))
        s2 = np.sign(np.sin(np.linspace(0, 4 * np.pi, 100)))
        mixed = np.column_stack((0.8 * s1 + 0.2 * s2, 0.3 * s1 + 0.9 * s2)).tolist()
        pca = qcm.linear_algebra_ext("pca", mixed, k=2)
        self.assertAlmostEqual(sum(pca["explained_variance_ratio"]), 1.0, places=10)
        ica = qcm.linear_algebra_ext("ica", mixed, k=2, seed=1)
        self.assertEqual(len(ica["sources"][0]), 2)

    def test_autodiff_symbolic_ode_and_heat_pde(self):
        ad = qcm.autodiff("x^2 * exp(y) + sin(x)", {"x": 1.0, "y": 0.0})
        self.assertAlmostEqual(ad["value"], 1.0 + math.sin(1.0), places=12)
        self.assertAlmostEqual(ad["gradient"]["x"], 2.0 + math.cos(1.0), places=12)
        self.assertAlmostEqual(ad["gradient"]["y"], 1.0, places=12)

        sym = qcm.symbolic_derivative("3*x^2 + sin(x)", "x")
        self.assertAlmostEqual(qcm.evaluate_expression(sym["derivative_expression"], {"x": 2.0}),
                               12.0 + math.cos(2.0), places=12)

        hess = qcm.numerical_calculus("hessian", "x^2 + 3*x*y + 2*y^2", {"x": 1.0, "y": 2.0})
        self.assertAlmostEqual(hess["hessian"][0][0], 2.0, places=4)
        self.assertAlmostEqual(hess["hessian"][0][1], 3.0, places=4)
        self.assertAlmostEqual(hess["hessian"][1][1], 4.0, places=4)

        ode = qcm.solve_ode("y", 1.0, 0.0, 1.0, steps=40, method="rk45", tol=1e-9)
        self.assertTrue(ode["converged"])
        self.assertAlmostEqual(ode["final_y"], math.e, places=6)

        xs = np.linspace(0.0, 1.0, 21)
        u0 = np.sin(np.pi * xs).tolist()
        pde = qcm.heat_equation_crank_nicolson(u0, alpha=0.1, length=1.0, t_final=0.1, nt=40)
        expected_mid = math.exp(-0.1 * (math.pi ** 2) * 0.1)
        self.assertAlmostEqual(pde["u"][10], expected_mid, delta=5e-3)

    def test_numerical_root_find_spline_and_quadrature(self):
        for method, kw in (
            ("brent", {"a": 1.0, "b": 2.0}),
            ("bisection", {"a": 1.0, "b": 2.0}),
            ("newton", {"x0": 1.5}),
            ("secant", {"x0": 1.0, "x1": 2.0}),
        ):
            res = qcm.root_find("x^2 - 2", method=method, **kw)
            self.assertTrue(res["converged"], method)
            self.assertAlmostEqual(res["root"], math.sqrt(2.0), places=9)

        spline = qcm.interpolate([0.0, 1.0, 2.0, 3.0], [0.0, 1.0, 8.0, 27.0], [1.5], method="cubic_spline")
        self.assertTrue(2.5 < spline["interpolated_y"][0] < 4.5)

        integ = qcm.integrate_expression("exp(-x^2)", 0.0, 1.0, method="adaptive_simpson", tol=1e-10)
        self.assertTrue(integ["converged"])
        gl = qcm.integrate_expression("exp(-x^2)", 0.0, 1.0, method="gauss_legendre", n=16)
        self.assertAlmostEqual(integ["integral"], gl["integral"], places=9)
