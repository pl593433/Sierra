import json
import math
import unittest

from actions.financial_simulation import run
from core.financial_simulation import rebalance_backtest, strategy_backtest

_START = 1_700_000_000
_INTERVAL = 86400


def asset(symbol, opening, closes=None, volumes=None):
    closes = opening if closes is None else closes
    volumes = [10000] * len(opening) if volumes is None else volumes
    return {"symbol": symbol, "bars": [
        [_START + i * _INTERVAL, op, max(op, cl), min(op, cl), cl, vol]
        for i, (op, cl, vol) in enumerate(zip(opening, closes, volumes))
    ]}


def target(step, weights):
    return {"timestamp": _START + step * _INTERVAL, "weights": weights}


class EventPortfolioTests(unittest.TestCase):
    def test_first_target_prices_at_close_and_executes_next_open(self):
        result = rebalance_backtest([asset("AAA", [100, 200, 210], [100, 210, 220])],
                                    [target(0, [.5])], initial_cash=1000)
        fill, = result["recent_simulated_fills"]
        self.assertEqual(fill["execution_bar_timestamp"], _START + _INTERVAL)
        self.assertAlmostEqual(fill["units"], 5.0)
        self.assertAlmostEqual(fill["price"], 200)
        self.assertEqual(result["recent_close_nav"][0]["net_asset_value"], 1000)
        self.assertAlmostEqual(result["final_net_asset_value"], 1100)
        self.assertAlmostEqual(result["equal_weight_hold_before_costs_return"], .1)
        self.assertFalse(result["pending_allocation_at_end"])

    def test_prior_bar_volume_and_causal_prefix(self):
        volumes = [10, 0, 1000, 1000]
        args = ([target(0, [1])],)
        first = rebalance_backtest([asset("AAA", [100, 100, 100, 100], volumes=volumes)], *args,
                                   initial_cash=1000, max_participation=.2, order_lifetime=3)
        second = rebalance_backtest([asset("AAA", [100, 100, 50, 300], volumes=[10, 1, 9999, 0])], *args,
                                    initial_cash=1000, max_participation=.2, order_lifetime=3)
        self.assertEqual(first["recent_simulated_fills"][0], second["recent_simulated_fills"][0])
        self.assertEqual(first["recent_simulated_fills"][0]["units"], 2)
        self.assertEqual(first["recent_simulated_fills"][1]["execution_bar_timestamp"], _START + 3 * _INTERVAL)
        self.assertEqual(first["recent_simulated_fills"][1]["units"], 8)
        self.assertEqual(first["attempts_with_unfilled_qty"], 2)

    def test_previous_allocation_superseded_and_new_one_expires(self):
        result = rebalance_backtest([asset("A", [10, 10, 10, 10], volumes=[4, 0, 0, 4])],
                                    [target(0, [1]), target(1, [0])], initial_cash=100,
                                    max_participation=.5, order_lifetime=2)
        self.assertEqual(result["superseded_allocations"], 1)
        self.assertEqual(result["expired_allocations"], 1)
        self.assertEqual(result["final_units"], {"A": 2})
        self.assertEqual(result["final_cash"], 80)

    def test_pro_rata_buys_use_cash_after_costs(self):
        result = rebalance_backtest([asset("A", [10, 12]), asset("B", [20, 24])],
                                    [target(0, [.5, .5])], initial_cash=100,
                                    commission_bps=100, slippage_bps=100)
        fills = result["recent_simulated_fills"]
        self.assertEqual([fill["side"] for fill in fills], ["buy", "buy"])
        self.assertAlmostEqual(fills[0]["units"], fills[1]["units"] * 2)
        expected_qty_a = 50 / (12 * 1.01 * 1.01)
        self.assertAlmostEqual(result["final_units"]["A"], expected_qty_a)
        self.assertAlmostEqual(result["final_cash"], 0)
        self.assertGreater(result["commission_paid"], 0)
        self.assertGreater(result["slippage_and_impact_cost"], 0)
        self.assertAlmostEqual(result["final_net_asset_value"],
                               result["final_cash"] + 12 * expected_qty_a + 24 * expected_qty_a / 2)

    def test_sells_fund_buys_and_impact_is_on_prior_units(self):
        result = rebalance_backtest([asset("A", [10, 10, 10], volumes=[100,100,0]),
                                     asset("B", [10, 10, 10], volumes=[100,100,0])],
                                    [target(0, [1, 0]), target(1, [0, 1])], initial_cash=100,
                                    max_participation=1, impact_bps=100)
        initial, sale, purchase = result["recent_simulated_fills"]
        self.assertEqual((sale["symbol"], sale["side"], purchase["symbol"], purchase["side"]),
                         ("A", "sell", "B", "buy"))
        self.assertAlmostEqual(initial["price"], 10 * (1 + .01 * math.sqrt(initial["units"] / 100)))
        self.assertAlmostEqual(sale["units"], initial["units"])
        self.assertEqual(result["final_units"]["A"], 0)
        self.assertLess(result["final_net_asset_value"], 100)

    def test_momentum_uses_only_trailing_closes(self):
        rising = asset("A", [10, 11, 12, 1, 2])
        falling = asset("B", [10, 9, 8, 100, 110])
        result = strategy_backtest([rising, falling], "cross_sectional_momentum", lookback=2,
                                   rebalance_every=99, initial_cash=120)
        fill, = result["recent_simulated_fills"]
        self.assertEqual(fill["symbol"], "A")
        self.assertEqual(fill["decision_timestamp"], _START + 2 * _INTERVAL)
        self.assertEqual(fill["price"], 1)

    def test_inverse_volatility_leaves_flat_assets_unallocated(self):
        result = strategy_backtest([asset("A", [10,10,10,10]), asset("B", [10,11,9,10])],
                                   "inverse_volatility", lookback=2, initial_cash=90)
        self.assertEqual(result["final_units"]["A"], 0)
        self.assertGreater(result["final_units"]["B"], 0)

    def test_alignment_invalid_values_and_last_bar_decisions_fail(self):
        a = asset("A", [10, 11])
        b = asset("B", [10, 11])
        b["bars"][1][0] += 1
        with self.assertRaisesRegex(ValueError, "identical ordered timestamps"):
            rebalance_backtest([a, b], [target(0, [.5, .5])])
        for decision in (target(1, [1]), target(0, [-1]), target(0, [True])):
            with self.assertRaises(ValueError):
                rebalance_backtest([a], [decision])
        with self.assertRaises(ValueError):
            rebalance_backtest([a], [target(0, [1])], commission_bps=10000)

    def test_action_limits_parameters_and_returns_strict_json(self):
        a = asset("A", [10, 11, 12])
        self.assertIn("Unsupported operation", run({"operation": "place_order"}))
        self.assertIn("Unexpected inputs", run({"operation":"rebalance", "broker_token":"dummy"}))
        result = json.loads(run({"operation":"rebalance", "assets":[a], "targets":[target(0,[1])]}))
        self.assertEqual(result["result"]["status"], "historical_simulation")
