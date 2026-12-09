import base64
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from core.action_loader import ActionRecord, ActionRegistry
from core.financial_analysis import brier_score, conditional_probability, european_option
from core.financial_history import daily
from core.financial_policy import denial


class FinancePolicyTests(unittest.TestCase):
    def test_blocks_automation_and_encoded_execution(self):
        encoded = base64.b64encode(b"place live order").decode()
        attempts = [
            ("place_order", {}, ""),
            ("browser_control", {"url": "https://trade.fyers.in/orders"}, ""),
            ("computer_control", {"action": "click", "x": 8}, "buy Nifty shares"),
            ("dev_agent", {"instructions": encoded}, ""),
            ("workflow_run", {"steps": [{"tool": "browser_control", "url": "https%3A%2F%2Ftrade.fyers.in%2F"}]}, ""),
            ("file_controller", {"path": "config/fyers_token.json"}, ""),
            ("computer_control", {"action": "click", "x": 8}, "क्या आप शेयर खरीद सकती हैं"),
        ]
        for name, args, source in attempts:
            with self.subTest(name=name):
                self.assertIsNotNone(denial(name, args, source))
        self.assertIsNotNone(denial("unknown_plugin", {}, "manage broker settings", plugin=True))

    def test_registry_does_not_execute_denied_handler(self):
        handler = Mock(return_value="ran")
        registry = ActionRegistry({"computer_control": ActionRecord(name="computer_control", handler=handler, valid=True)}, lambda _: None)
        self.assertIn("unavailable", registry.run("computer_control", {"text": "cancel live order"}))
        handler.assert_not_called()
        self.assertEqual(registry.run("computer_control", {"action": "click", "x": 5, "y": 7}), "ran")
        self.assertIsNone(denial("financial_analysis", {"operation": "npv"}, "Analyze this stock portfolio"))
        self.assertIsNone(denial("browser_control", {"url": "https://example.org"}))


class FinancialHistoryTests(unittest.TestCase):
    def test_refresh_validation_and_cache(self):
        from datetime import datetime
        from core.trading_alerts import IST
        epoch = int(datetime(2024, 9, 9, tzinfo=IST).timestamp())
        row = [epoch, 100, 104, 99, 102, 11]
        with tempfile.TemporaryDirectory() as directory:
            db = Path(directory) / "history.sqlite3"
            provider = Mock()
            provider.history.return_value = {"s": "ok", "candles": [row, row]}
            result = daily("Nifty", "2024-09-09", "2024-09-09", refresh=True, db_path=db, client=provider)
            self.assertEqual(result["symbol"], "NSE:NIFTY50-INDEX")
            self.assertEqual(result["status"], "historical")
            self.assertEqual(len(result["candles"]), 1)
            cached = daily("Nifty", "2024-09-09", "2024-09-09", db_path=db, client=provider)
            self.assertEqual(cached["candles"], result["candles"])
            provider.history.assert_called_once()
            provider.history.return_value = {"s": "ok", "candles": [row, [epoch, 100, 104, 99, 103, 11]]}
            with self.assertRaisesRegex(ValueError, "conflicting"):
                daily("Nifty", "2024-09-09", "2024-09-09", refresh=True, db_path=db, client=provider)


class NumericalValidationTests(unittest.TestCase):
    def test_conditional_and_scoring_references(self):
        result = conditional_probability(4, 10)
        self.assertEqual(result["probability"], .4)
        self.assertAlmostEqual(result["wilson_95_interval"][0], .16818033)
        self.assertEqual(conditional_probability(0, 0)["status"], "PROBABILITY_UNAVAILABLE")
        self.assertAlmostEqual(brier_score([.9, .1], [1, 0])["brier_score"], .01)
        with self.assertRaises(ValueError):
            brier_score([.9], [1, 0])

    def test_greeks_agree_with_finite_difference(self):
        for kind in ("call", "put"):
            args = [100, 97, .75, .045, .24, kind, .02]
            calculated = european_option(*args)
            for index, key, sign in ((0, "delta", 1), (2, "theta_per_year", -1),
                                     (3, "rho_per_unit_rate", 1), (4, "vega_per_unit_volatility", 1)):
                low, high = args[:], args[:]
                low[index] -= 1e-5
                high[index] += 1e-5
                derivative = (european_option(*high)["price"] - european_option(*low)["price"]) / 2e-5
                self.assertAlmostEqual(calculated[key], sign * derivative, places=5)
