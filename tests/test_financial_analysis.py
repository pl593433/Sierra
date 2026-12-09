import json
from pathlib import Path
import unittest
from unittest.mock import patch

from actions.financial_analysis import run
from core import financial_analysis as finance
from core.trading_alerts import AlertUnavailable, FyersMarketData


class FinancialAnalysisTests(unittest.TestCase):
    def test_reference_calculations(self):
        self.assertAlmostEqual(finance.present_value([-100, 110], 0.1), 0)
        self.assertAlmostEqual(finance.beta_update(7, 3)["posterior_mean"], 8 / 12)
        call = finance.european_option(100, 100, 1, 0.05, 0.2)
        put = finance.european_option(100, 100, 1, 0.05, 0.2, "put")
        self.assertAlmostEqual(call["price"], 10.45058357, places=7)
        self.assertAlmostEqual(put["price"], 5.57352602, places=7)
        self.assertAlmostEqual(call["delta"] - put["delta"], 1.0)

    def test_risk_and_invalid_inputs(self):
        result = finance.risk_summary([-0.1, -0.1] + [0.0] * 18)
        self.assertAlmostEqual(result["historical_var_loss"], 0.1)
        self.assertAlmostEqual(result["historical_expected_shortfall_loss"], 0.1)
        self.assertAlmostEqual(result["positive_max_drawdown"], 0.19)
        for invalid in (True, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                finance.present_value([invalid], 0.05)
        with self.assertRaises(ValueError):
            finance.risk_summary([0, 0.05])

    def test_simulated_return_uses_next_close_and_cost(self):
        result = finance.moving_average_backtest([100, 120, 160, 176], 1, 2, 100)
        self.assertAlmostEqual(result["strategy_return"], (1 - .01) * (176 / 160) - 1)
        self.assertEqual(result["status"], "simulation")
        self.assertEqual(result["position_changes"], 1)

    def test_financial_boundaries(self):
        self.assertIn("Unsupported", run({"operation": "place_order"}))
        self.assertIn("Unexpected", run({"operation": "npv", "cash_flows": [5], "rate": 0, "token": "private"}))
        with patch("core.trading_alerts.requests.get") as fetch:
            client = FyersMarketData(session=("app", "fixture"))
            for endpoint in ("orders", "../orders", "quotes?order=buy", "positions"):
                with self.assertRaises(AlertUnavailable):
                    client._get(endpoint, {})
            fetch.assert_not_called()
            fetch.return_value.is_redirect = False
            fetch.return_value.json.return_value = {"s": "ok"}
            self.assertEqual(client.quotes({"symbols": "NSE:NIFTY50-INDEX"}), {"s": "ok"})
            self.assertFalse(fetch.call_args.kwargs["allow_redirects"])
            fetch.return_value.is_redirect = True
            with self.assertRaises(AlertUnavailable):
                client.quotes({"symbols": "NSE:NIFTY50-INDEX"})

    def test_requirements_cover_all_domains(self):
        path = Path(__file__).resolve().parents[1] / "config" / "financial_requirements.json"
        rows = json.loads(path.read_text())
        self.assertEqual({row["domain_id"] for row in rows}, set(range(1, 56)))
        self.assertEqual(len({row["requirement_id"] for row in rows}), len(rows))
