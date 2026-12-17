"""Comprehensive automated tests for Sierra's Trading Situational Awareness & Context Intelligence System.

Uses synthetic chart fixtures, simulated trading events, and mocked market/broker
data. Never conducts live financial execution or network broker calls.
"""

from __future__ import annotations

from contextlib import closing
from datetime import datetime, timedelta
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

from actions import trading_context as trading_context_action
from core import trading_evidence as evidence
from core.action_loader import discover_actions
from core.financial_policy import DENIED, denial
from core.screen_privacy import ScreenCaptureBlocked, access as screen_access
from core.trading_alerts import AlertUnavailable, FyersMarketData, IST
from core.trading_chart_analysis import analyze_instrument_chart, multi_timeframe_summary
from core.trading_context_engine import TradingContextEngine
from core.trading_cross_chart import analyze_cross_charts
from core.trading_events import EventProcessor, parse_trading_event
from core.trading_positions import PositionManager, PositionState
from core.trading_response_guard import compute_contextual_probabilities, validate_trading_response
from core.trading_screen import inspect as legacy_screen_inspect
from core.trading_session_memory import TradingSessionMemory
from core.trading_visual import ChartRegistry, inspect_chart_screen, normalize_instrument_text

OPEN = int(datetime(2026, 12, 16, 9, 15, tzinfo=IST).timestamp())


def _bars(count: int = 30, start: int = OPEN, step: int = 300, base: float = 24500.0, drift: float = 4.0) -> list[list[float]]:
    rows = []
    price = base
    for i in range(count):
        o = price
        c = price + drift if i % 3 != 0 else price - drift * 0.4
        h = max(o, c) + abs(drift) * 0.8 + 1.0
        low = min(o, c) - abs(drift) * 0.7 - 1.0
        rows.append([start + i * step, round(o, 2), round(h, 2), round(low, 2), round(c, 2), 1000 + i * 25])
        price = c
    return rows


def _draw_panel(draw: ImageDraw.ImageDraw, box: tuple[int, int, int, int], *, candles: int = 10, border: bool = True) -> list[int]:
    x0, y0, x1, y1 = box
    if border:
        draw.rectangle((x0, y0, x1, y1), outline=(95, 95, 105), width=2)
    pw = x1 - x0
    ph = y1 - y0
    plot_l = x0 + int(pw * 0.08)
    plot_r = x0 + int(pw * 0.80)
    plot_t = y0 + int(ph * 0.24)
    plot_b = y0 + int(ph * 0.82)
    draw.line((plot_l, plot_b, plot_r, plot_b), fill=(130, 130, 130))
    draw.line((plot_r, plot_t, plot_r, plot_b), fill=(130, 130, 130))
    step = max(12, (plot_r - plot_l - 16) // max(1, candles))
    mid_y = (plot_t + plot_b) // 2
    for i in range(candles):
        cx = plot_l + 10 + i * step
        cy = mid_y + int(((i % 4) - 1.5) * max(4, (plot_b - plot_t) // 14))
        color = (14, 170, 96) if i % 2 else (215, 55, 65)
        draw.line((cx, cy - 10, cx, cy + 16), fill=color, width=1)
        draw.rectangle((cx - 3, cy - 3, cx + 3, cy + 8), fill=color)
    return [plot_l, plot_t, plot_r, plot_b]


def _make_grid_image(panels_boxes: list[tuple[int, int, int, int]], size: tuple[int, int] = (1280, 720)) -> bytes:
    img = Image.new("RGB", size, (20, 22, 26))
    draw = ImageDraw.Draw(img)
    for box in panels_boxes:
        _draw_panel(draw, box, candles=10, border=True)
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _tokens_for_panel(box: tuple[int, int, int, int], header: str, ticks: list[str], times: list[str], *, ltp: str | None = None) -> list[dict]:
    x0, y0, x1, y1 = box
    pw, ph = x1 - x0, y1 - y0
    tokens: list[dict] = []
    # Header tokens at top of panel
    cur_x = x0 + 14
    hy = y0 + 10
    for word in header.split():
        w = max(14, len(word) * 8)
        tokens.append({"text": word, "left": cur_x, "top": hy, "width": w, "height": 14, "conf": 0.94})
        cur_x += w + 6
    if ltp:
        tokens.append({"text": "LTP", "left": x0 + int(pw * 0.58), "top": hy, "width": 24, "height": 14, "conf": 0.92})
        tokens.append({"text": ltp, "left": x0 + int(pw * 0.65), "top": hy, "width": 52, "height": 14, "conf": 0.92})
    # Monotone right-side price axis ticks
    ax_x = x0 + int(pw * 0.84)
    plot_t = y0 + int(ph * 0.24)
    plot_b = y0 + int(ph * 0.82)
    for idx, label in enumerate(ticks):
        ty = plot_t + int(idx * (plot_b - plot_t) / max(1, len(ticks) - 1))
        tokens.append({"text": label, "left": ax_x, "top": ty, "width": 52, "height": 12, "conf": 0.95})
    # Time axis ticks along bottom
    time_y = y0 + int(ph * 0.87)
    for idx, tlabel in enumerate(times):
        tx = x0 + int(pw * (0.14 + idx * 0.28))
        tokens.append({"text": tlabel, "left": tx, "top": time_y, "width": 36, "height": 12, "conf": 0.93})
    return tokens


class FakeBrokerProvider:
    def __init__(self, positions: list[dict] | None = None, *, available: bool = True):
        self._positions = positions or []
        self._available = available

    def fetch_positions(self):
        return {
            "available": self._available,
            "positions": list(self._positions),
            "source": "mock_readonly_broker" if self._available else "broker_positions_unavailable",
            "observed_at": OPEN + 1200,
        }


class MultiChartRecognitionTests(unittest.TestCase):
    def test_single_index_and_single_option_chart(self):
        box = (20, 20, 1240, 680)
        img = _make_grid_image([box])
        idx_tokens = _tokens_for_panel(box, "NSE:NIFTY50-INDEX 5m Candlestick EMA VWAP", ["24600.00", "24550.00", "24500.00"], ["09:30", "10:00"], ltp="24560.25")
        res = inspect_chart_screen(img, ocr_input=idx_tokens)
        self.assertEqual(res["layout"], "single")
        self.assertEqual(len(res["panels"]), 1)
        ident = res["panels"][0]["identity"]
        self.assertEqual(ident["instrument"], "NSE:NIFTY50-INDEX")
        self.assertEqual(ident["instrument_type"], "index")
        self.assertEqual(ident["timeframe"], "5m")
        self.assertEqual(ident["chart_type"], "candlestick")
        self.assertEqual(ident["indicators"], ["EMA", "VWAP"])
        self.assertEqual(ident["displayed_price"], 24560.25)

        opt_tokens = _tokens_for_panel(box, "NIFTY 24500 CE 1m Heikin Ashi RSI", ["160.00", "140.00", "120.00"], ["09:30", "09:45"], ltp="145.50")
        res_opt = inspect_chart_screen(img, ocr_input=opt_tokens)
        ident_opt = res_opt["panels"][0]["identity"]
        self.assertEqual(ident_opt["instrument"], "NIFTY 24500 CE")
        self.assertEqual(ident_opt["instrument_type"], "call_option")
        self.assertEqual(ident_opt["option_type"], "CE")
        self.assertEqual(ident_opt["strike_price"], 24500.0)
        self.assertEqual(ident_opt["timeframe"], "1m")

    def test_two_and_four_simultaneous_charts_rearrangement_resize_and_symbol_change(self):
        # 2 charts side-by-side
        boxes2 = [(10, 10, 630, 700), (650, 10, 1270, 700)]
        img2 = _make_grid_image(boxes2)
        tok2 = (
            _tokens_for_panel(boxes2[0], "NSE:NIFTY50-INDEX 5m EMA", ["24600.0", "24550.0", "24500.0"], ["09:30", "10:00"])
            + _tokens_for_panel(boxes2[1], "NIFTY 24500 CE 1m VWAP", ["160.0", "140.0", "120.0"], ["09:30", "09:45"])
        )
        res2 = inspect_chart_screen(img2, ocr_input=tok2)
        self.assertEqual(res2["layout"], "dual")
        self.assertEqual(len(res2["panels"]), 2)
        self.assertEqual({p["identity"]["instrument_type"] for p in res2["panels"]}, {"index", "call_option"})

        # 4 simultaneous charts: 2 indices + 1 Call premium + 1 Put premium
        boxes4 = [(10, 10, 630, 350), (650, 10, 1270, 350), (10, 365, 630, 705), (650, 365, 1270, 705)]
        img4 = _make_grid_image(boxes4)
        tok4 = (
            _tokens_for_panel(boxes4[0], "NSE:NIFTY50-INDEX 5m EMA", ["24600.0", "24550.0", "24500.0"], ["09:30", "10:00"])
            + _tokens_for_panel(boxes4[1], "NSE:NIFTYBANK-INDEX 5m EMA", ["52400.0", "52200.0", "52000.0"], ["09:30", "10:00"])
            + _tokens_for_panel(boxes4[2], "NIFTY 24500 CE 1m VWAP", ["165.0", "140.0", "115.0"], ["09:30", "09:45"])
            + _tokens_for_panel(boxes4[3], "NIFTY 24500 PE 1m VWAP", ["135.0", "115.0", "95.0"], ["09:30", "09:45"])
        )
        res4 = inspect_chart_screen(img4, ocr_input=tok4)
        self.assertEqual(res4["layout"], "quad_or_grid")
        self.assertEqual(len(res4["panels"]), 4)

        registry = ChartRegistry()
        up1 = registry.update_from_observation(res4, observed_at=OPEN + 60)
        by_loc = {c["spatial_location"]: c for c in up1["charts"]}
        self.assertEqual(by_loc["upper-left"]["instrument"], "NSE:NIFTY50-INDEX")
        self.assertEqual(by_loc["upper-right"]["instrument"], "NSE:NIFTYBANK-INDEX")
        self.assertEqual(by_loc["lower-left"]["instrument"], "NIFTY 24500 CE")
        self.assertEqual(by_loc["lower-right"]["instrument"], "NIFTY 24500 PE")
        ce_id = by_loc["lower-left"]["chart_id"]
        idx_id = by_loc["upper-left"]["chart_id"]

        # Rearrange + Resize (swap NIFTY 24500 CE to upper-right with wider bounds!)
        boxes_rearranged = [(10, 10, 500, 350), (520, 10, 1270, 380)]
        img_re = _make_grid_image(boxes_rearranged)
        tok_re = (
            _tokens_for_panel(boxes_rearranged[0], "NSE:NIFTY50-INDEX 15m EMA", ["24600.0", "24550.0", "24500.0"], ["09:30", "10:00"])
            + _tokens_for_panel(boxes_rearranged[1], "NIFTY 24500 CE 1m VWAP", ["170.0", "150.0", "130.0"], ["09:30", "09:45"])
        )
        res_re = inspect_chart_screen(img_re, ocr_input=tok_re)
        up2 = registry.update_from_observation(res_re, observed_at=OPEN + 120)
        re_by_inst = {c["instrument"]: c for c in up2["charts"]}
        self.assertEqual(re_by_inst["NIFTY 24500 CE"]["chart_id"], ce_id)
        self.assertEqual(re_by_inst["NIFTY 24500 CE"]["spatial_location"], "right")
        self.assertEqual(re_by_inst["NSE:NIFTY50-INDEX"]["chart_id"], idx_id)
        self.assertEqual(re_by_inst["NSE:NIFTY50-INDEX"]["timeframe"], "15m")
        self.assertTrue(any(e["event"] == "chart_timeframe_changed" for e in up2["events"]))
        self.assertTrue(any(e["event"] == "chart_rearranged" for e in up2["events"]))

        # Symbol change in the left slot -> invalidates old identity
        tok_changed = (
            _tokens_for_panel(boxes_rearranged[0], "NIFTY 24600 PE 5m", ["120.0", "100.0", "80.0"], ["09:30", "10:00"])
            + _tokens_for_panel(boxes_rearranged[1], "NIFTY 24500 CE 1m VWAP", ["170.0", "150.0", "130.0"], ["09:30", "09:45"])
        )
        # Re-use single panel with changed symbol at same spatial bounds to verify slot invalidation
        single_box = [(10, 10, 500, 350)]
        img_chg = _make_grid_image(single_box)
        res_chg = inspect_chart_screen(img_chg, ocr_input=_tokens_for_panel(single_box[0], "NIFTY 24600 PE 5m", ["120.0", "100.0", "80.0"], ["09:30", "10:00"]))
        up3 = registry.update_from_observation(res_chg, observed_at=OPEN + 180)
        self.assertTrue(any(e["event"] == "chart_symbol_changed" for e in up3["events"]))
        self.assertEqual(up3["charts"][0]["instrument"], "NIFTY 24600 PE")

    def test_ambiguous_header_price_scale_mismatch_and_partial_obscuration(self):
        # Price scale is 105-145 (option premium range) while header ambiguously says 'NIFTY 5m'
        box = (20, 20, 1240, 680)
        img = _make_grid_image([box])
        tokens = _tokens_for_panel(box, "NIFTY 5m", ["145.00", "125.00", "105.00"], ["09:30", "10:00"], ltp="130.00")
        res = inspect_chart_screen(img, ocr_input=tokens)
        ident = res["panels"][0]["identity"]
        self.assertEqual(ident["identity_status"], "ambiguous")
        self.assertNotEqual(ident["instrument_type"], "index")
        self.assertIn("refusing to assign index identity", ident["conflict"])

        # Missing OCR -> unknown, never invents from candle shape/colour
        res_no_ocr = inspect_chart_screen(img, run_ocr=lambda _: "")
        self.assertEqual(res_no_ocr["panels"][0]["identity"]["identity_status"], "unknown")
        self.assertFalse(res_no_ocr["panels"][0]["identity"]["identified"])

        # Partially obscured / overlapping windows
        overlap_boxes = [(20, 20, 700, 500), (350, 180, 1050, 680)]
        img_ov = _make_grid_image(overlap_boxes)
        res_ov = inspect_chart_screen(img_ov, ocr_input=[])
        if len(res_ov["panels"]) >= 2:
            self.assertTrue(any(p["partially_obscured"] for p in res_ov["panels"]))

    def test_visual_identification_recovery_after_user_correction(self):
        with TemporaryDirectory() as tmp:
            engine = TradingContextEngine(session_db_path=Path(tmp) / "sess.sqlite3")
            box = (20, 20, 1240, 680)
            img = _make_grid_image([box])
            # Suppose initially mislabeled as Nifty index
            toks = _tokens_for_panel(box, "NSE:NIFTY50-INDEX 5m", ["24600.0", "24550.0", "24500.0"], ["09:30", "10:00"])
            engine.observe_screen_frame(img, enforce_privacy=False, ocr_input=toks, observed_at=OPEN + 60)
            res = engine.observe_conversation("Correction: woh Nifty index chart nahi, NIFTY 24500 CE hai", timestamp=OPEN + 90)
            self.assertTrue(res["event_detected"])
            self.assertEqual(res["event"]["event_type"], "CHART_CORRECTION")
            charts = engine.charts.all_charts(visible_only=True)
            self.assertEqual(charts[0].instrument, "NIFTY 24500 CE")
            self.assertEqual(charts[0].instrument_type, "call_option")
            self.assertEqual(charts[0].identity_status, "user_corrected")


class PositionAndEventAwarenessTests(unittest.TestCase):
    def test_full_position_lifecycle_and_hindi_hinglish_english_events(self):
        with TemporaryDirectory() as tmp:
            engine = TradingContextEngine(session_db_path=Path(tmp) / "sess.sqlite3")
            self.assertEqual(engine.positions.open_positions(), [])

            # Non-trading phone call must NEVER trigger Call option entry!
            non_trade = engine.observe_conversation("Mom ko call kar do", timestamp=OPEN + 10)
            self.assertFalse(non_trade["event_detected"])
            self.assertEqual(engine.positions.open_positions(), [])

            # Setup 4-chart layout so "Call liya hai" resolves strike cleanly
            boxes = [(10, 10, 630, 350), (650, 10, 1270, 350), (10, 365, 630, 705), (650, 365, 1270, 705)]
            img = _make_grid_image(boxes)
            toks = (
                _tokens_for_panel(boxes[0], "NSE:NIFTY50-INDEX 5m", ["24600.0", "24550.0", "24500.0"], ["09:30", "10:00"])
                + _tokens_for_panel(boxes[1], "NSE:NIFTYBANK-INDEX 5m", ["52400.0", "52200.0", "52000.0"], ["09:30", "10:00"])
                + _tokens_for_panel(boxes[2], "NIFTY 24500 CE 1m", ["160.0", "140.0", "120.0"], ["09:30", "09:45"])
                + _tokens_for_panel(boxes[3], "NIFTY 24500 PE 1m", ["130.0", "110.0", "90.0"], ["09:30", "09:45"])
            )
            engine.observe_screen_frame(img, enforce_privacy=False, ocr_input=toks, observed_at=OPEN + 20)

            # Hinglish entry report ("Call liya hai" with price & qty)
            e1 = engine.observe_conversation("Call liya hai @ 120 100 qty", timestamp=OPEN + 30)
            self.assertTrue(e1["event_detected"])
            pos = e1["position"]
            self.assertEqual(pos["instrument"], "NIFTY 24500 CE")
            self.assertEqual(pos["status"], PositionState.ENTRY_REPORTED.value)
            self.assertTrue(pos["is_open"])
            self.assertEqual(pos["average_entry_price"], 120.0)
            self.assertEqual(pos["remaining_quantity"], 100.0)

            # Multi-turn retention: prompt context and validator must remember open position
            self.assertIn("DO NOT ask if entered", engine.prompt_context_summary())
            val_ask = engine.validate_reply("Have you entered the trade yet?")
            self.assertFalse(val_ask["valid"])
            self.assertEqual(val_ask["violations"][0]["code"], "redundant_entry_question")

            # Trailing SL ("SL cost par kar diya" / "Maine SL trail kiya") -> MUST remain OPEN!
            e2 = engine.observe_conversation("SL cost par kar diya", timestamp=OPEN + 60)
            self.assertEqual(e2["event"]["event_type"], "STOP_LOSS_TRAILED")
            self.assertTrue(e2["position"]["is_open"])
            self.assertEqual(e2["position"]["current_stop_loss"], 120.0)
            self.assertEqual(e2["position"]["sl_trail_mode"], "breakeven_cost")
            self.assertFalse(e2["position"]["realized_pnl_guaranteed"])
            self.assertEqual(e2["position"]["realized_pnl"], 0.0)

            # Validator blocks misinterpreting trailing SL as closed / guaranteed / realized
            val_closed = engine.validate_reply("Great, your trade is closed and profit is secured!")
            self.assertFalse(val_closed["valid"])
            self.assertEqual(val_closed["violations"][0]["code"], "trailing_sl_or_open_treated_as_closed")

            val_realized = engine.validate_reply("You now have realized profit on this trade.")
            self.assertFalse(val_realized["valid"])
            self.assertEqual(val_realized["violations"][0]["code"], "unrealized_treated_as_realized")

            # Quantity increase
            e3 = engine.observe_conversation("Added 50 qty at 135", timestamp=OPEN + 90)
            self.assertEqual(e3["event"]["event_type"], "QUANTITY_INCREASED")
            self.assertEqual(e3["position"]["remaining_quantity"], 150.0)
            self.assertAlmostEqual(e3["position"]["average_entry_price"], 125.0)
            self.assertEqual(e3["position"]["status"], PositionState.POSITION_INCREASED.value)

            # SL trail upward to 130
            e4 = engine.observe_conversation("SL upar kar diya to 130", timestamp=OPEN + 120)
            self.assertEqual(e4["event"]["event_type"], "STOP_LOSS_TRAILED")
            self.assertEqual(e4["position"]["current_stop_loss"], 130.0)
            self.assertTrue(e4["position"]["is_open"])

            # Market price update -> unrealized PnL, MFE/MAE
            engine.observe_market_data(quotes={"NIFTY 24500 CE": {"price": 150.0, "provider_time": OPEN + 130}}, observed_at=OPEN + 130)
            open_p = engine.positions.open_positions()[0]
            self.assertAlmostEqual(open_p.unrealized_pnl, (150.0 - 125.0) * 150.0)
            self.assertGreater(open_p.mfe, 0)

            # Partial exit ("Half quantity nikal di") -> PARTIALLY_CLOSED, remaining still open
            e5 = engine.observe_conversation("Half quantity nikal di", timestamp=OPEN + 150)
            self.assertEqual(e5["event"]["event_type"], "PARTIAL_EXIT")
            self.assertEqual(e5["position"]["status"], PositionState.PARTIALLY_CLOSED.value)
            self.assertEqual(e5["position"]["remaining_quantity"], 75.0)
            self.assertGreater(e5["position"]["realized_pnl"], 0.0)
            self.assertTrue(e5["position"]["is_open"])

            # Target triggered vs full exit
            e6 = engine.observe_conversation("Target hit ho gaya", timestamp=OPEN + 180)
            self.assertEqual(e6["event"]["event_type"], "TARGET_TRIGGERED")
            self.assertEqual(e6["position"]["status"], PositionState.EXIT_PENDING.value)

            e7 = engine.observe_conversation("Maine exit kar diya at 165", timestamp=OPEN + 200)
            self.assertEqual(e7["event"]["event_type"], "MANUAL_EXIT")
            self.assertEqual(e7["position"]["status"], PositionState.POSITION_CLOSED.value)
            self.assertEqual(e7["position"]["remaining_quantity"], 0.0)
            self.assertEqual(e7["position"]["unrealized_pnl"], 0.0)

    def test_all_hindi_hinglish_phrases_and_sl_trigger_vs_fill(self):
        cases = [
            ("Maine trade le liya.", "ENTRY_REPORTED"),
            ("Entry ho gayi.", "ENTRY_REPORTED"),
            ("Maine SL trail kiya.", "STOP_LOSS_TRAILED"),
            ("SL cost par kar diya.", "STOP_LOSS_TRAILED"),
            ("SL upar kar diya.", "STOP_LOSS_TRAILED"),
            ("Half quantity nikal di.", "PARTIAL_EXIT"),
            ("Position abhi open hai.", "POSITION_OPEN_CONFIRMED"),
            ("Target hit ho gaya.", "TARGET_TRIGGERED"),
            ("Maine exit kar diya.", "MANUAL_EXIT"),
            ("Call liya hai.", "ENTRY_REPORTED"),
            ("Put mein position hai.", "ENTRY_REPORTED"),
            ("SL hit ho gaya.", "STOP_LOSS_TRIGGERED"),
            ("SL fill ho gaya at 105", "STOP_LOSS_FILLED"),
            ("मैंने ट्रेड ले लिया", "ENTRY_REPORTED"),
        ]
        for text, expected in cases:
            with self.subTest(text=text):
                parsed = parse_trading_event(text, timestamp=OPEN + 100)
                self.assertIsNotNone(parsed, text)
                self.assertEqual(parsed["event_type"], expected)

    def test_multiple_simultaneous_positions_broker_reconciliation_and_contradiction(self):
        with TemporaryDirectory() as tmp:
            broker = FakeBrokerProvider([
                {"symbol": "NFO:NIFTY26DEC24500CE", "instrument": "NIFTY 24500 CE",
                 "canonical_key": "OPT:NIFTY:24500:CE", "net_qty": 75, "avg_price": 120.0},
            ])
            engine = TradingContextEngine(session_db_path=Path(tmp) / "sess.sqlite3", broker_provider=broker)
            engine.observe_conversation("Put mein position hai NIFTY 24500 PE @ 90 75 qty", timestamp=OPEN + 50)
            ctx = engine.build_fused_context(now=OPEN + 60, check_broker=True)

            # Now we have 2 open positions (broker CE + user-reported PE) AND a contradiction because broker lacks PE!
            self.assertEqual(ctx["open_positions_count"], 2)
            self.assertTrue(any(c["kind"] == "position_mismatch" for c in ctx["contradictions"]))
            pe_pos = next(p for p in ctx["positions"] if p["instrument"] == "NIFTY 24500 PE")
            self.assertEqual(pe_pos["verification_confidence"], "conflicting")

            # Ambiguous SL trail without naming which of the 2 open positions
            ambig = engine.observe_conversation("Maine SL trail kiya", timestamp=OPEN + 70)
            self.assertTrue(ambig["ambiguous"])
            self.assertEqual(len(ambig["candidates"]), 2)

            # Visual markers / SL lines alone must NEVER create an open position
            pm = PositionManager()
            pm.observe_visual_markers([{"lines": ["NIFTY 24500 CE SL 105.00"]}])
            self.assertEqual(pm.open_positions(), [])

    def test_session_restoration_same_day_vs_next_day(self):
        with TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "sess.sqlite3"
            e1 = TradingContextEngine(session_db_path=db_path)
            e1.observe_conversation("Entered NIFTY 24500 CE @ 120 75 qty", timestamp=OPEN + 60)
            e1.persist(now=OPEN + 60)

            # Same-day restart -> restores position with needs_verification=True
            e2 = TradingContextEngine(session_db_path=db_path)
            e2.restore_session(now=OPEN + 3600)
            opens = e2.positions.open_positions()
            self.assertEqual(len(opens), 1)
            self.assertTrue(opens[0].needs_verification)
            self.assertEqual(opens[0].instrument, "NIFTY 24500 CE")

            # Next-day restart -> NEVER assumes yesterday's position is open today!
            tomorrow = OPEN + 86400
            e3 = TradingContextEngine(session_db_path=db_path)
            e3.restore_session(now=tomorrow)
            self.assertEqual(e3.positions.open_positions(), [])


class ChartAnalysisCrossChartQuantAndValidationTests(unittest.TestCase):
    def test_independent_chart_analysis_and_cross_chart_intelligence(self):
        idx_bars = _bars(30, base=24500.0, drift=8.0)
        bn_bars = _bars(30, base=52000.0, drift=2.0)
        ce_bars = _bars(30, base=120.0, drift=3.0)
        pe_bars = _bars(30, base=140.0, drift=-2.5)

        ana_idx = analyze_instrument_chart("NSE:NIFTY50-INDEX", timeframe="5m", closed_bars=idx_bars)
        self.assertTrue(ana_idx["numerical_available"])
        self.assertEqual(ana_idx["candle_lifecycle"], "closed_candle")
        self.assertIsNotNone(ana_idx["market_structure"]["bias"])
        self.assertTrue(ana_idx["support_resistance"])
        self.assertIsNotNone(ana_idx["indicators"]["ema_relation"])

        mtf = multi_timeframe_summary({"5m": ana_idx, "15m": analyze_instrument_chart("NSE:NIFTY50-INDEX", timeframe="15m", closed_bars=idx_bars)})
        self.assertEqual(mtf["alignment"], "aligned")

        charts = [
            {"chart_id": "chart_1", "spatial_location": "upper-left", "instrument": "NSE:NIFTY50-INDEX", "symbol": "NSE:NIFTY50-INDEX", "instrument_type": "index", "underlying": "NIFTY50", "timeframe": "5m", "identity_status": "identified"},
            {"chart_id": "chart_2", "spatial_location": "upper-right", "instrument": "NSE:NIFTYBANK-INDEX", "symbol": "NSE:NIFTYBANK-INDEX", "instrument_type": "index", "underlying": "NIFTYBANK", "timeframe": "5m", "identity_status": "identified"},
            {"chart_id": "chart_3", "spatial_location": "lower-left", "instrument": "NIFTY 24500 CE", "symbol": "NFO:NIFTY24500CE", "instrument_type": "call_option", "underlying": "NIFTY", "option_type": "CE", "strike_price": 24500.0, "timeframe": "1m", "identity_status": "identified"},
            {"chart_id": "chart_4", "spatial_location": "lower-right", "instrument": "NIFTY 24500 PE", "symbol": "NFO:NIFTY24500PE", "instrument_type": "put_option", "underlying": "NIFTY", "option_type": "PE", "strike_price": 24500.0, "timeframe": "1m", "identity_status": "identified"},
        ]
        analyses = {
            "NSE:NIFTY50-INDEX": ana_idx,
            "NSE:NIFTYBANK-INDEX": analyze_instrument_chart("NSE:NIFTYBANK-INDEX", timeframe="5m", closed_bars=bn_bars),
            "NIFTY 24500 CE": analyze_instrument_chart("NIFTY 24500 CE", timeframe="1m", closed_bars=ce_bars),
            "NIFTY 24500 PE": analyze_instrument_chart("NIFTY 24500 PE", timeframe="1m", closed_bars=pe_bars),
        }
        cross = analyze_cross_charts(charts=charts, analyses=analyses)
        self.assertTrue(cross["available"])
        self.assertTrue(any(p["relationship"] == "call_vs_put" for p in cross["pairs"]))
        self.assertTrue(any(p["relationship"] == "multi_index" for p in cross["pairs"]))
        self.assertTrue(cross["observations"])

    def test_probabilities_require_minimum_sample_and_report_provenance(self):
        unavail = compute_contextual_probabilities(
            empirical_counts={"breakout_continuation": (8, 12)},
            entry_price=120.0,
            stop_loss=105.0,
            target=150.0,
            atr=7.5,
        )
        self.assertEqual(unavail["status"], "PROBABILITY_UNAVAILABLE")
        self.assertIsNone(unavail["estimates"]["breakout_continuation"]["probability"])
        self.assertAlmostEqual(unavail["risk_reward"]["rr_ratio"], 2.0)
        self.assertAlmostEqual(unavail["volatility_adjusted"]["stop_in_atr"], 2.0)

        avail = compute_contextual_probabilities(
            empirical_counts={"target_before_stop": (24, 40)},
            entry_price=120.0,
            stop_loss=105.0,
            target=150.0,
        )
        self.assertEqual(avail["status"], "AVAILABLE_WITH_PROVENANCE")
        est = avail["estimates"]["target_before_stop"]
        self.assertAlmostEqual(est["probability"], 0.6)
        self.assertEqual(est["sample_size"], 40)
        self.assertEqual(len(est["uncertainty_95"]), 2)
        self.assertIsNotNone(avail["expected_value_r"]["ev_in_r"])

    def test_spatial_references_and_validation_guards(self):
        with TemporaryDirectory() as tmp:
            engine = TradingContextEngine(session_db_path=Path(tmp) / "sess.sqlite3")
            boxes = [(10, 10, 630, 350), (650, 10, 1270, 350), (10, 365, 630, 705), (650, 365, 1270, 705)]
            img = _make_grid_image(boxes)
            toks = (
                _tokens_for_panel(boxes[0], "NSE:NIFTY50-INDEX 5m", ["24600.0", "24550.0", "24500.0"], ["09:30", "10:00"])
                + _tokens_for_panel(boxes[1], "NSE:NIFTYBANK-INDEX 5m", ["52400.0", "52200.0", "52000.0"], ["09:30", "10:00"])
                + _tokens_for_panel(boxes[2], "NIFTY 24500 CE 1m", ["160.0", "140.0", "120.0"], ["09:30", "09:45"])
                + _tokens_for_panel(boxes[3], "NIFTY 24500 PE 1m", ["130.0", "110.0", "90.0"], ["09:30", "09:45"])
            )
            engine.observe_screen_frame(img, enforce_privacy=False, ocr_input=toks, observed_at=OPEN + 20)

            self.assertEqual(engine.charts.resolve_reference("upper-left chart")["chart"]["instrument"], "NSE:NIFTY50-INDEX")
            self.assertEqual(engine.charts.resolve_reference("call premium wala chart")["chart"]["instrument"], "NIFTY 24500 CE")
            self.assertEqual(engine.charts.resolve_reference("put wala chart")["chart"]["instrument"], "NIFTY 24500 PE")

            ctx = engine.build_fused_context(now=OPEN + 30, check_broker=False)
            ctx["overall_freshness"] = "stale"
            val = validate_trading_response(
                "Looking at the lower-left index chart, live price is breaking out and I have placed your SL order on FYERS.",
                ctx,
                proposed_claims={"instrument": "NIFTY 24500 CE", "timeframe": "15m", "claimed_probability": 0.8},
            )
            codes = {v["code"] for v in val["violations"]}
            self.assertIn("option_confused_with_index", codes)
            self.assertIn("stale_presented_as_live", codes)
            self.assertIn("prohibited_execution_claim", codes)
            self.assertIn("timeframe_mismatch", codes)
            self.assertIn("fabricated_probability", codes)


class ReliabilitySecurityAndIntegrationTests(unittest.TestCase):
    def tearDown(self):
        screen_access.set_from_dashboard(False)
        trading_context_action.set_trading_context_engine(None)

    def test_duplicate_out_of_order_stale_and_continuous_observer_cooldowns(self):
        proc = EventProcessor(dedup_window_seconds=10)
        ev1 = parse_trading_event("Entered NIFTY 24500 CE @ 120", timestamp=OPEN + 100)
        self.assertTrue(proc.ingest(ev1)["accepted"])
        dup = proc.ingest(parse_trading_event("Entered NIFTY 24500 CE @ 120", timestamp=OPEN + 105))
        self.assertTrue(dup["duplicate"])
        self.assertFalse(dup["accepted"])

        ev2 = parse_trading_event("SL trail to 130 for NIFTY 24500 CE", timestamp=OPEN + 200)
        self.assertTrue(proc.ingest(ev2)["accepted"])
        # Out-of-order stale event arriving after newer state
        ooo = proc.ingest(parse_trading_event("SL trail to 110 for NIFTY 24500 CE", timestamp=OPEN + 150))
        self.assertTrue(ooo["out_of_order"])
        self.assertFalse(ooo["accepted"])

        with TemporaryDirectory() as tmp:
            engine = TradingContextEngine(session_db_path=Path(tmp) / "sess.sqlite3", cooldown_seconds=120)
            engine.observe_conversation("Entered NIFTY 24500 CE @ 120 SL 105 75 qty", timestamp=OPEN + 10)
            engine.observe_market_data(report={"symbol": "NIFTY 24500 CE", "timeframe": "1m", "quality": "disconnected", "observed": OPEN + 20, "auxiliary": {"quotes": {"NIFTY 24500 CE": {"price": 105.0}}}})
            c1 = engine.observe_continuous_cycle(now=OPEN + 20, check_broker=False)
            self.assertTrue(c1["notices"])
            # Within cooldown -> deduplicated
            c2 = engine.observe_continuous_cycle(now=OPEN + 40, check_broker=False)
            self.assertEqual(c2["notices"], [])

    def test_screen_permission_disabled_and_revoked_and_nonvisual_continuation(self):
        with TemporaryDirectory() as tmp:
            engine = TradingContextEngine(session_db_path=Path(tmp) / "sess.sqlite3")
            screen_access.set_from_dashboard(False)
            img = _make_grid_image([(20, 20, 1240, 680)])
            with self.assertRaises(ScreenCaptureBlocked):
                engine.observe_screen_frame(img, ticket=None)
            self.assertIsNone(screen_access.ticket())  # Never auto-activates screen sharing!

            # Non-visual tracking continues cleanly when screen sharing is OFF
            engine.observe_conversation("Entered NIFTY 24500 CE @ 120 75 qty", timestamp=OPEN + 20)
            engine.observe_market_data(quotes={"NIFTY 24500 CE": {"price": 135.0}}, observed_at=OPEN + 40)
            ctx = engine.build_fused_context(now=OPEN + 40, check_broker=False)
            self.assertFalse(ctx["screen_sharing_active"])
            self.assertEqual(ctx["open_positions_count"], 1)

            # Mid-inspection revocation discards result cleanly
            screen_access.set_from_dashboard(True)
            t = screen_access.ticket()
            def revoke_during_ocr(_):
                screen_access.set_from_dashboard(False)
                return ""
            with self.assertRaises(ScreenCaptureBlocked):
                legacy_screen_inspect(None, ticket=t, capture=lambda _: (img, "image/png"), run_ocr=revoke_during_ocr)

    def test_financial_execution_remains_strictly_blocked_and_action_discovered(self):
        registry = discover_actions(Path(__file__).resolve().parents[1] / "actions")
        self.assertTrue(registry.has("trading_context"))
        self.assertIsNone(denial("trading_context", {"operation": "get_context"}, "check my trading context"))
        # Order placement / modification via automation or broker pathways remains blocked
        self.assertEqual(denial("browser_control", {}, "place live order on FYERS"), DENIED)
        self.assertEqual(denial("computer_control", {}, "trail SL on FYERS terminal"), DENIED)
        with patch("core.trading_alerts.requests.get") as http:
            with self.assertRaises(AlertUnavailable):
                FyersMarketData(session=("a", "b"))._get("orders", {})
            http.assert_not_called()

        with TemporaryDirectory() as tmp:
            eng = TradingContextEngine(session_db_path=Path(tmp) / "sess.sqlite3")
            trading_context_action.set_trading_context_engine(eng)
            res = trading_context_action.run({"operation": "record_user_event", "text": "Maine SL trail kiya"})
            self.assertTrue(res["read_only"])
            self.assertFalse(res["broker_action_taken"])

    def test_main_sierra_live_trading_hooks_preserve_privacy_and_sync_state(self):
        from types import SimpleNamespace
        from core.awareness import Awareness
        from main import SierraLive
        import main as sierra_main

        with TemporaryDirectory() as tmp:
            tctx = TradingContextEngine(session_db_path=Path(tmp) / "live_sess.sqlite3")
            aw = Awareness()
            dummy = SimpleNamespace(_trading_context=tctx, _awareness=aw)

            # Screen OFF -> _observe_trading_screen never activates screen sharing and returns None
            screen_access.set_from_dashboard(False)
            img = _make_grid_image([(20, 20, 1240, 680)])
            self.assertIsNone(SierraLive._observe_trading_screen(dummy, img, None))
            self.assertIsNone(screen_access.ticket())

            # Conversation hook updates open position + awareness + prompt summary
            ev = SierraLive._observe_trading_message(dummy, "Maine trade le liya NIFTY 24500 CE @ 140")
            self.assertTrue(ev["event_detected"])
            self.assertIn("DO NOT ask if entered", SierraLive._trading_prompt_context(dummy))

            # Trailing SL preserves open state
            sl_ev = SierraLive._observe_trading_message(dummy, "Maine SL trail kiya to 145")
            self.assertEqual(sl_ev["event"]["event_type"], "STOP_LOSS_TRAILED")
            self.assertTrue(sl_ev["position"]["is_open"])

            # Report hook ingests market data and updates awareness context cleanly
            SierraLive._observe_trading_report(dummy, {
                "symbol": "NIFTY 24500 CE",
                "timeframe": "1m",
                "quality": "complete",
                "observed": OPEN + 90,
                "chart": {"facts": {"open": 144.0, "high": 149.0, "low": 143.0, "close": 145.0, "volume": 1200, "support": 138.0, "resistance": 152.0}},
                "strategies": [{"name": "Breakout", "state": "developing setup"}],
                "auxiliary": {"quotes": {"NIFTY 24500 CE": {"price": 145.0, "provider_time": OPEN + 90}}},
            })
            snap = tctx.positions.open_positions()[0]
            self.assertEqual(snap.current_stop_loss, 145.0)
            self.assertAlmostEqual(snap.current_market_price, 145.0)
            self.assertTrue(bool(aw._trading_context))

    def test_phase13_light_theme_visual_position_panel_and_voice_stream_validation(self):
        import asyncio
        from types import SimpleNamespace
        from core.awareness import Awareness
        from main import SierraLive
        import main as sierra_main

        # 1. Light-theme 4-chart layout + bottom visual Open Positions / Pending Orders panel
        img = Image.new("RGB", (1280, 860), (248, 250, 252))
        d = ImageDraw.Draw(img)
        chart_boxes = [(10, 10, 630, 320), (650, 10, 1270, 320), (10, 335, 630, 645), (650, 335, 1270, 645)]
        for x0, y0, x1, y1 in chart_boxes:
            d.rectangle((x0, y0, x1, y1), outline=(170, 176, 188), width=2)
            pl, pr, pt, pb = x0 + 45, x0 + 500, y0 + 68, y0 + 255
            d.line((pl, pb, pr, pb), fill=(115, 120, 130))
            d.line((pr, pt, pr, pb), fill=(115, 120, 130))
            for i in range(10):
                cx = pl + 16 + i * 42
                cy = (pt + pb) // 2 + ((i % 3) - 1) * 18
                col = (8, 153, 129) if i % 2 else (242, 54, 69)
                d.line((cx, cy - 10, cx, cy + 14), fill=col, width=1)
                d.rectangle((cx - 4, cy - 4, cx + 4, cy + 7), fill=col)
        # Bottom TradingView/FYERS-style Positions & Orders panel box
        d.rectangle((10, 660, 1270, 845), outline=(170, 176, 188), width=2)
        buf = BytesIO()
        img.save(buf, format="PNG")

        toks = (
            _tokens_for_panel(chart_boxes[0], "NSE:NIFTY50-INDEX 5m EMA", ["24600.0", "24550.0", "24500.0"], ["09:30", "10:00"])
            + _tokens_for_panel(chart_boxes[1], "NSE:NIFTYBANK-INDEX 5m RSI", ["52400.0", "52200.0", "52000.0"], ["09:30", "10:00"])
            + _tokens_for_panel(chart_boxes[2], "NIFTY 24DEC 24500 CE 1m VWAP", ["160.0", "140.0", "120.0"], ["09:30", "09:45"])
            + _tokens_for_panel(chart_boxes[3], "NIFTY 24DEC 24500 PE 1m OI", ["130.0", "110.0", "90.0"], ["09:30", "09:45"])
            + [
                {"text": "Open", "left": 24, "top": 672, "width": 36, "height": 12, "conf": 0.96},
                {"text": "Positions", "left": 64, "top": 672, "width": 62, "height": 12, "conf": 0.96},
                {"text": "NIFTY", "left": 24, "top": 700, "width": 44, "height": 12, "conf": 0.95},
                {"text": "24500", "left": 74, "top": 700, "width": 42, "height": 12, "conf": 0.95},
                {"text": "CE", "left": 120, "top": 700, "width": 20, "height": 12, "conf": 0.95},
                {"text": "BUY", "left": 150, "top": 700, "width": 28, "height": 12, "conf": 0.95},
                {"text": "Qty", "left": 190, "top": 700, "width": 24, "height": 12, "conf": 0.95},
                {"text": "75", "left": 220, "top": 700, "width": 20, "height": 12, "conf": 0.95},
                {"text": "Avg", "left": 250, "top": 700, "width": 28, "height": 12, "conf": 0.95},
                {"text": "140.0", "left": 284, "top": 700, "width": 38, "height": 12, "conf": 0.95},
                {"text": "LTP", "left": 330, "top": 700, "width": 26, "height": 12, "conf": 0.95},
                {"text": "152.0", "left": 362, "top": 700, "width": 38, "height": 12, "conf": 0.95},
                {"text": "SL", "left": 410, "top": 700, "width": 18, "height": 12, "conf": 0.95},
                {"text": "130.0", "left": 434, "top": 700, "width": 38, "height": 12, "conf": 0.95},
                {"text": "P&L", "left": 482, "top": 700, "width": 26, "height": 12, "conf": 0.95},
                {"text": "+900.0", "left": 514, "top": 700, "width": 44, "height": 12, "conf": 0.95},
                {"text": "NIFTY", "left": 24, "top": 728, "width": 44, "height": 12, "conf": 0.95},
                {"text": "24600", "left": 74, "top": 728, "width": 42, "height": 12, "conf": 0.95},
                {"text": "PE", "left": 120, "top": 728, "width": 20, "height": 12, "conf": 0.95},
                {"text": "Pending", "left": 150, "top": 728, "width": 56, "height": 12, "conf": 0.95},
                {"text": "Qty", "left": 212, "top": 728, "width": 24, "height": 12, "conf": 0.95},
                {"text": "50", "left": 242, "top": 728, "width": 20, "height": 12, "conf": 0.95},
                {"text": "NSE:NIFTYBANK-INDEX", "left": 24, "top": 756, "width": 135, "height": 12, "conf": 0.95},
                {"text": "Closed", "left": 168, "top": 756, "width": 48, "height": 12, "conf": 0.95},
                {"text": "Qty", "left": 224, "top": 756, "width": 24, "height": 12, "conf": 0.95},
                {"text": "0", "left": 254, "top": 756, "width": 12, "height": 12, "conf": 0.95},
            ]
        )

        with TemporaryDirectory() as tmp:
            tctx = TradingContextEngine(session_db_path=Path(tmp) / "p13_sess.sqlite3")
            res = tctx.observe_screen_frame(buf.getvalue(), enforce_privacy=False, ocr_input=toks, observed_at=OPEN + 40)
            self.assertEqual(len(res["panels"]), 4)
            self.assertEqual(len(res["trading_panels"]), 1)
            self.assertEqual({p["identity"]["instrument_type"] for p in res["panels"]}, {"index", "call_option", "put_option"})

            # Open position row recorded as ENTRY_PENDING_VERIFICATION (visual_observed, NOT broker_verified);
            # pending order and closed row must NOT open positions.
            opens = tctx.positions.open_positions()
            self.assertEqual(len(opens), 1)
            self.assertEqual(opens[0].instrument, "NIFTY 24500 CE")
            self.assertEqual(opens[0].status, PositionState.ENTRY_PENDING_VERIFICATION.value)
            self.assertEqual(opens[0].data_source, "visual_observed")
            self.assertEqual(opens[0].current_stop_loss, 130.0)
            self.assertAlmostEqual(opens[0].unrealized_pnl, 900.0)

            # User confirms verbally -> upgrades to ENTRY_REPORTED ("mixed" / "visual_and_reported")
            tctx.observe_conversation("Maine trade le liya", timestamp=OPEN + 50)
            opens = tctx.positions.open_positions()
            self.assertEqual(len(opens), 1)
            self.assertEqual(opens[0].status, PositionState.ENTRY_REPORTED.value)
            self.assertEqual(opens[0].data_source, "mixed")
            self.assertEqual(opens[0].verification_confidence, "visual_and_reported")

            # 2. Validate SierraLive voice lifecycle fast-path + post-turn response validation guard
            aw = Awareness()
            logs: list[str] = []
            dummy = SimpleNamespace(
                _trading_context=tctx,
                _awareness=aw,
                _asst_name="Sierra",
                _session_log=[],
                _last_out_logged="",
                _learning_voice_busy=False,
                _learning_typed_request="",
                _interrupted=False,
                _turn_done_event=None,
                _confirmation_after_playback=None,
                _last_user_speech=0.0,
                _turn_tool_results=[],
                _tool_results_lock=__import__("threading").Lock(),
                _visemes=SimpleNamespace(feed_text=lambda _t: None, reset=lambda: None),
                _market_speech=asyncio.Queue(),
                audio_in_queue=asyncio.Queue(),
                ui=SimpleNamespace(muted=False, write_log=logs.append, show_content=lambda *_a: None),
                _observe_trading_message=lambda txt: SierraLive._observe_trading_message(dummy, txt),
                _observe_awareness_message=lambda *_a: None,
                _input_blocked_by_secure_desktop=lambda: False,
                _shutdown_if_requested=lambda _t: False,
                _sleep_if_requested=lambda _t: False,
                _is_clear_trading_lifecycle_turn=SierraLive._is_clear_trading_lifecycle_turn,
                _validate_and_fix_trading_reply=lambda r: SierraLive._validate_and_fix_trading_reply(dummy, r),
            )
            self.assertTrue(SierraLive._is_clear_trading_lifecycle_turn("Maine SL trail kiya", {"event_detected": True, "event": {"event_type": "STOP_LOSS_TRAILED"}, "reply": "ok"}))
            self.assertFalse(SierraLive._is_clear_trading_lifecycle_turn("Maine trade le liya, should I hold?", {"event_detected": True, "event": {"event_type": "ENTRY_REPORTED"}, "reply": "ok"}))

            fixed, changed, viols = SierraLive._validate_and_fix_trading_reply(dummy, "Have you entered the trade yet?")
            self.assertTrue(changed)
            self.assertEqual(viols[0]["code"], "redundant_entry_question")
            self.assertIn("open", fixed.casefold())
            self.assertIn("nifty 24500 ce", fixed.casefold())

            # Simulate live Gemini audio turn: user says "Maine SL trail kiya" -> deterministic fast-path suppresses wrong model audio
            class _FakeSession:
                def __init__(self, responses):
                    self._responses = responses
                    self._ran = False
                async def receive(self):
                    if self._ran:
                        raise RuntimeError("done")
                    self._ran = True
                    for item in self._responses:
                        yield item

            responses = [
                SimpleNamespace(
                    session_resumption_update=None, go_away=None, tool_call=None, data=b"\x01\x02" * 4800,
                    server_content=SimpleNamespace(
                        input_transcription=SimpleNamespace(text="Maine SL trail kiya", finished=True),
                        output_transcription=SimpleNamespace(text="Great, your trade is closed and profit is secured!"),
                        turn_complete=False, interrupted=False,
                    ),
                ),
                SimpleNamespace(
                    session_resumption_update=None, go_away=None, tool_call=None, data=None,
                    server_content=SimpleNamespace(
                        input_transcription=None, output_transcription=None,
                        turn_complete=True, interrupted=False,
                    ),
                ),
            ]
            dummy.session = _FakeSession(responses)

            async def _run_recv():
                try:
                    await SierraLive._receive_audio(dummy)
                except RuntimeError as err:
                    if str(err) != "done":
                        raise

            with patch.object(sierra_main.local_data, "record_live"), patch.object(sierra_main.learning, "observe"):
                asyncio.run(_run_recv())
                self.assertTrue(dummy.audio_in_queue.empty())
                self.assertFalse(dummy._market_speech.empty())
                spoken = dummy._market_speech.get_nowait()
                self.assertIn("position abhi open hai", spoken.casefold())
                self.assertTrue(tctx.positions.open_positions()[0].is_open)

                # Free-form streamed Gemini Live turn with wrong output -> post-turn validator enqueues corrective fallback
                freeform_responses = [
                    SimpleNamespace(
                        session_resumption_update=None, go_away=None, tool_call=None, data=b"\x01\x02" * 2400,
                        server_content=SimpleNamespace(
                            input_transcription=SimpleNamespace(text="Abhi position kaisi chal rahi hai?", finished=True),
                            output_transcription=SimpleNamespace(text="Have you entered the trade yet?"),
                            turn_complete=False, interrupted=False,
                        ),
                    ),
                    SimpleNamespace(
                        session_resumption_update=None, go_away=None, tool_call=None, data=None,
                        server_content=SimpleNamespace(
                            input_transcription=None, output_transcription=None,
                            turn_complete=True, interrupted=False,
                        ),
                    ),
                ]
                dummy.session = _FakeSession(freeform_responses)
                asyncio.run(_run_recv())
                self.assertTrue(dummy.audio_in_queue.empty())
                self.assertFalse(dummy._market_speech.empty())
                corr_spoken = dummy._market_speech.get_nowait()
                self.assertIn("reported open position", corr_spoken.casefold())

    def test_phase14_fast_vs_deep_visual_path_candle_movement_and_db_batching(self):
        clock = [100.0]
        with (
            TemporaryDirectory() as tmp,
            patch("core.trading_session_memory.time.monotonic", side_effect=lambda: clock[0]),
            patch("core.trading_visual._run_local_ocr", return_value=([], "OCR unavailable")),
        ):
            db_path = Path(tmp) / "p14_fast.sqlite3"
            tctx = TradingContextEngine(session_db_path=db_path)
            boxes = [(10, 10, 630, 350), (650, 10, 1270, 350), (10, 365, 630, 705), (650, 365, 1270, 705)]
            base_img = Image.new("RGB", (1280, 720), (20, 22, 26))
            d0 = ImageDraw.Draw(base_img)
            for b in boxes:
                _draw_panel(d0, b, candles=10, border=True)
            b0 = BytesIO(); base_img.save(b0, format="PNG")
            png0 = b0.getvalue()

            toks = (
                _tokens_for_panel(boxes[0], "NSE:NIFTY50-INDEX 5m", ["24600.0", "24550.0", "24500.0"], ["09:30", "10:00"])
                + _tokens_for_panel(boxes[1], "NSE:NIFTYBANK-INDEX 5m", ["52400.0", "52200.0", "52000.0"], ["09:30", "10:00"])
                + _tokens_for_panel(boxes[2], "NIFTY 24500 CE 1m", ["160.0", "140.0", "120.0"], ["09:30", "09:45"])
                + _tokens_for_panel(boxes[3], "NIFTY 24500 PE 1m", ["130.0", "110.0", "90.0"], ["09:30", "09:45"])
            )

            # Frame 0: deep OCR segmentation populates ChartRegistry & tracker cache
            clock[0] = 100.0
            r0 = tctx.observe_screen_frame(png0, enforce_privacy=False, ocr_input=toks, observed_at=OPEN + 10)
            self.assertEqual(r0["processing_mode"], "deep_ocr_segmentation")
            self.assertEqual(len(r0["panels"]), 4)

            # Frame 1 (5s later): identical frame -> unchanged fast return without OCR or SQLite rewrite
            mtime_before = db_path.stat().st_mtime_ns
            clock[0] = 105.0
            r1 = tctx.observe_screen_frame(png0, enforce_privacy=False, observed_at=OPEN + 15)
            self.assertEqual(r1["processing_mode"], "unchanged")
            self.assertFalse(r1["frame_changed"])
            self.assertEqual(db_path.stat().st_mtime_ns, mtime_before)

            # Frame 2 (10s later): draw green bullish progression on rightmost candle zone of upper-left chart
            moved_img = base_img.copy()
            dm = ImageDraw.Draw(moved_img)
            dm.rectangle((430, 100, 495, 250), fill=(14, 210, 105))
            bm = BytesIO(); moved_img.save(bm, format="PNG")
            clock[0] = 110.0
            r2 = tctx.observe_screen_frame(bm.getvalue(), enforce_privacy=False, observed_at=OPEN + 20)
            self.assertEqual(r2["processing_mode"], "fast_cached")
            self.assertTrue(r2["frame_changed"])
            mv = r2["chart_movements"].get("NSE:NIFTY50-INDEX") or {}
            self.assertGreater(mv.get("candle_activity", 0.0), 0.5)
            self.assertEqual(mv.get("bias"), "bullish_progression")
            # Cached non-critical tick within 15s did not hammer SQLite disk write
            self.assertEqual(db_path.stat().st_mtime_ns, mtime_before)

            # Trading event (critical) DOES persist immediately!
            clock[0] = 112.0
            tctx.observe_conversation("Maine trade le liya NIFTY 24500 CE @ 140", timestamp=OPEN + 22)
            self.assertEqual(len(tctx.positions.open_positions()), 1)

            # Periodic identity revalidation triggers after >=45s -> deep path runs cleanly
            clock[0] = 165.0
            with patch("core.trading_visual.inspect_chart_screen", wraps=__import__("core.trading_visual", fromlist=["inspect_chart_screen"]).inspect_chart_screen) as spy:
                r3 = tctx.observe_screen_frame(bm.getvalue(), enforce_privacy=False, observed_at=OPEN + 75)
                self.assertEqual(r3["processing_mode"], "deep_ocr_segmentation")
                self.assertEqual(spy.call_count, 1)

            stats = tctx.visual_stats()
            self.assertEqual(stats["frames_total"], 4)
            self.assertEqual(stats["unchanged_cycles"], 1)
            self.assertEqual(stats["fast_cycles"], 1)
            self.assertEqual(stats["deep_ocr_cycles"], 2)

    def test_phase14_fixed_5s_capture_decoupled_from_slow_ocr_and_zero_stall_flush(self):
        import asyncio
        import time as _t_mod
        from types import SimpleNamespace
        from core.awareness import Awareness
        import main as sierra_main
        from main import SierraLive
        import main as sierra_main

        img = _make_grid_image([(20, 20, 1240, 680)])
        screen_access.set_from_dashboard(True)
        ticket = screen_access.ticket()
        capture_times: list[float] = []
        sent_to_live: list[dict] = []
        slow_ocr_started = __import__("threading").Event()
        release_slow_ocr = __import__("threading").Event()

        def fake_capture(gen):
            capture_times.append(_t_mod.monotonic())
            return img, "image/png"

        with TemporaryDirectory() as tmp:
            tctx = TradingContextEngine(session_db_path=Path(tmp) / "p14_loop.sqlite3")
            aw = Awareness()

            def slow_observe(image_bytes, gen, *, force_deep=False):
                slow_ocr_started.set()
                release_slow_ocr.wait(timeout=1.5)
                return {"panels": [], "processing_mode": "deep_ocr_segmentation", "notices": []}

            async def fake_send_client_content(**kwargs):
                sent_to_live.append(kwargs)

            dummy = SimpleNamespace(
                ui=SimpleNamespace(
                    telegram_private_visible=lambda: False,
                    write_log=lambda *_a: None,
                    notify_local=lambda *_a: None,
                ),
                session=SimpleNamespace(send_client_content=fake_send_client_content),
                _awake=True,
                _screen_watch_enabled=True,
                _trading_context=tctx,
                _awareness=aw,
                out_queue=asyncio.Queue(maxsize=200),
                _visual_queue=asyncio.Queue(maxsize=1),
                _pending_vision=(img, "image/png", "Nifty kaisa lag raha hai?", "screen", ticket),
                _vision_busy=True,
                _screen_send_tasks={},
                _screen_watch_last_error="",
                _last_captured_screen=None,
                _visual_stats={"captured": 0, "dropped": 0, "lag_events": 0, "last_capture_at": 0.0, "last_interval_s": 0.0},
                _input_blocked_by_secure_desktop=lambda: False,
                _observe_trading_screen=slow_observe,
                _trading_prompt_context=lambda: SierraLive._trading_prompt_context(dummy),
                _enqueue_visual_frame=lambda b, g, force_deep=False: SierraLive._enqueue_visual_frame(dummy, b, g, force_deep=force_deep),
                _drop_revoked_screens=lambda: SierraLive._drop_revoked_screens(dummy),
                _send_approved_screen=lambda g, s, **kw: SierraLive._send_approved_screen(dummy, g, s, **kw),
            )

            async def _exercise():
                with patch.object(sierra_main, "_capture_screen", side_effect=fake_capture), \
                     patch.object(sierra_main, "SCREEN_WATCH_INTERVAL", 0.05):
                    watch_task = asyncio.create_task(SierraLive._run_screen_watch(dummy))
                    worker_task = asyncio.create_task(SierraLive._run_visual_worker(dummy))
                    try:
                        # Let screen watch fire multiple captures even while slow OCR holds worker thread!
                        await asyncio.sleep(0.28)
                        # User asks visual question right while slow OCR is mid-flight -> flush MUST NOT wait for OCR!
                        t_flush0 = _t_mod.perf_counter()
                        flushed = await SierraLive._flush_pending_vision(dummy)
                        flush_ms = (_t_mod.perf_counter() - t_flush0) * 1000
                        self.assertTrue(flushed)
                        self.assertLess(flush_ms, 80.0)
                        self.assertGreaterEqual(dummy._visual_stats["captured"], 4)
                        self.assertGreaterEqual(dummy._visual_stats["dropped"], 1)
                        self.assertLessEqual(dummy._visual_queue.qsize(), 1)
                    finally:
                        release_slow_ocr.set()
                        watch_task.cancel()
                        worker_task.cancel()
                        await asyncio.gather(watch_task, worker_task, return_exceptions=True)

                # Verify permission revocation clears queued screens & invalidates cache cleanly
                screen_access.set_from_dashboard(False)
                SierraLive._drop_revoked_screens(dummy)
                self.assertIsNone(dummy._last_captured_screen)
                self.assertTrue(dummy._visual_queue.empty())

            asyncio.run(_exercise())


if __name__ == "__main__":
    unittest.main()
