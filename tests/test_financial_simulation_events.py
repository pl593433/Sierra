import json
import unittest

from actions.financial_simulation import run
from core.financial_simulation import rebalance_with_actions


START = 1_700_000_000
DAY = 86400


def stamp(bar):
    return START + DAY * bar


def portfolio(prices, volumes=None):
    if volumes is None:
        volumes = [1_000] * len(prices)
    return [{"symbol": "EXAMPLE", "bars": [[stamp(i), p, p, p, p, v]
                                          for i, (p, v) in enumerate(zip(prices, volumes))]}]


def corporate_event(step, **fields):
    return dict(symbol="EXAMPLE", ex_bar_timestamp=stamp(step), ex_open_at=stamp(step) - 3600,
                known_at=stamp(step) - 5000, source="synthetic event announcement", **fields)


class SimulationEventTests(unittest.TestCase):
    def test_split_rescales_pending_quantity_and_open_volume(self):
        args = dict(operation="rebalance_with_actions", assets=portfolio([100, 50, 50], [20, 20, 20]),
                    targets=[{"timestamp": stamp(0), "weights": [1]}], price_basis="unadjusted",
                    corporate_actions=[corporate_event(1, split_ratio=2)], initial_cash=1000,
                    max_participation=.25)
        result = json.loads(run(args))["result"]
        self.assertEqual(result["recent_simulated_fills"][0]["units"], 10)
        self.assertEqual(result["final_units"]["EXAMPLE"], 10)
        self.assertEqual(result["final_cash"], 500)
        self.assertEqual(result["final_net_asset_value"], 1000)

    def test_cash_receivable_in_nav_but_unavailable_before_payout_close(self):
        result = rebalance_with_actions(portfolio([100, 100, 49, 49, 49]),
            [{"timestamp": stamp(i), "weights": [1]} for i in (0, 1, 2, 3)],
            [corporate_event(2, split_ratio=2, cash_per_post_split_share=1, payout_bar_timestamp=stamp(3))],
            "unadjusted", initial_cash=1000, max_participation=1)
        self.assertEqual(result["recent_close_nav"][2]["cash"], 0)
        self.assertAlmostEqual(result["recent_close_nav"][2]["net_asset_value"], 1000)
        self.assertEqual(result["recent_close_nav"][3]["cash"], 20)
        self.assertEqual(result["total_dividend_cash_paid"], 20)
        self.assertAlmostEqual(result["equal_weight_hold_before_costs_return"], 0)
        self.assertEqual(result["recent_simulated_fills"][-1]["execution_bar_timestamp"], stamp(4))
        self.assertAlmostEqual(result["final_net_asset_value"], 1000)

    def test_known_at_check_and_unpaid_dividends(self):
        assets = portfolio([100, 100, 99])
        target = [{"timestamp": stamp(0), "weights": [1]}]
        event = corporate_event(2, cash_per_post_split_share=1, payout_bar_timestamp=stamp(4))
        result = rebalance_with_actions(assets, target, [event], "unadjusted", initial_cash=1000)
        self.assertEqual(result["final_dividends_receivable"], 10)
        self.assertEqual(result["total_dividend_cash_paid"], 0)
        self.assertAlmostEqual(result["final_net_asset_value"], 1000)
        event["known_at"] = stamp(2)
        with self.assertRaisesRegex(ValueError, "known by"):
            rebalance_with_actions(assets, target, [event], "unadjusted")
