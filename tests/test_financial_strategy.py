"""Numerical fixtures, causal invariants and read-only dispatch checks."""
import json
from math import prod
import unittest

from actions.financial_strategy import run
from core import financial_strategy as engine


def bars(closes):
    return [[1700000000 + i * 3600, close, close + 1, close - 1, close, 10 + i]
            for i, close in enumerate(closes)]


class TechnicalProfileTests(unittest.TestCase):
    def test_indicator_numeric_references(self):
        result = engine.technical_profile(bars([10, 11, 12, 13, 14, 15]), 3)["observations"][0]
        self.assertEqual(result["sma"], 14)
        self.assertAlmostEqual(result["ema"], 14)
        self.assertEqual(result["rsi_wilder"], 100)
        self.assertEqual(result["atr_wilder"], 2)
        self.assertEqual(result["adx_wilder"], 100)
        self.assertEqual(result["donchian_high"], 16)
        self.assertEqual(result["donchian_low"], 12)
        self.assertEqual(result["stochastic_percent_k"], 75)
        self.assertAlmostEqual(result["bollinger_upper"], 14 + 2 * (2 / 3)**0.5)
        self.assertEqual(result["keltner_upper"], 18)
        self.assertEqual(result["obv"], 11 + 12 + 13 + 14 + 15)
        self.assertEqual(result["money_flow_index"], 100)
        self.assertAlmostEqual(result["rolling_vwap_proxy"], (13 * 13 + 14 * 14 + 15 * 15) / 42)
        self.assertAlmostEqual(result["anchored_vwap_proxy"], sum(a * a for a in range(10, 16)) / sum(range(10, 16)))
        self.assertAlmostEqual(result["relative_volume"], 15 / 13)
        self.assertAlmostEqual(result["opening_gap_return"], 15 / 14 - 1)
        self.assertEqual(result["previous_bar_pivot"], 14)
        self.assertEqual(result["previous_bar_pivot_r1"], 15)
        self.assertEqual(result["previous_bar_pivot_s1"], 13)
        self.assertAlmostEqual(result["amihud_illiquidity_proxy"],
                               sum((close / (close - 1) - 1) / close**2 for close in (13, 14, 15)) / 3)

    def test_macd_warmup_and_steady_slope(self):
        rises = bars(list(range(10, 55)))
        all_rows = engine.technical_profile(rises, recent=45, features=["macd_12_26", "macd_signal_9"])["observations"]
        self.assertIsNone(all_rows[24]["macd_12_26"])
        self.assertAlmostEqual(all_rows[25]["macd_12_26"], 7)
        self.assertIsNone(all_rows[32]["macd_signal_9"])
        self.assertAlmostEqual(all_rows[33]["macd_signal_9"], 7)

    def test_zero_volume_and_pattern_selection(self):
        data = [[10, 10, 14, 8, 11, 0], [20, 11, 13, 9, 12, 0]]
        row = engine.technical_profile(data, 2)["observations"][0]
        self.assertIsNone(row["anchored_vwap_proxy"])
        self.assertIsNone(row["money_flow_index"])
        self.assertEqual(row["price_pattern"], "inside_bar")
        self.assertEqual(row["body"], 1)
        self.assertEqual(row["upper_wick"], 1)
        self.assertEqual(row["lower_wick"], 2)

    def test_sequence_and_data_validation(self):
        data = bars([10, 11, 12])
        for invalid in ([*data, data[-1]], data[::-1], [*data[:-1], [3, 1, 2, 0, 2, 1]]):
            with self.assertRaises(ValueError):
                engine.technical_profile(invalid)
        with self.assertRaises(ValueError):
            engine.technical_profile(data, features=["buy_now"])


class SimulationTests(unittest.TestCase):
    def test_all_strategies_have_next_close_entry(self):
        prices = [10, 11, 12, 30, 33, 36]
        for name in ("moving_average", "momentum", "breakout"):
            with self.subTest(strategy=name):
                result = engine.backtest(prices, name, lookback=2, fast=1, cost_bps=10, slippage_bps=20)
                start = result["first_fill_index"]
                self.assertAlmostEqual(result["return"], prices[-1] / prices[start] * (1 - .003)**2 - 1)
                self.assertEqual(result["position_changes"], 2)
                self.assertEqual(result["final_position"], 0)
        mean_reversion = engine.backtest([4, 5, 3, 5, 6, 6], "zscore_reversion", lookback=3, threshold=1)
        self.assertGreater(mean_reversion["return"], 0)

    def test_walk_forward_separates_selection_and_test(self):
        prices = [20 + i / 2 + (i % 7) for i in range(70)]
        args = ("momentum", [2, 3, 4], 10, 5)
        result = engine.walk_forward(prices, *args)
        changed = prices[:]
        first_test_start = result["folds"][0]["test_close_indices"][0]
        changed[first_test_start:] = [value * 1.5 for value in changed[first_test_start:]]
        rerun = engine.walk_forward(changed, *args)
        self.assertEqual(result["folds"][0]["training_candidates"], rerun["folds"][0]["training_candidates"])
        self.assertEqual(result["folds"][0]["selected_lookback"], rerun["folds"][0]["selected_lookback"])
        self.assertAlmostEqual(result["aggregate_test_return"],
                               prod(1 + row["out_of_sample"]["return"] for row in result["folds"]) - 1)
        for left, right in zip(result["folds"], result["folds"][1:]):
            self.assertEqual(left["test_close_indices"][1], right["test_close_indices"][0])
        for fold in result["folds"]:
            self.assertEqual(fold["training_close_indices"][1] + 1, fold["test_close_indices"][0])
        expanding = engine.walk_forward(prices, *args, expanding=True)
        self.assertEqual(expanding["folds"][0]["training_close_indices"][0],
                         expanding["folds"][-1]["training_close_indices"][0])

    def test_invalid_windows_and_costs(self):
        with self.assertRaises(ValueError):
            engine.backtest([10, 12, 13, 14], "momentum", lookback=3)
        with self.assertRaises(ValueError):
            engine.backtest([10, 12, 13, 14], "momentum", lookback=2, cost_bps=-1)
        with self.assertRaises(ValueError):
            engine.walk_forward([10] * 10, "momentum", [2, 2], 4, 2)


class ResearchToolTests(unittest.TestCase):
    def test_quote_microprice_and_spread(self):
        row = engine.quote_metrics(99, 101, 30, 10)
        self.assertEqual(row["midpoint"], 100)
        self.assertEqual(row["relative_spread_bps"], 200)
        self.assertEqual(row["top_level_size_imbalance"], 0.5)
        self.assertEqual(row["size_weighted_microprice"], 100.5)
        with self.assertRaises(ValueError):
            engine.quote_metrics(101, 99, 30, 10)

    def test_factor_association_with_ties(self):
        row = engine.factor_association([5, 1, 3, 3], [.4, .1, .2, .2])
        self.assertAlmostEqual(row["spearman_rank_information_coefficient"], 1)
        self.assertEqual(row["factor_percentile_ranks_first_20"], [1, 0, .5, .5])
        self.assertIsNone(engine.factor_association([1, 1, 1], [1, 2, 3])["pearson_information_coefficient"])

    def test_dispatch_and_invalid_operations(self):
        data = [[float(cell) for cell in row] for row in bars([10, 11, 12])]
        reply = json.loads(run({"operation": "technical_profile", "bars": data,
                               "lookback": 2, "features": ["sma"]}))
        self.assertEqual(reply["result"]["observations"][0]["sma"], 11.5)
        self.assertIn("Unsupported", run({"operation": "place_order"}))
        self.assertIn("Unexpected", run({"operation": "quote_metrics", "token": "unused"}))
        self.assertIn("Missing", run({"operation": "walk_forward"}))
