import math
import unittest

from core import quant_stochastic as qst


class QuantStochasticTests(unittest.TestCase):
    def test_markov_ctmc_and_hmm(self):
        mc = qst.markov_chain_analysis([[0.8, 0.2], [0.4, 0.6]], steps=20, initial_dist=[1.0, 0.0])
        self.assertAlmostEqual(mc["stationary_distribution"][0], 2.0 / 3.0, places=6)
        self.assertAlmostEqual(mc["distribution_at_step"][0], 2.0 / 3.0, places=4)

        ctmc = qst.ctmc_transition_probs([[-1.0, 1.0], [2.0, -2.0]], t=5.0)
        self.assertAlmostEqual(ctmc["transition_matrix"][0][0], 2.0 / 3.0, places=4)
        self.assertAlmostEqual(ctmc["stationary_distribution"][0], 2.0 / 3.0, places=6)

        hmm = qst.hmm_forward_viterbi(
            [0.1, -0.2, 5.2, 4.9, 5.1],
            [0.5, 0.5],
            [[0.9, 0.1], [0.1, 0.9]],
            [0.0, 5.0],
            [1.0, 1.0],
        )
        self.assertEqual(hmm["viterbi_states"], [0, 0, 1, 1, 1])

    def test_advanced_processes_barrier_and_ito(self):
        mjd = qst.simulate_advanced_process("merton_jump_diffusion", horizon=1.0, steps=50, paths=300, seed=1)
        self.assertGreater(mjd["terminal_mean"], 0.0)

        hes = qst.simulate_advanced_process("heston", horizon=1.0, steps=50, paths=300, seed=2)
        self.assertTrue(hes["feller_satisfied"])

        hwk = qst.simulate_advanced_process("hawkes", horizon=5.0, steps=100, paths=40, seed=3, baseline_mu=2.0, alpha=0.5, beta=2.0)
        self.assertAlmostEqual(hwk["branching_ratio"], 0.25)

        fbm = qst.simulate_advanced_process("fbm", horizon=1.0, steps=32, paths=400, seed=4, hurst=0.7)
        self.assertAlmostEqual(fbm["theoretical_terminal_variance"], 1.0)

        sde = qst.simulate_advanced_process("sde_solver", horizon=1.0, steps=40, paths=200, seed=5,
                                            initial=100.0, drift_expr="0.05*x", diffusion_expr="0.2*x", scheme="milstein")
        self.assertGreater(sde["terminal_mean"], 90.0)

        # Symmetric driftless log-barrier: P(hit 110 before 90) vs P(hit 90 before 110)
        bar = qst.barrier_hitting_probability(100.0, 110.0, 90.0, drift=0.02, volatility=0.2, horizon=0.5, steps=100, paths=2000, seed=7)
        self.assertAlmostEqual(bar["mc_probability_sum"], 1.0, places=9)
        self.assertTrue(0.35 < bar["analytical_infinite_horizon_target_prob"] < 0.65)

        ito = qst.ito_lemma_transform(0.05, 0.2, "log(x)", 100.0)
        self.assertAlmostEqual(ito["f_value"], math.log(100.0))
        self.assertAlmostEqual(ito["transformed_drift"], 0.05 / 100.0 - 0.5 * (0.2 ** 2) / (100.0 ** 2), places=10)

    def test_qmc_variance_reduction_and_mcmc(self):
        sob = qst.quasi_monte_carlo("sobol", dim=3, n_points=16)
        hal = qst.quasi_monte_carlo("halton", dim=2, n_points=16)
        self.assertEqual(len(sob["points"]), 16)
        self.assertEqual(len(hal["points"][0]), 2)

        # Integral of x^2 on [0, 1] = 1/3; control variate x (mean 0.5) reduces SE sharply
        std_mc = qst.variance_reduced_mc("x^2", dim=1, samples=500, method="standard", seed=10)
        cv_mc = qst.variance_reduced_mc("x^2", dim=1, samples=500, method="control_variate", control_expr="x", control_mean=0.5, seed=10)
        self.assertAlmostEqual(cv_mc["estimate"], 1.0 / 3.0, delta=0.02)
        self.assertLess(cv_mc["standard_error"], std_mc["standard_error"])

        # Standard normal target log p(x) = -0.5 * x^2
        mc = qst.mcmc_sample("-0.5 * x^2", [0.0], steps=1500, burn_in=300, step_scale=1.2, seed=9)
        self.assertTrue(0.15 < mc["acceptance_rate"] < 0.85)
        self.assertAlmostEqual(mc["posterior_mean"][0], 0.0, delta=0.25)
        self.assertAlmostEqual(mc["posterior_sd"][0], 1.0, delta=0.25)
