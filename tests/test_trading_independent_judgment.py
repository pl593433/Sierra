"""Comprehensive tests for Independent Trading Judgment, Trade Suggestions, 10D Awareness & Safety."""

from __future__ import annotations

import asyncio
from copy import deepcopy
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from PyQt6.QtWidgets import QApplication

from actions import trading_context as tc_tool
from actions import trading_intelligence as ti_tool
from core import financial_policy, trading_monitor as monitor
from core.trading_behavioral_awareness import TradingAwarenessEvaluator
from core.trading_context_engine import TradingContextEngine, TradingSessionObserver
from core.trading_dashboard import render
from core.trading_judgment import evaluate_trading_decision, parse_trading_thesis
from core.trading_response_guard import validate_trading_response
from core.trading_suggestions import (
    TradeSuggestionEngine,
    classify_asset_class,
    compute_quantitative_validation,
    generate_trade_suggestion,
)
from memory.config_manager import COGNITIVE_PREFERENCE_DEFAULTS


def _make_bars(count: int = 40, *, start_price: float = 24000.0, step: float = 5.0, base_ts: int = 1_760_000_000) -> list[list[float]]:
    bars: list[list[float]] = []
    price = start_price
    for i in range(count):
        o = price
        c = price + step
        hi = max(o, c) + 4.0
        lo = min(o, c) - 4.0
        bars.append([base_ts + i * 300, round(o, 2), round(hi, 2), round(lo, 2), round(c, 2), 1000.0 + i * 25.0])
        price = c
    return bars


def _bearish_analysis(instrument: str = "NIFTY 50", timeframe: str = "5m") -> dict:
    return {
        "instrument": instrument,
        "timeframe": timeframe,
        "numerical_available": True,
        "data_freshness": "recent completed bars",
        "closed_candle": {
            "timestamp": 1_760_010_000,
            "ohlcv": {"open": 24120.0, "high": 24130.0, "low": 24040.0, "close": 24050.0, "volume": 1800.0},
        },
        "historical_context": {
            "regime": {"trend": "down", "volatility": "normal"},
            "support_20": 24020.0,
            "resistance_20": 24200.0,
        },
        "market_structure": {"bias": "bearish_lh_ll"},
        "breakout_status": {
            "confirmed_breakout": None,
            "intrabar_breakout": None,
            "false_breakout": True,
            "false_breakdown": False,
        },
        "setup": {"setup_status": "no_setup"},
        "volatility": {"atr_14": 45.0},
        "volume_analysis": {"relative_volume": 1.1},
        "indicators": {"rsi_14": 39.0},
    }


def _bullish_confirmed_analysis(instrument: str = "NIFTY 50", timeframe: str = "5m") -> dict:
    return {
        "instrument": instrument,
        "timeframe": timeframe,
        "numerical_available": True,
        "data_freshness": "recent completed bars",
        "closed_candle": {
            "timestamp": 1_760_010_300,
            "ohlcv": {"open": 24180.0, "high": 24260.0, "low": 24175.0, "close": 24250.0, "volume": 3200.0},
        },
        "historical_context": {
            "regime": {"trend": "up", "volatility": "normal"},
            "support_20": 24170.0,
            "resistance_20": 24220.0,
        },
        "market_structure": {"bias": "bullish_hh_hl"},
        "breakout_status": {
            "confirmed_breakout": "breakout",
            "intrabar_breakout": None,
            "false_breakout": False,
            "false_breakdown": False,
        },
        "setup": {"setup_status": "confirmed_setup"},
        "volatility": {"atr_14": 40.0},
        "volume_analysis": {"relative_volume": 1.8},
        "indicators": {"rsi_14": 64.0},
    }


class TestIndependentJudgment(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "sug.sqlite3"
        self.engine = TradeSuggestionEngine(db_path=self.db_path)

    def tearDown(self):
        self._tmp.cleanup()

    def test_challenges_overconfident_incorrect_user_assumption(self):
        ctx = {
            "language": "hinglish",
            "overall_freshness": "recent completed bars",
            "analyses": {"NIFTY 50": _bearish_analysis("NIFTY 50")},
            "cross_chart": {},
            "positions": [],
            "recent_events": [],
            "charts": [],
        }
        res = evaluate_trading_decision(
            "NIFTY pakka upar jayega 100% sure shot buy kar lun @ 24050 sl 24000 target 24080?",
            ctx,
            suggestion_engine=self.engine,
            now=1_760_010_010,
        )
        self.assertIn(res["verdict"], {"AVOID TRADE", "HIGH RISK"})
        self.assertEqual(res["agreement_with_user"], "disagree")
        self.assertTrue(res["challenged_assumptions"])
        self.assertIn("bullish", res["competing_hypotheses"])
        self.assertIn("bearish", res["competing_hypotheses"])
        self.assertIn("neutral", res["competing_hypotheses"])
        self.assertIn("agree nahi karti", res["response"].lower())

    def test_validates_sound_user_thesis_calmly_when_evidence_supports(self):
        ctx = {
            "language": "english",
            "overall_freshness": "recent completed bars",
            "analyses": {"NIFTY 50": _bullish_confirmed_analysis("NIFTY 50")},
            "cross_chart": {"alignment": "bullish_aligned", "observations": ["Index & call aligned"]},
            "positions": [],
            "recent_events": [],
            "charts": [],
        }
        res = evaluate_trading_decision(
            {"instrument": "NIFTY 50", "direction": "long", "entry_price": 24250.0, "stop_loss": 24180.0, "target": 24420.0},
            ctx,
            risk_limits={"account_equity": 100000.0, "max_position_risk_pct": 2.0, "min_rr": 1.5},
            suggestion_engine=self.engine,
            now=1_760_010_310,
        )
        self.assertEqual(res["verdict"], "VALID SETUP")
        self.assertEqual(res["agreement_with_user"], "agree")
        self.assertNotIn("guaranteed", res["response"].split("No setup")[0].lower())
        self.assertIn("No setup is guaranteed", res["response"])

    def test_premature_intrabar_breakout_returns_wait_for_confirmation(self):
        ana = _bullish_confirmed_analysis("NIFTY 50")
        ana["breakout_status"] = {"confirmed_breakout": None, "intrabar_breakout": "breakout", "false_breakout": False}
        ana["setup"] = {"setup_status": "developing_setup"}
        ctx = {"overall_freshness": "recent completed bars", "analyses": {"NIFTY 50": ana}, "cross_chart": {}}
        res = evaluate_trading_decision(
            {"instrument": "NIFTY 50", "direction": "long", "entry_price": 24250.0, "stop_loss": 24180.0, "target": 24420.0},
            ctx,
            now=1_760_010_320,
        )
        self.assertEqual(res["verdict"], "WAIT FOR CONFIRMATION")
        self.assertEqual(res["agreement_with_user"], "disagree")

    def test_revises_conclusion_on_new_evidence_and_user_correction(self):
        prior = {}
        ctx_bad = {"overall_freshness": "recent completed bars", "analyses": {"NIFTY 50": _bearish_analysis()}, "cross_chart": {}}
        first = evaluate_trading_decision(
            {"instrument": "NIFTY 50", "direction": "long", "entry_price": 24050.0, "stop_loss": 24000.0, "target": 24200.0},
            ctx_bad,
            prior_verdicts=prior,
            now=1_760_010_000,
        )
        self.assertIn(first["verdict"], {"AVOID TRADE", "HIGH RISK"})

        ctx_good = {"overall_freshness": "recent completed bars", "analyses": {"NIFTY 50": _bullish_confirmed_analysis()}, "cross_chart": {}}
        second = evaluate_trading_decision(
            {"instrument": "NIFTY 50", "direction": "long", "entry_price": 24250.0, "stop_loss": 24180.0, "target": 24420.0},
            ctx_good,
            prior_verdicts=prior,
            now=1_760_010_500,
        )
        self.assertTrue(second["conclusion_revised"])
        self.assertIn("Updated conclusion", second["revision_note"] or "")

        third = evaluate_trading_decision(
            "You were right earlier, my mistake galat tha — NIFTY @ 24250 sl 24180 target 24420?",
            ctx_good,
            prior_verdicts=prior,
            now=1_760_010_600,
        )
        self.assertTrue(third["conclusion_revised"])

    def test_does_not_substitute_index_bars_for_option_contract(self):
        ctx = {
            "overall_freshness": "recent completed bars",
            "analyses": {"NIFTY 50": _bullish_confirmed_analysis("NIFTY 50")},
            "cross_chart": {},
        }
        res = evaluate_trading_decision(
            "NIFTY 24000 CE buy karun?",
            ctx,
            now=1_760_010_400,
        )
        self.assertEqual(res["verdict"], "INSUFFICIENT DATA")
        self.assertTrue(res["no_trade_valid"])


class TestSuggestionsQuantAndLifecycle(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "lifecycle.sqlite3"
        self.engine = TradeSuggestionEngine(db_path=self.db_path)

    def tearDown(self):
        self._tmp.cleanup()

    def test_asset_classification_covers_multi_asset_classes(self):
        self.assertEqual(classify_asset_class("NSE:RELIANCE-EQ"), "equity")
        self.assertIn("option", classify_asset_class("NIFTY 24000 CE"))
        self.assertEqual(classify_asset_class("FOREX:EURUSD"), "forex")
        self.assertEqual(classify_asset_class("MCX:GOLD"), "commodity")
        self.assertEqual(classify_asset_class("BINANCE:BTCUSDT"), "crypto")

    def test_stale_or_disconnected_data_returns_insufficient_data_without_forcing(self):
        sug = generate_trade_suggestion(
            instrument="NIFTY 50",
            analysis=_bullish_confirmed_analysis(),
            data_freshness="disconnected",
            now=1_760_010_500,
        )
        self.assertEqual(sug["verdict"], "INSUFFICIENT DATA")
        self.assertTrue(sug["no_trade_valid"])
        self.assertTrue(sug["read_only"])
        self.assertFalse(sug["broker_action_taken"])

    def test_strategy_no_trade_condition_honored_without_mutating_strategy(self):
        strat = {
            "name": "Morning Breakout",
            "side": "long",
            "stop": 24170.0,
            "target": 24380.0,
            "eligible_regimes": ["up/normal"],
            "conditions": [{"field": "close", "op": ">", "value": 24220.0, "required": True}],
            "no_trade": [{"field": "rsi_14", "op": ">", "value": 60.0}],
            "invalidation": [{"field": "close", "op": "<", "value": 24170.0}],
        }
        snapshot = deepcopy(strat)
        sug = generate_trade_suggestion(
            instrument="NIFTY 50",
            analysis=_bullish_confirmed_analysis(),
            strategy=strat,
            data_freshness="recent completed bars",
            now=1_760_010_600,
        )
        self.assertEqual(strat, snapshot)
        self.assertIn(sug["verdict"], {"AVOID TRADE", "WAIT FOR CONFIRMATION"})

    def test_risk_limits_not_invented_and_quant_sample_gating_enforced(self):
        sug = generate_trade_suggestion(
            instrument="NIFTY 50",
            analysis=_bullish_confirmed_analysis(),
            data_freshness="recent completed bars",
            risk_limits=None,
            now=1_760_010_650,
        )
        self.assertEqual(sug["position_sizing"]["status"], "risk_limits_not_configured")
        self.assertEqual(sug["probability_estimate"]["status"], "PROBABILITY_UNAVAILABLE")

        small_trades = [{"pnl": 100.0, "return_dec": 0.01, "probability": 0.6} for _ in range(12)]
        q_small = compute_quantitative_validation(historical_trades=small_trades, regime_label="up/normal", rr=2.0)
        self.assertEqual(q_small["status"], "PROBABILITY_UNAVAILABLE")

        adequate_trades = [
            {"pnl": 200.0 if i % 3 != 0 else -100.0, "return_dec": 0.02 if i % 3 != 0 else -0.01, "probability": 0.65}
            for i in range(36)
        ]
        q_ok = compute_quantitative_validation(historical_trades=adequate_trades, regime_label="up/normal", rr=2.0, cost_bps=5.0)
        self.assertEqual(q_ok["status"], "ESTIMATED")
        self.assertEqual(q_ok["sample_size"], 36)
        self.assertIsNotNone(q_ok["uncertainty_95"])
        self.assertIsNotNone(q_ok["brier_score"])
        self.assertIsNotNone(q_ok["log_loss"])
        self.assertIn("drawdown_distribution", q_ok)

    def test_walk_forward_integration_and_9_stage_lifecycle_with_process_vs_outcome(self):
        bars = _make_bars(120, step=3.0)
        wf_q = compute_quantitative_validation(bars=bars, library_strategy_id="ema_pullback", regime_label="up/normal")
        self.assertIn(wf_q["status"], {"ESTIMATED", "PROBABILITY_UNAVAILABLE"})

        sug = generate_trade_suggestion(
            instrument="RELIANCE",
            analysis=_bullish_confirmed_analysis("RELIANCE"),
            quant={"status": "ESTIMATED", "probability": 0.62, "sample_size": 40, "uncertainty_95": [0.46, 0.76], "expected_value_r": 0.85},
            data_freshness="recent completed bars",
            now=1_760_011_000,
        )
        sug["verdict"] = "VALID SETUP"
        self.engine.record_suggestion(sug, now=1_760_011_000)

        with self.assertRaises(ValueError):
            self.engine.advance_stage(sug["suggestion_id"], "ACTIVE_MONITORING", user_confirmed_entry=False, broker_verified_entry=False)

        self.engine.advance_stage(sug["suggestion_id"], "ACTIVE_MONITORING", user_confirmed_entry=True, now=1_760_011_060)
        resolved = self.engine.resolve_post_trade(sug["suggestion_id"], realized_pnl=-450.0, stop_hit=True, followed_plan=True, now=1_760_011_300)
        self.assertEqual(resolved["lifecycle_stage"], "VERIFIED_LEARNING")
        self.assertEqual(resolved["decision_quality"], "valid_process_loss")

        flawed = {**sug, "suggestion_id": "sug_flawed_win", "verdict": "AVOID TRADE"}
        self.engine.record_suggestion(flawed, now=1_760_012_000)
        res_flawed = self.engine.resolve_post_trade("sug_flawed_win", realized_pnl=500.0, target_hit=True, followed_plan=True, now=1_760_012_300)
        self.assertEqual(res_flawed["decision_quality"], "flawed_process_win")

        cal = self.engine.forecast_calibration_summary()
        self.assertEqual(cal["resolved_forecasts"], 2)
        self.assertIsNotNone(cal["brier_score"])


class TestBehavioralAndSituationalAwareness(unittest.TestCase):
    def test_detects_fomo_revenge_overtrading_and_sl_widening_as_tentative_only(self):
        ev = TradingAwarenessEvaluator()
        ts = 1_760_015_000
        ctx = {
            "recent_events": [
                {"event_type": "ENTRY_REPORTED", "timestamp": ts - 600},
                {"event_type": "ENTRY_REPORTED", "timestamp": ts - 450},
                {"event_type": "ENTRY_REPORTED", "timestamp": ts - 300},
                {"event_type": "ENTRY_REPORTED", "timestamp": ts - 30},
            ],
            "positions": [
                {"instrument": "BANKNIFTY", "status": "POSITION_CLOSED", "realized_pnl": -1200.0, "last_update_ts": ts - 120, "is_open": False},
                {"instrument": "NIFTY", "status": "POSITION_OPEN", "is_open": True, "direction": "long", "entry_price": 24100.0,
                 "current_stop_loss": 23980.0, "sl_history": [{"action": "STOP_LOSS_MODIFIED", "from": 24050.0, "to": 23980.0}]},
            ],
            "analyses": {"NIFTY 50": _bearish_analysis()},
            "charts": [],
        }
        aw = ev.assess_all(
            user_text="FOMO ho raha hai, loss recover karna hai jaldi, double down bina sl buy karun?",
            proposal={"instrument": "NIFTY 50", "direction": "long", "entry_price": 24050.0, "stop_loss": 24000.0, "target": 24070.0, "quantity": 100},
            context=ctx,
            risk_limits={"account_equity": 100000.0, "max_position_risk_pct": 1.0, "min_rr": 1.5},
            now=ts,
        )
        patterns = {c["pattern"] for c in aw["behavioral"]["cues"]}
        self.assertTrue({"fomo", "revenge_trading", "overtrading", "loss_aversion", "unplanned_sl_modification"}.issubset(patterns))
        for cue in aw["behavioral"]["cues"]:
            self.assertTrue(cue["tentative_observation"])
            self.assertFalse(cue["clinical_diagnosis"])
        self.assertTrue(aw["risk"]["risk_breach"])

    def test_observer_deduplicates_alerts_and_respects_proactive_toggle(self):
        obs = TradingSessionObserver(cooldown_seconds=120)
        ctx = {
            "overall_freshness": "disconnected",
            "contradictions": [],
            "analyses": {},
            "awareness_10d": {
                "market": {"instrument": "NIFTY 50"},
                "risk": {"risk_breach": False, "warnings": ["Low R:R"]},
                "behavioral": {"enabled": True, "cues": [{"pattern": "fomo", "severity": "moderate", "observed_evidence": "Chasing", "trading_consequence": "Wide stop"}]},
                "proactive": {"enabled": False},
            },
        }
        first = obs.observe(ctx, now=1_760_020_000)
        kinds_first = {n.kind for n in first}
        self.assertNotIn("behavioral_fomo", kinds_first)
        self.assertIn("feed_disconnected", kinds_first)
        # Repeat immediately -> suppressed by state tracking & cooldown
        second = obs.observe(ctx, now=1_760_020_010)
        self.assertEqual(second, [])


class TestGuardDashboardUIAndSafety(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = QApplication.instance() or QApplication([])

    def test_response_guard_rejects_sycophantic_unverified_agreement(self):
        ctx = {
            "overall_freshness": "recent completed bars",
            "charts": [],
            "positions": [],
            "recent_events": [],
            "latest_judgment": {"instrument": "NIFTY 50", "verdict": "AVOID TRADE", "agreement_with_user": "disagree"},
        }
        bad_reply = "Bilkul sahi call hai Sir, 100% confirm trade hai aur pakka profit hoga."
        val = validate_trading_response(bad_reply, ctx)
        self.assertFalse(val["valid"])
        codes = {v["code"] for v in val["violations"]}
        self.assertIn("sycophantic_unjustified_agreement", codes)
        self.assertIn("AVOID TRADE", val["safe_fallback_response"])

    def test_trading_context_tool_operations_are_strictly_read_only(self):
        with tempfile.TemporaryDirectory() as td:
            eng = TradingContextEngine(
                session_db_path=Path(td) / "sess.sqlite3",
                suggestions_db_path=Path(td) / "sugs.sqlite3",
            )
            eng.observe_market_data(bars_by_instrument={("NIFTY 50", "5m"): _make_bars(40, step=-3.0)})
            tc_tool.set_trading_context_engine(eng)
            try:
                eval_res = tc_tool.run({"operation": "evaluate_decision", "text": "NIFTY pakka buy kar lun?"})
                self.assertTrue(eval_res["read_only"])
                self.assertFalse(eval_res["broker_action_taken"])
                self.assertEqual(eval_res["agreement_with_user"], "disagree")

                sug_res = tc_tool.run({"operation": "suggest_trades"})
                self.assertTrue(sug_res["read_only"])
                self.assertFalse(sug_res["broker_action_taken"])
                self.assertTrue(sug_res["no_trade_valid"])

                lc = tc_tool.run({"operation": "lifecycle_status"})
                self.assertTrue(lc["read_only"])

                sc = tc_tool.run({"operation": "forecast_scorecard"})
                self.assertTrue(sc["read_only"])
            finally:
                tc_tool.set_trading_context_engine(None)

    def test_dashboard_renders_new_sections_and_ui_toggles_preserve_unrelated_panels(self):
        with tempfile.TemporaryDirectory() as td:
            eng = TradingContextEngine(
                session_db_path=Path(td) / "sess.sqlite3",
                suggestions_db_path=Path(td) / "sugs.sqlite3",
            )
            eng.observe_market_data(bars_by_instrument={("NIFTY 50", "5m"): _make_bars(40, step=-3.0)})
            eng.evaluate_decision("NIFTY buy karun?")
            ctx = eng.build_fused_context(check_broker=False)
            text = render(None, {**monitor.DEFAULTS, "enabled": False}, context=ctx, preferences=dict(COGNITIVE_PREFERENCE_DEFAULTS))
            for heading in (
                "Independent Verdict",
                "Active Setup Monitoring",
                "Risk Warnings & Awareness",
                "Suggestion History",
                "Forecast Validation History",
                "Data freshness",
            ):
                self.assertIn(heading, text)

        from ui import CustomizeOverlay, MainWindow

        saved_store = dict(COGNITIVE_PREFERENCE_DEFAULTS)
        with patch("memory.config_manager.get_cognitive_preferences", side_effect=lambda: dict(saved_store)), \
             patch("memory.config_manager.save_cognitive_preferences", side_effect=lambda p: saved_store.update(p)):
            ov = CustomizeOverlay(assistant_name="SIERRA", voice="Aoede", voice_style="warm")
            self.assertIn("trading_suggestions_enabled", ov._cog_cbs)
            self.assertIn("trading_awareness_enabled", ov._cog_cbs)
            self.assertIn("trading_proactive_alerts_enabled", ov._cog_cbs)
            self.assertIn("trading_behavioral_awareness_enabled", ov._cog_cbs)

            win = MainWindow("face.png")
            win._show_content("Briefing", "Hello")
            self.assertTrue(win._trading_toggle_bar.isHidden())
            win._show_content("Trading Intelligence", text)
            self.assertFalse(win._trading_toggle_bar.isHidden())
            win._trading_panel_cbs["trading_proactive_alerts_enabled"].click()
            self.assertFalse(saved_store["trading_proactive_alerts_enabled"])
            win._show_content("Awareness", "Ok")
            self.assertTrue(win._trading_toggle_bar.isHidden())
            win.close()

    def test_proactive_alert_toggle_and_execution_denials_enforced(self):
        from main import SierraLive

        ui = Mock(muted=False)
        owner = Mock(
            ui=ui, _awake=True, _is_speaking=False, _market_speech_playing=False,
            _tts_player=Mock(is_playing=False), _last_user_speech=0, _market_speech_idle=asyncio.Event(),
            _awareness=Mock(trading_delivery_allowed=True, proactive_voice=True),
        )
        prefs = {
            **COGNITIVE_PREFERENCE_DEFAULTS,
            "focus_mode": False,
            "quiet_hours_enabled": False,
            "trading_proactive_alerts_enabled": False,
        }
        with patch("main.get_cognitive_preferences", return_value=prefs):
            asyncio.run(SierraLive._deliver_trading_intelligence(owner, {**monitor.DEFAULTS}, {"kind": "setup", "message": "Test"}))
        ui.notify_local.assert_not_called()

        for blocked in ("place_order", "modify_order", "cancel_order", "close_position", "transfer_funds"):
            msg = financial_policy.denial(blocked, {"symbol": "NIFTY 50", "quantity": 50})
            self.assertIsNotNone(msg)
            self.assertIn("read-only", msg.lower())
        self.assertIsNotNone(financial_policy.denial("browser_control", {"url": "https://kite.zerodha.com/orders"}))
        self.assertIsNone(financial_policy.denial("trading_context", {"operation": "suggest_trades"}))
        self.assertIn("trading_context", financial_policy._READ_TOOLS)
        self.assertIn("trading_intelligence", financial_policy._READ_TOOLS)

    def test_main_offline_thesis_and_reply_validation_against_judgment(self):
        from main import SierraLive

        with tempfile.TemporaryDirectory() as td:
            eng = TradingContextEngine(
                session_db_path=Path(td) / "sess.sqlite3",
                suggestions_db_path=Path(td) / "sugs.sqlite3",
            )
            eng.observe_market_data(bars_by_instrument={("NIFTY 50", "5m"): _make_bars(40, step=-3.0)})
            dummy = Mock(_trading_context=eng, _awareness=Mock())
            res = SierraLive._observe_trading_message(dummy, "NIFTY pakka buy kar lun?")
            self.assertTrue(res["decision_evaluated"])
            self.assertEqual(res["judgment"]["agreement_with_user"], "disagree")

            fixed, changed, viols = SierraLive._validate_and_fix_trading_reply(
                dummy, "Bilkul confirm hai, le lo Sir, pakka profit hoga."
            )
            self.assertTrue(changed)
            self.assertEqual(viols[0]["code"], "sycophantic_unjustified_agreement")
            self.assertIn("AVOID TRADE", fixed)


if __name__ == "__main__":
    unittest.main()
