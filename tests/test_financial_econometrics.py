import itertools
import json
import math
import unittest

import numpy as np

from actions.financial_econometrics import run
from core import financial_econometrics as econ


class StationarityTests(unittest.TestCase):
    def test_paired_statistics_match_manual_reference(self):
        rng = np.random.default_rng(170)
        values = rng.standard_normal(100)
        delta = np.diff(values)
        y = delta[2:]
        design = np.column_stack((values[2:-1], delta[1:-1], delta[:-2], np.ones(len(y))))
        inv = np.linalg.inv(design.T @ design)
        beta = inv @ design.T @ y
        residual = y - design @ beta
        adf = beta[0] / math.sqrt(inv[0,0] * (residual @ residual) / (len(y)-4))
        tapered_variance = np.var(values)
        centered = values - values.mean()
        for i in range(1,4):
            tapered_variance += (2*(4-i)/4) * np.sum(centered[i:] * centered[:-i]) / len(values)
        kpss = np.sum(np.square(np.cumsum(centered))) / len(values)**2 / tapered_variance
        result = econ.stationarity(values.tolist(), 2, 3)
        self.assertAlmostEqual(result["adf"]["statistic"], adf)
        self.assertAlmostEqual(result["kpss"]["statistic"], kpss)
        self.assertAlmostEqual(result["adf"]["critical_value_5pct"], -2.8918307730370025)
        self.assertEqual(result["finding"], "consistent_with_stationarity")

    def test_trending_random_walk_diagnostic_and_degenerate_rejection(self):
        rng = np.random.default_rng(988)
        data = np.cumsum(rng.standard_normal(200))
        result = econ.stationarity(data.tolist(), deterministic="trend")
        self.assertEqual(result["kpss"]["critical_value_5pct"], .146)
        self.assertEqual(result["adf"]["observations"], 198)
        with self.assertRaises(ValueError):
            econ.stationarity([5]*100)
        with self.assertRaises(ValueError):
            econ.stationarity(data.tolist(), adf_lags=99)

    def test_cointegration_uses_residual_reference_distribution(self):
        rng = np.random.default_rng(11)
        x = np.cumsum(rng.standard_normal(250))
        y = 2 + 3*x + rng.standard_normal(len(x))*.1
        result = econ.cointegration(y.tolist(),x.tolist(),lags=1)
        self.assertTrue(result["reject_no_cointegration_5pct"])
        self.assertAlmostEqual(result["explanatory_coefficient"],3,places=2)
        self.assertAlmostEqual(result["critical_value_5pct"], -3.33613 - 6.1101/249 - 6.823/249**2)
        with self.assertRaises(ValueError):
            econ.cointegration((3*x+2).tolist(),x.tolist())


class DependenceTests(unittest.TestCase):
    def test_pacf_and_ljung_box(self):
        x = [0,1,1,0,-1,-1,0,1,1,0,-1,-1]
        r = econ.serial_dependence(x, 2, 1)
        rho1, rho2 = r["autocorrelations"]
        self.assertAlmostEqual(r["partial_autocorrelations"][0], rho1)
        self.assertAlmostEqual(r["partial_autocorrelations"][1], (rho2-rho1**2)/(1-rho1**2))
        expected = len(x)*(len(x)+2)*(rho1**2/(len(x)-1)+rho2**2/(len(x)-2))
        self.assertAlmostEqual(r["ljung_box"]["statistic"],expected)
        self.assertAlmostEqual(r["ljung_box"]["asymptotic_p_value"], math.erfc(math.sqrt(expected/2)))
        self.assertAlmostEqual(econ._chi_square_survival(2,4),2*math.exp(-1))
        with self.assertRaises(ValueError):
            econ.serial_dependence([3]*20)

    def test_regression_hc3_and_hac_against_matrix_reference(self):
        x = np.linspace(-1,1,25)
        y = 2 + 1.5*x + .1*np.sin(10*x)
        design = np.column_stack([np.ones(len(x)),x])
        bread = np.linalg.inv(design.T @ design)
        coeff = bread @ design.T @ y
        res = y - design@coeff
        h = np.diag(design @ bread @ design.T)
        meat = design.T @ np.diag((res/(1-h))**2) @ design
        reference = np.sqrt(np.diag(bread@meat@bread))
        result = econ.regression_diagnostics(y.tolist(),x[:,None].tolist(),"hc3")
        np.testing.assert_allclose(result["coefficients_intercept_first"],coeff,rtol=1e-12)
        np.testing.assert_allclose(result["standard_errors"],reference,rtol=1e-12)
        score = design * res[:,None]
        lags = 2
        meat = score.T @ score
        for k in range(1,lags+1):
            term = score[k:].T @ score[:-k]
            meat += (1-k/(lags+1))*(term+term.T)
        hac = econ.regression_diagnostics((y+1e5).tolist(),x[:,None].tolist(),"hac",lags)
        np.testing.assert_allclose(hac["standard_errors"],np.sqrt(np.diag(bread@meat@bread)),rtol=1e-8)
        self.assertAlmostEqual(hac["coefficients_intercept_first"][0]-1e5,coeff[0])

    def test_arch_fixture_and_directional_var(self):
        rng = np.random.default_rng(28)
        innovations = rng.standard_normal(500)
        arch = np.zeros(500)
        for i in range(1,500):
            arch[i] = math.sqrt(.1+.85*arch[i-1]**2)*innovations[i]
        sample = econ.arch_diagnostic(arch.tolist(),2)
        self.assertLess(sample["asymptotic_p_value"],.001)
        self.assertAlmostEqual(sample["asymptotic_p_value"],math.exp(-sample["lm_statistic"]/2))
        x = rng.standard_normal(500)
        y = np.r_[0,1.8*x[:-1]] + rng.standard_normal(500)*.2
        result = econ.vector_autoregression(x.tolist(),y.tolist(),1)
        self.assertGreater(result["granger"][1]["f_statistic"],1000)
        self.assertLess(result["granger"][0]["f_statistic"],25)
        self.assertTrue(result["stable_point_estimate"])


class ChangeAndStateTests(unittest.TestCase):
    def test_change_segmentation_matches_exhaustive_optimum(self):
        x = [1,1,0,1,6,7,6,6,-2,-3,-2,-2]
        penalty = 3.0
        results = []
        for k in range(3):
            for cuts in itertools.combinations(range(3,len(x)-2),k):
                bounds = (0,*cuts,len(x))
                pieces = [x[i:j] for i,j in zip(bounds,bounds[1:])]
                if min(map(len,pieces)) >= 3:
                    sse = sum(sum((v-np.mean(piece))**2 for v in piece) for piece in pieces)
                    results.append((sse+penalty*k,cuts))
        expected, cuts = min(results)
        result = econ.level_changes(x,penalty,3,2)
        self.assertAlmostEqual(result["penalized_objective"], expected)
        self.assertEqual(result["break_indices"],list(cuts))
        self.assertEqual(econ.level_changes([5]*20, penalty)["break_indices"],[])

    def test_local_level_closed_form_and_missing_value(self):
        result = econ.kalman_filter([1,777,2],1,initial_variance=1,level_variance=0,
                                    missing_indices=[1],recent=3)
        self.assertEqual(result["observations_used"],2)
        self.assertAlmostEqual(result["filtered_state"][0],1)
        self.assertAlmostEqual(result["state_covariance"][0][0],1/3)
        self.assertAlmostEqual(result["next_observation_sd_conditional"],math.sqrt(4/3))
        self.assertEqual(result["recent_states"][1]["filtered_level"],.5)
        with self.assertRaises(ValueError):
            econ.kalman_filter([1,2],1,missing_indices=[1,1])

    def test_local_trend_causal_filter_and_action_contract(self):
        values = [float(i) for i in range(25)]
        first = econ.kalman_filter(values, .2, trend_variance=.01, recent=12)
        later = econ.kalman_filter(values[:-1]+[999], .2, trend_variance=.01, recent=12)
        self.assertEqual(first["recent_states"][:-1],later["recent_states"][:-1])
        self.assertAlmostEqual(first["filtered_state"][1],1.0,places=3)
        result = json.loads(run({"operation":"kalman_filter","values":values,"observation_variance":1}))
        self.assertEqual(result["result"]["status"],"conditional_model_diagnostic")
        self.assertIn("unsupported options",run({"operation":"kalman_filter","values":values,
                                                "observation_variance":1,"account":"x"}))
        self.assertIn("Unsupported",run({"operation":"place_order"}))


class MarkovTests(unittest.TestCase):
    def test_transition_matrix_and_stationary_distribution(self):
        r = econ.markov_transitions(["A","A","B","B","B","A"], horizon=2, start="A")
        self.assertEqual(r["transition_counts"], [[1,1],[1,2]])
        np.testing.assert_allclose(r["transition_probabilities"], [[1/2,1/2],[1/3,2/3]])
        np.testing.assert_allclose(r["conditional_projection"], [5/12,7/12])
        np.testing.assert_allclose(r["unique_stationary_distribution"], [.4,.6])

    def test_unseen_outgoing_row_requires_explicit_smoothing(self):
        r = econ.markov_transitions(["A","A","B"])
        self.assertIsNone(r["transition_probabilities"][1])
        self.assertIsNone(r["conditional_projection"])
        smooth = econ.markov_transitions(["A","A","B"], smoothing=1)
        self.assertEqual(smooth["conditional_projection"], [0.5,0.5])
