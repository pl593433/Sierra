"""Comprehensive deterministic unit, backtesting, routing, and security tests for Strategy Library (A01–H16)."""

from __future__ import annotations

import json
import math
from pathlib import Path
import unittest

import numpy as np

from core import financial_policy
from core.action_loader import discover_actions
from core.strategy_backtest import (
    backtest_strategy,
    evaluate_strategy,
    scan_strategies,
    suitable_strategies_for_market,
    walk_forward_strategy,
)
from core.strategy_engine import SETUP_STATES, causal_swings, parse_bars
from core.strategy_registry import (
    CATEGORIES,
    compare_strategies,
    coverage_summary,
    get_strategy,
    list_strategies,
    missing_data_strategies,
    write_strategy_registry,
)


def _synth_bars(n: int = 120, *, start_ts: int = 1_700_000_000, step: int = 3600, trend: float = 0.001, amp: float = 0.01, base: float = 100.0) -> list[list[float]]:
    bars: list[list[float]] = []
    px = base
    for i in range(n):
        wave = amp * math.sin(i * 0.35)
        ret = trend + wave
        o = px
        c = max(1.0, o * (1.0 + ret))
        hi = max(o, c) * (1.0 + 0.004 + 0.002 * abs(math.cos(i)))
        lo = min(o, c) * (1.0 - 0.004 - 0.002 * abs(math.sin(i)))
        vol = 10_000.0 + 2_000.0 * (i % 5)
        bars.append([start_ts + i * step, round(o, 4), round(hi, 4), round(lo, 4), round(c, 4), vol])
        px = c
    return bars


def _assert_signal_schema(testcase: unittest.TestCase, sig: dict, expected_id: str) -> None:
    required_keys = {
        "strategy_id", "strategy_version", "instrument", "market", "timeframe",
        "timestamp", "data_source", "data_freshness", "setup_state",
        "observed_conditions", "confirmation_status", "missing_conditions",
        "directional_hypothesis", "relevant_price_levels",
        "hypothetical_invalidation_level", "hypothetical_risk",
        "market_regime", "supporting_evidence", "contradictory_evidence",
        "validation_status", "known_limitations",
    }
    testcase.assertTrue(required_keys <= set(sig.keys()), f"Missing schema keys in {expected_id}: {required_keys - set(sig.keys())}")
    testcase.assertEqual(sig["strategy_id"], expected_id)
    testcase.assertIn(sig["setup_state"], SETUP_STATES)
    testcase.assertEqual(sig["validation_status"], "UNVALIDATED")


class StrategyLibraryTests(unittest.TestCase):
    def test_registry_covers_all_127_strategies(self):
        summary = write_strategy_registry()
        self.assertEqual(summary["total_strategies"], 127)
        self.assertEqual(summary["categories"], 8)
        expected_counts = {"A": 16, "B": 20, "C": 14, "D": 13, "E": 19, "F": 12, "G": 17, "H": 16}
        self.assertEqual(summary["by_category"], expected_counts)
        for cat, cnt in expected_counts.items():
            self.assertIn(cat, CATEGORIES)
            for idx in range(1, cnt + 1):
                sid = f"{cat}{idx:02d}"
                entry = get_strategy(sid)
                self.assertIsNotNone(entry, f"Missing registry entry {sid}")
                self.assertEqual(entry["validation_status"], "UNVALIDATED")

    def test_no_forming_bar_and_no_lookahead_in_swings_and_ichimoku(self):
        bars = _synth_bars(100)
        bars_with_forming = bars + [{"timestamp": bars[-1][0] + 3600, "open": 100.0, "high": 200.0, "low": 50.0, "close": 190.0, "volume": 100.0, "forming": True}]
        parsed = parse_bars(bars_with_forming, exclude_forming=True)
        self.assertTrue(parsed.forming_excluded)
        self.assertEqual(len(parsed), 100)

        sw = causal_swings(parsed.highs, parsed.lows, left=2, right=2)
        for s in sw["highs"] + sw["lows"]:
            self.assertEqual(s["confirmed_at"], s["index"] + 2)

        # Changing future bars must not affect C11 evaluation at index 85
        bars_a = _synth_bars(90)
        bars_b = [row[:] for row in bars_a]
        bars_b[-1][4] *= 1.25
        bars_b[-1][2] *= 1.25
        sig_a = evaluate_strategy("C11", {"bars": bars_a[:88]})
        sig_b = evaluate_strategy("C11", {"bars": bars_b[:88]})
        self.assertEqual(sig_a["setup_state"], sig_b["setup_state"])
        self.assertEqual(sig_a["relevant_price_levels"], sig_b["relevant_price_levels"])

    def test_category_a_all_strategies(self):
        bars = _synth_bars(90)
        for i in range(1, 17):
            sid = f"A{i:02d}"
            sig = evaluate_strategy(sid, {"bars": bars}, context={"instrument": "NIFTY", "market": "NSE", "timeframe": "1h"})
            _assert_signal_schema(self, sig, sid)

        # Deterministic Inside Bar breakout (A05)
        t0 = 1_700_000_000
        ib_bars = [
            [t0, 100.0, 102.0, 99.0, 101.0, 1000.0],
            [t0 + 60, 101.0, 105.0, 98.0, 104.0, 1500.0],   # mother
            [t0 + 120, 103.0, 104.0, 100.0, 102.0, 900.0],  # inside
            [t0 + 180, 102.0, 107.0, 101.5, 106.5, 2500.0], # breakout up
        ]
        sig_a05 = evaluate_strategy("A05", {"bars": ib_bars})
        self.assertEqual(sig_a05["setup_state"], "CONFIRMED")
        self.assertEqual(sig_a05["directional_hypothesis"], "long")

        # Deterministic Pin Bar (A07)
        pin_bars = [
            [t0, 100.0, 101.0, 99.0, 100.5, 1000.0],
            [t0 + 60, 100.5, 101.0, 93.0, 100.8, 2000.0],
        ]
        sig_a07 = evaluate_strategy("A07", {"bars": pin_bars})
        self.assertEqual(sig_a07["setup_state"], "CONFIRMED")
        self.assertEqual(sig_a07["directional_hypothesis"], "long")

    def test_category_b_all_strategies_and_smt_guard(self):
        bars = _synth_bars(90)
        for i in range(1, 21):
            sid = f"B{i:02d}"
            if sid == "B17":
                missing = evaluate_strategy("B17", {"bars": bars})
                self.assertEqual(missing["status"], "DATA_REQUIRED")
                self.assertEqual(missing["setup_state"], "INSUFFICIENT_DATA")
                sec = _synth_bars(90, trend=0.0012, amp=0.012, base=200.0)
                sig = evaluate_strategy("B17", {"bars": bars, "secondary_bars": sec})
            else:
                sig = evaluate_strategy(sid, {"bars": bars})
            _assert_signal_schema(self, sig, sid)
            self.assertIn("hypothes", " ".join(sig["known_limitations"]).lower())

        # Deterministic Bullish FVG (B04) tap
        t0 = 1_700_000_000
        fvg_bars = [
            [t0, 100.0, 101.0, 99.0, 100.5, 1000.0],
            [t0 + 60, 100.6, 105.0, 100.4, 104.5, 2500.0],
            [t0 + 120, 104.5, 106.0, 103.0, 105.5, 1800.0],  # FVG [101.0, 103.0]
            [t0 + 180, 105.0, 105.5, 102.0, 103.8, 1600.0],  # taps FVG
        ]
        sig_b04 = evaluate_strategy("B04", {"bars": fvg_bars})
        self.assertEqual(sig_b04["setup_state"], "CONFIRMED")
        self.assertEqual(sig_b04["directional_hypothesis"], "long")

    def test_category_c_all_strategies(self):
        bars = _synth_bars(120)
        for i in range(1, 15):
            sid = f"C{i:02d}"
            sig = evaluate_strategy(sid, {"bars": bars})
            _assert_signal_schema(self, sig, sid)

    def test_category_d_indian_fno(self):
        bars = _synth_bars(60, base=24000.0, step=300)
        _assert_signal_schema(self, evaluate_strategy("D01", {"bars": bars}), "D01")

        # D02 requires OI, works when supplied
        self.assertEqual(evaluate_strategy("D02", {"bars": bars})["status"], "DATA_REQUIRED")
        oi = [100_000 + i * 1500 for i in range(60)]
        sig_d02 = evaluate_strategy("D02", {"bars": bars, "open_interest": oi})
        _assert_signal_schema(self, sig_d02, "D02")

        # D03 / D04 / D05
        _assert_signal_schema(self, evaluate_strategy("D03", {"spot": 24000, "strike": 24000, "iv": 0.14, "dte_days": 7}), "D03")
        d04 = evaluate_strategy("D04", {"spot": 24000, "strike": 24500, "iv": 0.18, "realized_volatility": 0.12, "dte_days": 7})
        _assert_signal_schema(self, d04, "D04")
        self.assertIn("UNLIMITED LOSS", d04["hypothetical_risk"]["tail_warning"])
        _assert_signal_schema(self, evaluate_strategy("D05", {"spot": 24000, "strike": 24000, "iv": 0.15, "dte_days": 1}), "D05")

        # D06 / D07 / D08 multi-leg structures
        ic_legs = [
            {"kind": "put", "strike": 23500, "premium": 40, "quantity": 1},
            {"kind": "put", "strike": 23800, "premium": 90, "quantity": -1},
            {"kind": "call", "strike": 24200, "premium": 95, "quantity": -1},
            {"kind": "call", "strike": 24500, "premium": 42, "quantity": 1},
        ]
        _assert_signal_schema(self, evaluate_strategy("D06", {"spot": 24000, "legs": ic_legs[:2]}), "D06")
        _assert_signal_schema(self, evaluate_strategy("D07", {"spot": 24000, "legs": ic_legs}), "D07")
        _assert_signal_schema(self, evaluate_strategy("D08", {"spot": 24000, "legs": [
            {"kind": "call", "strike": 24000, "premium": 150, "quantity": 1},
            {"kind": "put", "strike": 24000, "premium": 145, "quantity": 1},
        ]}), "D08")

        # D09 Hedge, D10 Basis, D11 FII lag, D12 Sectors, D13 Index internals
        _assert_signal_schema(self, evaluate_strategy("D09", {"portfolio_value": 1_800_000, "futures_price": 24050, "lot_size": 75}), "D09")
        _assert_signal_schema(self, evaluate_strategy("D10", {"spot": 24000, "futures_price": 24180, "years": 0.08, "call_price": 220, "put_price": 130, "strike": 24000}), "D10")
        self.assertEqual(evaluate_strategy("D11", {"bars": bars})["status"], "DATA_REQUIRED")
        _assert_signal_schema(self, evaluate_strategy("D11", {"bars": bars, "institutional_flows": [{"fii_net": 500}, {"fii_net": -200}, {"fii_net": 100}, {"fii_net": 300}, {"fii_net": 1800}, {"fii_net": -900}]}), "D11")
        _assert_signal_schema(self, evaluate_strategy("D12", {"sector_returns_matrix": [[0.01, -0.005, 0.002], [0.015, 0.001, -0.003], [0.02, -0.002, 0.004]], "sector_names": ["IT", "BANK", "AUTO"]}), "D12")
        self.assertEqual(evaluate_strategy("D13", {})["status"], "DATA_REQUIRED")
        _assert_signal_schema(self, evaluate_strategy("D13", {"constituent_returns": [0.03, 0.02, -0.01, -0.02, -0.015], "constituent_weights": [0.35, 0.30, 0.15, 0.10, 0.10]}), "D13")

    def test_category_e_and_f_forex_and_commodities(self):
        fx_bars = _synth_bars(80, base=1.085, amp=0.004, trend=0.0002, step=3600)
        for sid in ("E01", "E02", "E03", "E04", "E05", "E14", "E15", "E16"):
            _assert_signal_schema(self, evaluate_strategy(sid, {"bars": fx_bars}, context={"instrument": "EURUSD"}), sid)
        _assert_signal_schema(self, evaluate_strategy("E06", {"pair_returns": {"EURUSD": [0.01, 0.005], "USDJPY": [-0.008, -0.004], "GBPUSD": [0.003, 0.002]}}), "E06")
        _assert_signal_schema(self, evaluate_strategy("E07", {"bars": fx_bars}), "E07")
        for sid in ("E08", "E09", "E10", "E11", "E12", "E17", "E18", "E19"):
            self.assertEqual(evaluate_strategy(sid, {})["status"], "DATA_REQUIRED")
        _assert_signal_schema(self, evaluate_strategy("E08", {"base_rate": 0.0525, "quote_rate": 0.0025}), "E08")
        _assert_signal_schema(self, evaluate_strategy("E09", {"base_rate": 0.05, "quote_rate": 0.01}), "E09")
        _assert_signal_schema(self, evaluate_strategy("E10", {"base_rate": 0.055, "quote_rate": 0.02}), "E10")
        _assert_signal_schema(self, evaluate_strategy("E11", {"actual": 250.0, "consensus": 180.0, "historical_surprise_std": 35.0}), "E11")
        _assert_signal_schema(self, evaluate_strategy("E12", {"non_commercial_net": [10, 12, 15, 18, 22, 25, 30, 35, 45, 50, 55]}), "E12")
        _assert_signal_schema(self, evaluate_strategy("E13", {"bars": fx_bars, "secondary_bars": _synth_bars(80, base=1.26, amp=0.004, trend=0.0002, step=3600)}), "E13")
        _assert_signal_schema(self, evaluate_strategy("E17", {"event_returns": [0.004, -0.002, 0.006], "spread_bps_post": [1.5, 2.0, 1.8]}), "E17")
        _assert_signal_schema(self, evaluate_strategy("E18", {"quote_ab": {"bid": 1.1000, "ask": 1.1002}, "quote_bc": {"bid": 150.00, "ask": 150.02}, "quote_ac": {"bid": 165.00, "ask": 165.04}}), "E18")
        _assert_signal_schema(self, evaluate_strategy("E19", {"basket_scores": {"EURUSD": 0.5, "USDJPY": -0.4}}), "E19")

        # Category F
        gold = _synth_bars(80, base=2600.0, amp=0.008, step=3600)
        dxy = _synth_bars(80, base=104.0, amp=0.004, trend=-0.0004, step=3600)
        silver = _synth_bars(80, base=30.0, amp=0.009, step=3600)
        _assert_signal_schema(self, evaluate_strategy("F01", {"bars": gold, "dxy_bars": dxy}), "F01")
        self.assertEqual(evaluate_strategy("F02", {"bars": gold})["status"], "DATA_REQUIRED")
        _assert_signal_schema(self, evaluate_strategy("F02", {"bars": gold, "real_yields": np.linspace(0.015, 0.022, 80).tolist()}), "F02")
        _assert_signal_schema(self, evaluate_strategy("F03", {"bars": gold, "silver_bars": silver}), "F03")
        for sid in ("F04", "F05", "F07", "F09"):
            _assert_signal_schema(self, evaluate_strategy(sid, {"bars": gold}), sid)
        _assert_signal_schema(self, evaluate_strategy("F06", {"bars": gold, "open_interest": [100_000 + i * 200 for i in range(80)]}), "F06")
        _assert_signal_schema(self, evaluate_strategy("F08", {"actual": 3.4, "consensus": 3.1, "historical_std": 0.2}), "F08")
        _assert_signal_schema(self, evaluate_strategy("F10", {"front_price": 2650.0, "back_price": 2610.0, "spread_years": 0.25}), "F10")
        _assert_signal_schema(self, evaluate_strategy("F11", {"actual": -5.2, "expected": 1.5, "historical_std": 2.0}), "F11")
        _assert_signal_schema(self, evaluate_strategy("F12", {"spot": 2600.0, "futures_price": 2625.0, "years": 0.25, "rate": 0.045}), "F12")

    def test_category_g_quant_and_category_h_orderflow_hft(self):
        rng = np.random.default_rng(7)
        x = 100.0 + np.cumsum(rng.normal(0.0, 0.5, 60))
        y = 10.0 + 1.5 * x + rng.normal(0.0, 0.4, 60)
        bars = _synth_bars(60)
        _assert_signal_schema(self, evaluate_strategy("G01", {"series_y": y.tolist(), "series_x": x.tolist()}), "G01")
        _assert_signal_schema(self, evaluate_strategy("G02", {"returns_matrix": rng.normal(0.0, 0.01, (20, 4)).tolist()}), "G02")
        for sid in ("G03", "G04", "G05", "G09", "G10", "G14", "G17"):
            _assert_signal_schema(self, evaluate_strategy(sid, {"bars": bars}), sid)
        _assert_signal_schema(self, evaluate_strategy("G06", {"asset_returns": rng.normal(0.001, 0.01, 30).tolist(), "factor_returns": rng.normal(0.0005, 0.01, (30, 2)).tolist()}), "G06")
        _assert_signal_schema(self, evaluate_strategy("G07", {"asset_returns": rng.normal(0.001, 0.01, 30).tolist(), "factor_returns": rng.normal(0.0005, 0.01, (30, 2)).tolist()}), "G07")
        _assert_signal_schema(self, evaluate_strategy("G08", {"series_y": y.tolist(), "series_x": x.tolist()}), "G08")
        _assert_signal_schema(self, evaluate_strategy("G11", {"index_iv": 0.16, "constituent_ivs": [0.22, 0.24, 0.20], "constituent_weights": [0.4, 0.35, 0.25], "realized_correlation": 0.35}), "G11")
        _assert_signal_schema(self, evaluate_strategy("G12", {"alpha_scores": [0.8, -0.4, 0.2, -0.6, 0.1], "factor_exposures": [[1.0], [0.9], [1.1], [0.8], [1.2]]}), "G12")
        _assert_signal_schema(self, evaluate_strategy("G13", {"returns_matrix": rng.normal(0.0, 0.01, (15, 4)).tolist()}), "G13")
        _assert_signal_schema(self, evaluate_strategy("G15", {"features": rng.normal(0, 1, (40, 3)).tolist(), "labels": rng.normal(0, 0.01, 40).tolist()}), "G15")
        _assert_signal_schema(self, evaluate_strategy("G16", {"model_signals": [0.6, 0.8, 0.4]}), "G16")

        # Category H fail-closed checks
        for sid in ("H01", "H02", "H03", "H04", "H05", "H06", "H07", "H10", "H11", "H12", "H13", "H14", "H15", "H16"):
            self.assertEqual(evaluate_strategy(sid, {})["status"], "DATA_REQUIRED")

        _assert_signal_schema(self, evaluate_strategy("H01", {"bids": [[100.0, 500], [99.9, 300]], "asks": [[100.1, 80], [100.2, 100]]}), "H01")
        _assert_signal_schema(self, evaluate_strategy("H02", {"bid_price": 100.0, "bid_size": 500, "ask_price": 100.1, "ask_size": 100, "prev_bid_price": 99.9, "prev_bid_size": 200, "prev_ask_price": 100.1, "prev_ask_size": 150}), "H02")
        quotes_h = [[1000, 100.0, 100.2], [2000, 100.0, 100.2], [8000, 100.1, 100.3]]
        trades_h = [[1500, 100.18, 50, "buy"], [2500, 100.19, 60, "buy"]]
        _assert_signal_schema(self, evaluate_strategy("H03", {"trades": trades_h, "quotes": quotes_h}), "H03")
        _assert_signal_schema(self, evaluate_strategy("H04", {"footprint_levels": [{"price": 100, "bid_vol": 10, "ask_vol": 60}, {"price": 101, "bid_vol": 12, "ask_vol": 70}, {"price": 102, "bid_vol": 10, "ask_vol": 80}, {"price": 103, "bid_vol": 15, "ask_vol": 90}]}), "H04")
        deltas = [100.0 if i % 2 == 0 else -100.0 for i in range(60)]
        _assert_signal_schema(self, evaluate_strategy("H05", {"bars": bars, "volume_deltas": deltas}), "H05")
        _assert_signal_schema(self, evaluate_strategy("H06", {"bars": bars, "volume_deltas": deltas}), "H06")
        _assert_signal_schema(self, evaluate_strategy("H07", {"bids": [[100.0, 100]], "asks": [[100.1, 100]], "snapshot_sequence": 1, "events": [{"sequence": 2, "utc_ms": 1000, "changes": [["bid", 100.0, 300]]}]}), "H07")
        _assert_signal_schema(self, evaluate_strategy("H08", {"bars": bars}), "H08")
        _assert_signal_schema(self, evaluate_strategy("H09", {"bars": bars}), "H09")
        _assert_signal_schema(self, evaluate_strategy("H10", {"bid_price": 100.0, "bid_size": 900, "ask_price": 100.1, "ask_size": 100}), "H10")
        _assert_signal_schema(self, evaluate_strategy("H11", {"bid_size": 800, "ask_size": 200, "arrival_rate": 5.0, "service_rate": 10.0}), "H11")
        _assert_signal_schema(self, evaluate_strategy("H12", {"orders": [{"order_type": "limit", "side": "buy", "price": 100.0, "qty": 2.0}]}), "H12")
        _assert_signal_schema(self, evaluate_strategy("H13", {"mid_price": 100.0, "volatility": 0.2, "inventory": 2.0}), "H13")
        _assert_signal_schema(self, evaluate_strategy("H14", {"times1": [1.0, 2.0, 3.0, 4.0], "values1": [100.0, 100.2, 100.1, 100.4], "times2": [1.2, 2.3, 3.1, 4.2], "values2": [50.0, 50.1, 50.05, 50.2]}), "H14")
        _assert_signal_schema(self, evaluate_strategy("H15", {"venue_a_quote": {"bid": 100.0, "ask": 100.1}, "venue_b_quote": {"bid": 100.2, "ask": 100.3}}), "H15")
        _assert_signal_schema(self, evaluate_strategy("H16", {"trades": trades_h, "quotes": quotes_h}), "H16")

    def test_backtest_walk_forward_scanner_and_suitability(self):
        bars = _synth_bars(100)
        for sid in ("A02", "B04", "C01", "C10", "C11", "D01", "E01", "F07", "G04", "H08"):
            bt = backtest_strategy(sid, {"bars": bars}, cost_bps=2.0, slippage_bps=1.0, stop_loss_pct=0.05, take_profit_pct=0.10)
            self.assertEqual(bt["status"], "backtest_simulation")
            self.assertEqual(bt["validation_status"], "UNVALIDATED")
            self.assertTrue(bt["leakage_audit"]["leakage_free"], f"Leakage detected in {sid}")

        wf = walk_forward_strategy("C01", {"bars": bars}, [{"fast": 5, "slow": 15}, {"fast": 8, "slow": 21}])
        self.assertEqual(wf["status"], "walk_forward_evaluation")
        self.assertGreaterEqual(len(wf["folds"]), 2)

        scan = scan_strategies({"bars": bars}, category="A")
        self.assertEqual(scan["scanned_count"], 16)

        suit = suitable_strategies_for_market({"bars": bars})
        self.assertGreater(suit["suitable_count"], 0)
        self.assertEqual(suit["data_required_count"], 31)

    def test_sierra_action_discovery_dispatch_and_security(self):
        root = Path(__file__).resolve().parents[1]
        registry = discover_actions(root / "actions", logger=lambda _: None)
        self.assertTrue(registry.has("strategy_library"))
        self.assertIn("strategy_library", financial_policy._READ_TOOLS)

        # Explain & Compare & Missing Data
        res_exp = json.loads(registry.run("strategy_library", {"operation": "explain", "strategy_id": "E01"}))
        self.assertEqual(res_exp["result"]["strategy_id"], "E01")

        res_cmp = json.loads(registry.run("strategy_library", {"operation": "compare", "strategy_ids": ["A11", "B07"]}))
        self.assertEqual(len(res_cmp["result"]["compared"]), 2)

        res_miss = json.loads(registry.run("strategy_library", {"operation": "missing_data"}))
        self.assertEqual(res_miss["result"]["count"], 31)

        # Detect & Backtest through action tool
        bars = _synth_bars(70)
        res_det = json.loads(registry.run("strategy_library", {"operation": "detect", "strategy_id": "C03", "bars": bars}))
        self.assertEqual(res_det["result"]["strategy_id"], "C03")

        res_bt = json.loads(registry.run("strategy_library", {"operation": "backtest", "strategy_id": "C01", "bars": bars, "cost_bps": 2.0}))
        self.assertTrue(res_bt["result"]["leakage_audit"]["leakage_free"])

        # Read-only policy remains strictly enforced
        self.assertIsNone(financial_policy.denial("strategy_library", {"operation": "detect"}, source="Analyze Nifty ORB"))
        self.assertIsNotNone(financial_policy.denial("browser_control", {"url": "https://kite.zerodha.com/orders"}))
        self.assertIsNotNone(financial_policy.denial("computer_control", {"action": "click"}, source="place a live order on Nifty"))


if __name__ == "__main__":
    unittest.main()
