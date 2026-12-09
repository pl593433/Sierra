import math
import unittest

from core.financial_timeseries import descriptive_regime, ewma_volatility, range_volatility, simulate_process, time_series_profile, walk_forward_ar


class TimeSeriesTests(unittest.TestCase):
    def test_sample_acf_and_trend(self):
        result = time_series_profile([1, 2, 3, 4, 5], 2)
        for actual, expected in zip(result["autocorrelation"], (.4, -.1)):
            self.assertAlmostEqual(actual, expected)
        self.assertAlmostEqual(result["linear_slope_per_period"], 1)
        with self.assertRaises(ValueError):
            time_series_profile([1] * 15)

    def test_ewma_does_not_see_current_return_in_score(self):
        result = ewma_volatility([0.1, 0.1, 0.2, 0.0], .5, 1, 2)
        self.assertAlmostEqual(result["annualized_next_period_volatility"], math.sqrt(.0125))
        self.assertAlmostEqual(result["holdout_variance_rmse"], math.sqrt((.03**2 + .025**2) / 2))

    def test_rolling_ar_on_deterministic_series_and_rank_fallback(self):
        data = [2 + 1.5 * i for i in range(100)]
        fit = walk_forward_ar(data, 1, 30, 20)
        self.assertLess(fit["ar_rmse"], 1e-10)
        self.assertAlmostEqual(fit["naive_rmse"], 1.5)
        self.assertEqual(walk_forward_ar([3] * 100, 2, 30, 20)["rank_deficient_naive_fallbacks"], 20)

    def test_simulated_processes_match_deterministic_and_stochastic_references(self):
        for process, target, kwargs in (
            ("gbm", 100*math.exp(.05), {"initial":100,"drift":.05}),
            ("brownian", 4, {"initial":3,"drift":1}),
            ("ornstein_uhlenbeck", 2 + 4*math.exp(-.5),
             {"initial":6,"mean_reversion":.5,"long_run_mean":2}),
        ):
            actual = simulate_process(process,horizon=1,volatility=0,steps=10,paths=128,**kwargs)
            self.assertAlmostEqual(actual["terminal_mean"],target)
        result = simulate_process("brownian", 3, 1, steps=10, paths=5000, seed=22, drift=.2, volatility=.4)
        self.assertLess(abs(result["terminal_mean"]-3.2),4*result["terminal_mean_monte_carlo_se"])
        self.assertEqual(result, simulate_process("brownian", 3, 1, steps=10, paths=5000,
                                                  seed=22, drift=.2, volatility=.4))

    def test_range_volatility_flat_close_reference(self):
        rows = [[100,110,90,100]]*5
        result = range_volatility(rows,1)
        self.assertAlmostEqual(result["parkinson_volatility"], math.log(110/90)/math.sqrt(4*math.log(2)))
        self.assertAlmostEqual(result["garman_klass_volatility"], math.log(110/90)/math.sqrt(2))
        self.assertAlmostEqual(result["rogers_satchell_volatility"],
                               math.sqrt(math.log(110/100)**2+math.log(90/100)**2))
        with self.assertRaises(ValueError):
            range_volatility([[101,100,90,99]]*2)

    def test_regime_labels_and_history_only(self):
        values = [0.0]*80 + [0.01]*20
        result = descriptive_regime(values)
        self.assertEqual(result["latest_trend"],"up")
        self.assertEqual(result["status"],"descriptive_history")
        self.assertEqual(sum(result["transition_counts"].values()),result["classified_windows"]-1)
