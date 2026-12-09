import json
from pathlib import Path
import unittest

from actions import quant_math, quant_models, quant_registry
from core import financial_policy
from core.action_loader import discover_actions
from core.quant_registry import coverage_summary, write_registries


class QuantIntegrationAndSecurityTests(unittest.TestCase):
    def test_action_discovery_and_dispatch(self):
        root = Path(__file__).resolve().parents[1]
        registry = discover_actions(root / "actions", logger=lambda _: None)
        for name in ("quant_math", "quant_models", "quant_registry"):
            self.assertTrue(registry.has(name), f"Missing action {name}")

        # quant_math via params_json
        res_math = json.loads(registry.run("quant_math", {
            "operation": "root_find",
            "params_json": json.dumps({"expression": "x^2 - 9", "method": "brent", "a": 0.0, "b": 5.0}),
        }))
        self.assertTrue(res_math["result"]["converged"])
        self.assertAlmostEqual(res_math["result"]["root"], 3.0, places=9)

        # quant_models barrier probability (Nifty target before stop-loss style query)
        res_model = json.loads(registry.run("quant_models", {
            "operation": "barrier_hitting_probability",
            "params_json": json.dumps({
                "spot": 24000.0, "target": 24500.0, "stop_loss": 23500.0,
                "drift": 0.08, "volatility": 0.16, "horizon": 0.05, "paths": 1000, "seed": 1,
            }),
        }))
        self.assertAlmostEqual(res_model["result"]["mc_probability_sum"], 1.0, places=9)

        # quant_models missing tick data returns DATA_REQUIRED
        res_hft = json.loads(registry.run("quant_models", {
            "operation": "microstructure_liquidity",
            "params_json": json.dumps({"metric": "roll_spread"}),
        }))
        self.assertEqual(res_hft["result"]["status"], "DATA_REQUIRED")

        # quant_registry coverage & formulas
        res_reg = json.loads(registry.run("quant_registry", {"action": "coverage"}))
        self.assertEqual(res_reg["total_domains"], 25)
        self.assertEqual(res_reg["by_status"].get("MISSING", 0), 0)

        res_fm = json.loads(registry.run("quant_registry", {"action": "search_formulas", "query": "heston svi brent"}))
        self.assertGreaterEqual(res_fm["count"], 1)

        # Dispatch newly wired Batch 1-4 operations via quant_math & quant_models
        res_milp = json.loads(registry.run("quant_math", {
            "operation": "solve_milp",
            "params_json": json.dumps({"c": [-3.0, -2.0], "a_ub": [[1.0, 1.0]], "b_ub": [4.5], "int_indices": [0, 1]}),
        }))
        self.assertEqual(res_milp["result"]["status"], "optimal")

        res_lob = json.loads(registry.run("quant_models", {
            "operation": "simulate_exchange_lob",
            "params_json": json.dumps({"orders": [{"order_type": "limit", "side": "buy", "price": 100.0, "qty": 2.0, "order_id": "b1"}]}),
        }))
        self.assertEqual(res_lob["result"]["status"], "simulation_only")

        res_hw = json.loads(registry.run("quant_models", {
            "operation": "hull_white_bond_option",
            "params_json": json.dumps({
                "kappa": 0.1, "sigma": 0.015,
                "maturities": [0.5, 1.0, 2.0, 5.0], "zero_rates": [0.04, 0.042, 0.045, 0.05],
                "option_expiry": 1.0, "bond_maturity": 5.0, "strike": 0.8, "kind": "call",
            }),
        }))
        self.assertGreater(res_hw["result"]["price"], 0.0)

        res_brk = json.loads(registry.run("quant_models", {
            "operation": "breakout_reversal_probabilities",
            "params_json": json.dumps({"prices": [100.0] * 10, "resistance": 105.0}),
        }))
        self.assertEqual(res_brk["result"]["status"], "PROBABILITY_UNAVAILABLE")

    def test_strict_financial_security_preserved(self):
        for tool_name in ("quant_math", "quant_models", "quant_registry"):
            self.assertIn(tool_name, financial_policy._READ_TOOLS)
            self.assertIsNone(financial_policy.denial(tool_name, {"operation": "overview"}, source="Calculate option Greeks"))

        # Broker execution & automation pathways remain denied
        self.assertIsNotNone(financial_policy.denial("browser_control", {"url": "https://kite.zerodha.com/orders"}))
        self.assertIsNotNone(financial_policy.denial("computer_control", {"action": "click"}, source="place a live order on Nifty"))

    def test_persisted_registries_up_to_date(self):
        counts = write_registries()
        self.assertGreaterEqual(counts["capabilities"], 48)
        self.assertGreaterEqual(counts["formulas"], 26)
        self.assertEqual(coverage_summary()["total_domains"], 25)
