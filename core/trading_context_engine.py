"""Central Trading Context Fusion Engine, 15-Dimension Trading Awareness, and Continuous Observation.

Connects Multi-Chart Visual Intelligence, Independent Chart Analysis,
Live Position Awareness, Trading Event Intelligence, Active Trading Session
Memory, Cross-Chart Intelligence, Quantitative/Probability Integration, and
Response Validation without replacing or mutating existing subsystems.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
import re
import threading
import time
from typing import Any

from core.screen_privacy import ScreenCaptureBlocked, access as screen_access
from core.trading_alerts import IST
from core.trading_behavioral_awareness import TradingAwarenessEvaluator
from core.trading_chart_analysis import analyze_instrument_chart, multi_timeframe_summary
from core.trading_cross_chart import analyze_cross_charts
from core.trading_events import EventProcessor, parse_trading_event
from core.trading_judgment import evaluate_trading_decision, parse_trading_thesis
from core.trading_positions import BrokerPositionProvider, PositionManager, PositionState
from core.trading_response_guard import (
    compose_event_reply,
    compute_contextual_probabilities,
    validate_trading_response,
)
from core.trading_session_memory import TradingSessionMemory
from core.trading_suggestions import TradeSuggestionEngine, generate_trade_suggestion
from core.trading_visual import (
    ChartRegistry,
    FastVisualTracker,
    fast_inspect_or_deep,
    inspect_chart_screen,
    normalize_instrument_text,
)

_EMOTIONAL_CUES: dict[str, re.Pattern[str]] = {
    "hesitation": re.compile(r"\b(?:hesitat\w*|unsure|confused|doubt|darr|dar lag|samajh nahi|kya karun)\b", re.I),
    "frustration": re.compile(r"\b(?:frustrat\w*|annoyed|irritat\w*|pareshan|bakwas|phir se loss|bar bar)\b", re.I),
    "fomo": re.compile(r"\b(?:fomo|chhoot|miss ho ja|missing out|jaldi le lun|jump in now|bhag gaya)\b", re.I),
    "impulsive": re.compile(r"\b(?:revenge|all[- ]in|double down|recover loss|abhi turant|without sl|bina sl)\b", re.I),
}


@dataclass(frozen=True)
class ObservationNotice:
    key: str
    priority: int
    kind: str
    message: str
    instrument: str | None
    observed_at: int


class TradingSessionObserver:
    """Adaptive, deduplicated, cooldown-bounded continuous trading observer."""

    def __init__(self, cooldown_seconds: int = 120) -> None:
        self.cooldown_seconds = max(10, int(cooldown_seconds))
        self._last_sent: dict[str, int] = {}
        self._prev_state: dict[str, Any] = {}

    def observe(self, context: dict[str, Any], *, now: int | None = None) -> list[ObservationNotice]:
        ts = int(time.time()) if now is None else int(now)
        candidates: list[ObservationNotice] = []

        # 1. Contradictions & Data feed disconnection / staleness
        for c in context.get("contradictions") or []:
            key = f"contradiction:{c.get('kind')}:{c.get('instrument') or 'global'}"
            candidates.append(ObservationNotice(key, 95, "contradiction", c["detail"], c.get("instrument"), ts))

        freshness = context.get("overall_freshness", "unknown")
        prev_fresh = self._prev_state.get("overall_freshness")
        if freshness in {"disconnected", "stale"} and prev_fresh != freshness:
            candidates.append(ObservationNotice(
                f"feed:{freshness}", 90, f"feed_{freshness}",
                f"Market data feed status changed to {freshness}; observations are degraded.", None, ts,
            ))
        elif freshness == "recent completed bars" and prev_fresh in {"disconnected", "stale"}:
            candidates.append(ObservationNotice(
                "feed:reconnected", 70, "feed_reconnected",
                "Market data feed reconnected with fresh completed bars.", None, ts,
            ))

        # 2. Position SL / target proximity & state transitions
        for alert in context.get("position_price_alerts") or []:
            key = f"pos:{alert['position_id']}:{alert['kind']}"
            inst = alert.get("instrument")
            kind = alert["kind"]
            if "stop_loss" in kind:
                msg = f"{inst}: price {alert['price']:g} near/at stop-loss {alert['stop_loss']:g}."
                prio = 92
            else:
                msg = f"{inst}: price {alert['price']:g} near/at target {alert['target']:g}."
                prio = 82
            candidates.append(ObservationNotice(key, prio, kind, msg, inst, ts))

        # 3. Chart symbol/structure/breakout/setup transitions
        for ev in context.get("chart_registry_events") or []:
            if ev.get("event") in {"chart_symbol_changed", "chart_added"}:
                key = f"chart:{ev.get('chart_id')}:{ev.get('event')}:{ev.get('to') or ev.get('instrument')}"
                msg = (
                    f"Chart {ev.get('chart_id')} switched from {ev.get('from')} to {ev.get('to')}."
                    if ev.get("event") == "chart_symbol_changed"
                    else f"New chart detected: {ev.get('instrument') or 'unidentified'} ({ev.get('location')})."
                )
                candidates.append(ObservationNotice(key, 65, ev["event"], msg, ev.get("to") or ev.get("instrument"), ts))

        for inst, ana in (context.get("analyses") or {}).items():
            setup = (ana.get("setup") or {}).get("setup_status")
            prev_setup = self._prev_state.get("setups", {}).get(inst)
            if setup and setup != prev_setup and setup in {"confirmed_setup", "invalidated_setup", "developing_setup"}:
                candidates.append(ObservationNotice(
                    f"setup:{inst}:{setup}", 78 if setup != "developing_setup" else 60,
                    setup, f"{inst} ({ana.get('timeframe')}): {setup.replace('_', ' ')}.", inst, ts,
                ))
            bo = (ana.get("breakout_status") or {}).get("confirmed_breakout")
            prev_bo = self._prev_state.get("breakouts", {}).get(inst)
            if bo and bo != prev_bo:
                candidates.append(ObservationNotice(
                    f"breakout:{inst}:{bo}", 76, "breakout_confirmed",
                    f"{inst} ({ana.get('timeframe')}): {bo.replace('_', ' ')}.", inst, ts,
                ))
            bias = (ana.get("market_structure") or {}).get("bias")
            prev_bias = self._prev_state.get("biases", {}).get(inst)
            if bias and prev_bias and bias != prev_bias and bias != "insufficient_swings":
                candidates.append(ObservationNotice(
                    f"structure:{inst}:{bias}", 62, "structure_change",
                    f"{inst}: market structure shifted from {prev_bias} to {bias}.", inst, ts,
                ))

        # 4. 10D Risk-limit breaches, tentative behavioral cues & judgment revisions
        aw10 = context.get("awareness_10d") or {}
        proactive_enabled = bool((aw10.get("proactive") or {}).get("enabled", True))
        risk_info = aw10.get("risk") or {}
        inst_hint = (aw10.get("market") or {}).get("instrument")
        if risk_info.get("risk_breach"):
            for warn in risk_info.get("warnings") or []:
                candidates.append(ObservationNotice(
                    f"risk_breach:{inst_hint or 'global'}:{warn[:48]}",
                    96,
                    "risk_limit_breach",
                    f"Risk limit breach: {warn}",
                    inst_hint,
                    ts,
                ))
        elif proactive_enabled:
            for warn in risk_info.get("warnings") or []:
                candidates.append(ObservationNotice(
                    f"risk_warn:{inst_hint or 'global'}:{warn[:48]}",
                    80,
                    "risk_warning",
                    warn,
                    inst_hint,
                    ts,
                ))

        beh_info = aw10.get("behavioral") or {}
        if proactive_enabled and beh_info.get("enabled", True):
            for cue in beh_info.get("cues") or []:
                pat = cue.get("pattern") or "cue"
                sev = cue.get("severity") or "medium"
                obs_msg = cue.get("observed_evidence") or cue.get("trading_consequence") or ""
                if obs_msg:
                    candidates.append(ObservationNotice(
                        f"behavior:{pat}",
                        79 if sev == "high" else 68,
                        f"behavioral_{pat}",
                        f"Tentative behavioral note ({pat}): {obs_msg}",
                        inst_hint,
                        ts,
                    ))

        latest_j = context.get("latest_judgment") or {}
        rev_msg = latest_j.get("revision_note") or latest_j.get("revision_reason")
        if latest_j.get("conclusion_revised") and rev_msg:
            candidates.append(ObservationNotice(
                f"judgment_rev:{latest_j.get('instrument')}:{latest_j.get('verdict')}",
                84,
                "judgment_revised",
                f"{latest_j.get('instrument')}: {rev_msg}",
                latest_j.get("instrument"),
                ts,
            ))

        self._prev_state = {
            "overall_freshness": freshness,
            "setups": {k: (v.get("setup") or {}).get("setup_status") for k, v in (context.get("analyses") or {}).items()},
            "breakouts": {k: (v.get("breakout_status") or {}).get("confirmed_breakout") for k, v in (context.get("analyses") or {}).items()},
            "biases": {k: (v.get("market_structure") or {}).get("bias") for k, v in (context.get("analyses") or {}).items()},
        }

        emitted: list[ObservationNotice] = []
        for notice in sorted(candidates, key=lambda n: n.priority, reverse=True):
            last = self._last_sent.get(notice.key)
            if last is not None and ts - last < self.cooldown_seconds:
                continue
            self._last_sent[notice.key] = ts
            emitted.append(notice)
        return emitted[:4]


class TradingContextEngine:
    """Central situational awareness, fusion, and context engine for Sierra."""

    def __init__(
        self,
        *,
        session_db_path: Path | str | None = None,
        suggestions_db_path: Path | str | None = None,
        broker_provider: BrokerPositionProvider | None = None,
        cooldown_seconds: int = 120,
    ) -> None:
        self._lock = threading.RLock()
        self.memory = TradingSessionMemory(db_path=session_db_path)
        self.charts = ChartRegistry()
        self.positions = PositionManager(broker_provider=broker_provider)
        self.events = EventProcessor()
        self.observer = TradingSessionObserver(cooldown_seconds=cooldown_seconds)
        self.awareness_eval = TradingAwarenessEvaluator()
        sug_path = Path(suggestions_db_path) if suggestions_db_path is not None else (self.memory.db_path.parent / "trading_suggestions.sqlite3")
        self.suggestions = TradeSuggestionEngine(db_path=sug_path)
        self._prior_verdicts: dict[str, dict[str, Any]] = {}
        self._latest_judgment: dict[str, Any] | None = None
        self._configured_risk_limits: dict[str, Any] = {}
        self._visual_tracker = FastVisualTracker()
        self._last_screen_obs: dict[str, Any] | None = None
        self._last_chart_events: list[dict[str, Any]] = []
        self._last_market_report: dict[str, Any] | None = None
        self._extra_bars: dict[tuple[str, str], list[list[float]]] = {}
        self._extra_quotes: dict[str, dict[str, Any]] = {}
        self._extra_chains: dict[str, dict[str, Any]] = {}
        self._recent_emotion_cues: list[dict[str, Any]] = []
        self._last_context: dict[str, Any] | None = None
        self._prompt_cache: str | None = None
        self._chart_movements: dict[str, dict[str, Any]] = {}
        self._visual_stats: dict[str, Any] = {
            "frames_total": 0,
            "deep_ocr_cycles": 0,
            "region_ocr_cycles": 0,
            "fast_cycles": 0,
            "unchanged_cycles": 0,
            "last_frame_ms": 0.0,
        }
        self._language = "hinglish"
        self.restore_session()

    def restore_session(self, *, now: int | None = None) -> dict[str, Any]:
        with self._lock:
            self._last_context = None
            self._prompt_cache = None
            state = self.memory.load_or_restore(now=now)
            self.charts.load_snapshot(state.get("chart_registry") or [])
            self.positions.load_snapshot(state.get("positions") or [])
            if self.memory.restored_from_restart:
                self.positions.mark_all_unverified_on_restart()
                self.memory.update_positions(self.positions.dump_snapshot(), observed_at=now)
            self.events.load_snapshot((state.get("user_actions") or []) + (state.get("verified_events") or []))
            return state

    def persist(self, *, now: int | None = None, force: bool = True) -> bool:
        with self._lock:
            self.memory.update_charts(self.charts.dump_snapshot(), observed_at=now)
            self.memory.update_positions(self.positions.dump_snapshot(), observed_at=now)
            return self.memory.save(now=now, force=force)

    def invalidate_visual_cache(self) -> None:
        """Clear transient visual frame caches immediately when screen access is revoked."""
        with self._lock:
            self._visual_tracker.invalidate()
            self._last_screen_obs = None
            self._prompt_cache = None

    def visual_stats(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._visual_stats)

    def _detect_language(self, text: str) -> None:
        low = text.casefold()
        if any("\u0900" <= ch <= "\u097f" for ch in text):
            self._language = "hindi"
        elif any(w in low for w in ("maine", "kar diya", "hai", "kya", "ho gaya", "abhi", "mein", "wala", "nikal")):
            self._language = "hinglish"
        elif text.strip():
            self._language = "english"

    def _detect_emotional_cues(self, text: str, ts: int) -> None:
        cues = [name for name, pat in _EMOTIONAL_CUES.items() if pat.search(text)]
        if cues:
            self._recent_emotion_cues.append({
                "at": ts,
                "cues": cues,
                "confidence": "tentative",
                "note": "Conversational wording cue only; never a certainty claim.",
            })
            self._recent_emotion_cues = self._recent_emotion_cues[-10:]

    def observe_conversation(self, text: str, *, timestamp: int | None = None) -> dict[str, Any]:
        """Interpret conversational message, update position/session state, and return structured action result."""
        ts = int(time.time()) if timestamp is None else int(timestamp)
        raw = str(text or "").strip()
        if not raw:
            return {"event_detected": False}
        with self._lock:
            self._last_context = None
            self._prompt_cache = None
        self._detect_language(raw)
        self._detect_emotional_cues(raw, ts)
        self.memory.record_conversation_ref("user", raw, observed_at=ts)

        # Check if user explicitly referred to a chart location/instrument when giving an update
        chart_ref = self.charts.resolve_reference(raw)
        parsed = parse_trading_event(raw, timestamp=ts, source="user_reported")
        if parsed is None:
            thesis = parse_trading_thesis(raw)
            judgment = None
            if thesis.get("is_trading_judgment_query") and (
                self._extra_bars or self._last_market_report or self.charts.all_charts(visible_only=True) or self.positions.open_positions()
            ):
                judgment = self.evaluate_decision(raw, now=ts)
            self.persist(now=ts)
            return {
                "event_detected": False,
                "chart_reference": chart_ref if chart_ref.get("matched") else None,
                "decision_evaluated": judgment is not None,
                "judgment": judgment,
            }

        # Enrich unspecified instrument from resolved chart reference ONLY if unambiguous!
        if parsed.get("instrument") == "UNSPECIFIED" and chart_ref.get("matched") and chart_ref.get("chart"):
            ch = chart_ref["chart"]
            if ch.get("instrument"):
                parsed["instrument"] = ch["instrument"]
                parsed["canonical_key"] = ch.get("canonical_key")
                parsed["symbol"] = ch.get("symbol")
                parsed["instrument_type"] = ch.get("instrument_type")
                parsed["underlying"] = ch.get("underlying")
                parsed["option_type"] = ch.get("option_type") or parsed.get("option_type")
                parsed["strike_price"] = ch.get("strike_price")
                parsed["instrument_hint"] = ch["instrument"]

        # If user said 'Call liya hai' / 'Put mein position hai', resolve strike from matching chart if unique!
        if parsed.get("canonical_key") is None and parsed.get("option_type"):
            role = "call option" if parsed["option_type"] == "CE" else "put option"
            opt_ref = self.charts.resolve_reference(role)
            if opt_ref.get("matched") and opt_ref.get("chart"):
                ch = opt_ref["chart"]
                if ch.get("instrument"):
                    parsed["instrument"] = ch["instrument"]
                    parsed["canonical_key"] = ch.get("canonical_key")
                    parsed["symbol"] = ch.get("symbol")
                    parsed["underlying"] = ch.get("underlying")
                    parsed["strike_price"] = ch.get("strike_price")
                    parsed["instrument_hint"] = ch["instrument"]

        ingest_res = self.events.ingest(parsed)
        if not ingest_res["accepted"]:
            if ingest_res.get("contradiction"):
                self.memory.record_warning("out_of_order_event", ingest_res["contradiction"], observed_at=ts)
            self.persist(now=ts)
            return {
                "event_detected": True,
                "accepted": False,
                "duplicate": ingest_res["duplicate"],
                "out_of_order": ingest_res["out_of_order"],
                "contradiction": ingest_res.get("contradiction"),
                "event": parsed,
            }

        event = ingest_res["event"]
        if event["event_type"] == "CHART_CORRECTION":
            self._apply_chart_correction(event, raw, ts)
            self.memory.record_correction(raw, observed_at=ts)
            self.memory.record_event(event, verified=False)
            self.persist(now=ts)
            return {
                "event_detected": True,
                "accepted": True,
                "event": event,
                "reply": compose_event_reply({"event": event}, language=self._language),
            }

        pos_res = self.positions.apply_event(event)
        if pos_res.get("position"):
            self.charts.link_position(pos_res["position"]["canonical_key"], pos_res["position"]["position_id"])
            self.memory.record_instrument(pos_res["position"]["instrument"], {"source": "position_event"}, observed_at=ts)
        self.memory.record_event(event, verified=False)
        self.persist(now=ts)
        return {
            "event_detected": True,
            "accepted": True,
            "event": event,
            **pos_res,
            "reply": compose_event_reply({"event": event, **pos_res}, language=self._language),
        }

    def observe_screen_frame(
        self,
        image_bytes: bytes,
        *,
        ticket: int | None = None,
        enforce_privacy: bool = True,
        ocr_input: Any = None,
        run_ocr: Any = None,
        app_metadata: dict[str, Any] | None = None,
        observed_at: int | None = None,
        fast_path: bool = True,
        force_deep: bool = False,
    ) -> dict[str, Any]:
        """Inspect screen frame safely (no disk persistence of screenshots) and update chart registry.

        Uses fast incremental frame/region diffing when chart layout and headers are unchanged,
        falling back to full deep OCR + segmentation only on changes or periodic revalidation.
        """
        if enforce_privacy:
            screen_access.require(ticket)
        started = time.perf_counter()
        ts = int(time.time()) if observed_at is None else int(observed_at)
        with self._lock:
            quotes = self._collected_quotes()
            if fast_path:
                screen_res = fast_inspect_or_deep(
                    image_bytes,
                    self.charts,
                    self._visual_tracker,
                    ticket=ticket if enforce_privacy else None,
                    ocr_input=ocr_input,
                    run_ocr=run_ocr,
                    app_metadata=app_metadata,
                    market_quotes=quotes,
                    observed_at=ts,
                    force_deep=force_deep,
                )
                reg_update = screen_res["registry"]
            else:
                screen_res = inspect_chart_screen(
                    image_bytes,
                    ticket=ticket if enforce_privacy else None,
                    ocr_input=ocr_input,
                    run_ocr=run_ocr,
                    app_metadata=app_metadata,
                    market_quotes=quotes,
                )
                reg_update = self.charts.update_from_observation(screen_res, observed_at=ts)
                screen_res["processing_mode"] = "deep_ocr_segmentation"
                screen_res["frame_changed"] = True
                screen_res["chart_movements"] = {}

            mode = screen_res.get("processing_mode", "deep_ocr_segmentation")
            self._visual_stats["frames_total"] += 1
            if mode == "deep_ocr_segmentation":
                self._visual_stats["deep_ocr_cycles"] += 1
            elif mode in {"region_revalidated", "fast_panel_region_ocr"}:
                self._visual_stats["region_ocr_cycles"] += 1
            elif mode == "fast_cached":
                self._visual_stats["fast_cycles"] += 1
            elif mode == "unchanged":
                self._visual_stats["unchanged_cycles"] += 1

            self._chart_movements = dict(screen_res.get("chart_movements") or {})
            self._last_screen_obs = screen_res
            self._last_chart_events = reg_update.get("events") or []

            critical_change = bool(self._last_chart_events) or mode == "deep_ocr_segmentation"
            if screen_res.get("trading_panels") and mode != "unchanged":
                vis_res = self.positions.observe_visual_markers(screen_res["trading_panels"], observed_at=ts)
                if vis_res.get("updated_position_ids") or vis_res.get("contradictions"):
                    critical_change = True
                for item in vis_res.get("contradictions") or []:
                    self.memory.record_warning("visual_position_contradiction", item["detail"], observed_at=ts)

            for ch in reg_update.get("charts") or []:
                if ch.get("instrument") and ch.get("identity_status") not in {"unknown", "ambiguous"}:
                    if mode != "unchanged":
                        self.memory.record_instrument(ch["instrument"], {"symbol": ch.get("symbol"), "type": ch.get("instrument_type")}, observed_at=ts)
                    for pos in self.positions.open_positions():
                        if pos.canonical_key == ch.get("canonical_key") or pos.symbol == ch.get("symbol") or pos.instrument == ch.get("instrument"):
                            self.charts.link_position(pos.canonical_key, pos.position_id)
                            ch["associated_position_id"] = pos.position_id

            if screen_res.get("frame_changed") or mode == "deep_ocr_segmentation":
                self._last_context = None
                self._prompt_cache = None
                self.memory.add_provenance_item(
                    "screen_observed",
                    f"Segmented {len(reg_update.get('charts', []))} chart(s); layout={screen_res.get('layout')}; mode={mode}",
                    source_ts=ts,
                )
            self._visual_stats["last_frame_ms"] = round((time.perf_counter() - started) * 1000, 2)
            self.persist(now=ts, force=critical_change)
            return {**screen_res, "registry": reg_update}

    def observe_market_data(
        self,
        *,
        report: dict[str, Any] | None = None,
        bars_by_instrument: dict[tuple[str, str], list[list[float]]] | None = None,
        quotes: dict[str, dict[str, Any]] | None = None,
        option_chains: dict[str, dict[str, Any]] | None = None,
        observed_at: int | None = None,
    ) -> dict[str, Any]:
        """Ingest FYERS market reports, bars, quotes, and option chains (read-only)."""
        with self._lock:
            self._last_context = None
            self._prompt_cache = None
            ts = int(time.time()) if observed_at is None else int(observed_at)
        if report is not None:
            self._last_market_report = report
            self.memory.add_provenance_item(
                "market_data",
                f"{report.get('symbol')} {report.get('timeframe')} · {report.get('quality')}",
                source_ts=int(report.get("observed") or ts),
            )
            if report.get("strategies"):
                self.memory.state["current_strategy"] = report["strategies"][0].get("name")
                self.memory.state["setup_conditions"] = {
                    s["name"]: s.get("state") for s in report["strategies"]
                }
        if bars_by_instrument:
            for (inst, tf), rows in bars_by_instrument.items():
                self._extra_bars[(inst, tf)] = list(rows)
        if quotes:
            self._extra_quotes.update(quotes)
        if option_chains:
            self._extra_chains.update(option_chains)

        # Update mark-to-market on open positions
        price_alerts: list[dict[str, Any]] = []
        for sym, q in self._collected_quotes().items():
            price = q.get("price")
            if price is not None:
                price_alerts.extend(self.positions.update_market_price(sym, price, observed_at=ts))
        self.persist(now=ts)
        return {"price_alerts": price_alerts}

    def _collected_quotes(self) -> dict[str, dict[str, Any]]:
        merged = dict(self._extra_quotes)
        if self._last_market_report:
            aux_quotes = ((self._last_market_report.get("auxiliary") or {}).get("quotes") or {})
            for sym, q in aux_quotes.items():
                merged.setdefault(sym, q)
        return merged

    def _collected_chains(self) -> dict[str, dict[str, Any]]:
        merged = dict(self._extra_chains)
        if self._last_market_report:
            chain = (self._last_market_report.get("auxiliary") or {}).get("option_chain")
            if chain:
                merged.setdefault(self._last_market_report.get("symbol", "primary"), chain)
        return merged

    @staticmethod
    def _load_trading_prefs(preferences: dict[str, Any] | None = None) -> dict[str, Any]:
        if preferences is not None:
            return dict(preferences)
        try:
            from memory.config_manager import get_cognitive_preferences
            return dict(get_cognitive_preferences() or {})
        except Exception:
            return {}

    def build_fused_context(
        self,
        *,
        now: int | None = None,
        check_broker: bool = True,
        db: Any | None = None,
        preferences: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Thread-safe wrapper fusing charts, market data, positions, events, strategy, cross-chart, and awareness."""
        with self._lock:
            return self._build_fused_context_unlocked(now=now, check_broker=check_broker, db=db, preferences=preferences)

    def _build_fused_context_unlocked(
        self,
        *,
        now: int | None = None,
        check_broker: bool = True,
        db: Any | None = None,
        preferences: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        ts = int(time.time()) if now is None else int(now)
        broker_sync = self.positions.reconcile_broker_positions() if check_broker else {
            "broker_available": False, "contradictions": [],
        }

        charts = [c.to_dict() for c in self.charts.all_charts(visible_only=True)]
        quotes = self._collected_quotes()
        chains = self._collected_chains()

        # Update MTM on open positions from latest collected quotes
        position_price_alerts: list[dict[str, Any]] = []
        for sym, q in quotes.items():
            if q.get("price") is not None:
                position_price_alerts.extend(self.positions.update_market_price(sym, q["price"], observed_at=ts))

        # Per-instrument independent chart analysis
        analyses: dict[str, dict[str, Any]] = {}
        bars_by_inst_tf: dict[str, dict[str, dict[str, Any]]] = {}

        # 1. From primary trading_monitor report
        if self._last_market_report and self._last_market_report.get("symbol"):
            rep = self._last_market_report
            sym = rep["symbol"]
            tf = rep.get("timeframe", "5m")
            ana = {
                "instrument": sym,
                "timeframe": tf,
                "data_freshness": rep.get("quality", "unknown"),
                "numerical_available": bool((rep.get("chart") or {}).get("facts")),
                "closed_candle": {
                    "status": "closed_candle",
                    "timestamp": rep.get("candle"),
                    "ohlcv": {k: (rep.get("chart") or {}).get("facts", {}).get(k) for k in ("open", "high", "low", "close", "volume")},
                    "pattern": (rep.get("chart") or {}).get("pattern"),
                },
                "historical_context": {
                    "support_20": (rep.get("chart") or {}).get("facts", {}).get("support"),
                    "resistance_20": (rep.get("chart") or {}).get("facts", {}).get("resistance"),
                    "regime": (rep.get("chart") or {}).get("regime"),
                },
                "volatility": {
                    "atr_14": (rep.get("chart") or {}).get("facts", {}).get("atr"),
                },
                "volume_analysis": {
                    "relative_volume": (rep.get("chart") or {}).get("facts", {}).get("relative_volume"),
                },
                "indicators": {
                    k: (rep.get("chart") or {}).get("facts", {}).get(k)
                    for k in ("ema", "sma", "rsi", "adx", "macd", "macd_signal")
                    if (rep.get("chart") or {}).get("facts", {}).get(k) is not None
                },
                "market_structure": (rep.get("chart") or {}).get("structure"),
                "breakout_status": {
                    "confirmed_breakout": "breakout" if "breakout" in ((rep.get("chart") or {}).get("events") or []) else (
                        "breakdown" if "breakdown" in ((rep.get("chart") or {}).get("events") or []) else None
                    ),
                    "intrabar_breakout": None,
                    "false_breakout": any("upside" in e and ("rejection" in e or "failed" in e) for e in ((rep.get("chart") or {}).get("events") or [])),
                    "false_breakdown": any("downside" in e and ("rejection" in e or "failed" in e) for e in ((rep.get("chart") or {}).get("events") or [])),
                },
                "setup": {
                    "setup_status": (
                        "confirmed_setup" if any(s.get("state") == "strategy confirmed" for s in rep.get("strategies", []))
                        else "developing_setup" if any(s.get("state") in {"developing setup", "potential setup"} for s in rep.get("strategies", []))
                        else "no_setup"
                    )
                },
            }
            analyses[sym] = ana
            bars_by_inst_tf.setdefault(sym, {})[tf] = ana

        # 2. From supplied multi-instrument bars + matching visual panels
        panels_by_inst = {}
        if self._last_screen_obs:
            for ch, pnl in zip(charts, self._last_screen_obs.get("panels") or []):
                if ch.get("instrument"):
                    panels_by_inst[ch["instrument"]] = pnl

        for (inst, tf), rows in self._extra_bars.items():
            ana = analyze_instrument_chart(
                inst,
                timeframe=tf,
                closed_bars=rows,
                visual_panel=panels_by_inst.get(inst),
                data_freshness="recent completed bars" if rows else "unavailable",
            )
            analyses[inst] = ana
            bars_by_inst_tf.setdefault(inst, {})[tf] = ana
            self.memory.record_analysis(inst, {"timeframe": tf, "setup": (ana.get("setup") or {}).get("setup_status")}, observed_at=ts)

        # Ensure every identified visual chart without OHLCV bars still has a visual-only entry (no invented OHLC!)
        for ch in charts:
            inst = ch.get("instrument")
            if inst and ch.get("identity_status") not in {"unknown", "ambiguous"} and inst not in analyses:
                analyses[inst] = analyze_instrument_chart(
                    inst,
                    timeframe=ch.get("timeframe") or "unknown",
                    closed_bars=None,
                    visual_panel=panels_by_inst.get(inst),
                    data_freshness="visual_only_no_market_bars",
                )

        mtf = {inst: multi_timeframe_summary(tf_map) for inst, tf_map in bars_by_inst_tf.items() if len(tf_map) >= 2}
        cross_chart = analyze_cross_charts(charts=charts, analyses=analyses, quotes=quotes, option_chains=chains)

        # Contradictions & Uncertainties (never silently merged!)
        contradictions: list[dict[str, Any]] = []
        uncertainties: list[str] = []

        for c in broker_sync.get("contradictions") or []:
            contradictions.append({"kind": "position_mismatch", "instrument": c.get("instrument"), "detail": c["detail"]})
        for ch in charts:
            if ch.get("identity_status") in {"unknown", "ambiguous"}:
                uncertainties.append(
                    f"Chart {ch.get('chart_id')} at {ch.get('spatial_location')} has {ch.get('identity_status')} identity."
                )
            if ch.get("partially_obscured"):
                uncertainties.append(f"Chart {ch.get('chart_id')} ({ch.get('instrument') or 'unknown'}) is partially obscured.")
            # Price discrepancy between OCR displayed price and verified quote
            q = quotes.get(ch.get("symbol") or "") or quotes.get(ch.get("instrument") or "")
            if q and q.get("price") is not None and ch.get("last_observed_price") is not None:
                diff = abs(float(q["price"]) - float(ch["last_observed_price"]))
                if diff > max(1.0, float(q["price"]) * 0.02):
                    contradictions.append({
                        "kind": "price_discrepancy",
                        "instrument": ch.get("instrument"),
                        "detail": f"Screen displayed price {ch['last_observed_price']} differs from market quote {q['price']}.",
                    })
        for pos in self.positions.open_positions():
            if pos.needs_verification:
                uncertainties.append(f"{pos.instrument} position requires fresh verification after restart/gap.")
            if pos.data_source != "broker_verified":
                uncertainties.append(f"{pos.instrument} is tracked as user-reported ({pos.status}); broker status unavailable.")

        self.memory.set_uncertainties(uncertainties)

        overall_freshness = "unknown"
        if self._last_market_report:
            overall_freshness = self._last_market_report.get("quality", "unknown")
        elif self._extra_bars:
            overall_freshness = "recent completed bars"
        elif charts:
            overall_freshness = "visual_only"

        # Quant & probability check for active position or primary watch
        open_pos = self.positions.open_positions()
        primary_pos = open_pos[0] if open_pos else None
        probs = compute_contextual_probabilities(
            db=db,
            watch=(self._last_market_report or {}).get("watch"),
            timeframe=(self._last_market_report or {}).get("timeframe", "5m"),
            observed_ts=ts,
            bar_age=(self._last_market_report or {}).get("bar_age_seconds"),
            entry_price=primary_pos.average_entry_price if primary_pos else None,
            stop_loss=primary_pos.current_stop_loss if primary_pos else None,
            target=primary_pos.target if primary_pos else None,
            direction=primary_pos.direction if primary_pos else "long",
        )

        context: dict[str, Any] = {
            "observed_at": ts,
            "session_date": self.memory.state.get("session_date"),
            "language": self._language,
            "screen_sharing_active": screen_access.ticket() is not None,
            "overall_freshness": overall_freshness,
            "charts": charts,
            "chart_registry_events": list(self._last_chart_events),
            "positions": self.positions.dump_snapshot(),
            "open_positions_count": len(open_pos),
            "recent_events": self.events.recent(12),
            "analyses": analyses,
            "multi_timeframe": mtf,
            "cross_chart": cross_chart,
            "probabilities": probs,
            "contradictions": contradictions,
            "uncertainties": uncertainties,
            "position_price_alerts": position_price_alerts,
            "broker_sync": broker_sync,
            "provenance": self.memory.state.get("provenance"),
            "chart_movements": dict(self._chart_movements),
        }
        prefs = self._load_trading_prefs(preferences)
        report_strats = list((self._last_market_report or {}).get("strategies") or [])
        awareness_10d = self.awareness_eval.assess_all(
            context=context,
            strategy_results=report_strats,
            risk_limits=self._configured_risk_limits or None,
            preferences=prefs,
            now=ts,
        )
        context["awareness_10d"] = awareness_10d
        # Merge newly detected contradictions from 10D evaluator without duplicating
        existing_details = {c.get("detail") for c in contradictions}
        for c in awareness_10d.get("contradictions") or []:
            if c.get("detail") not in existing_details:
                contradictions.append({"kind": c.get("type", "contradiction"), "instrument": None, "detail": c["detail"]})
                existing_details.add(c.get("detail"))

        active_suggestions: list[dict[str, Any]] = []
        if prefs.get("trading_suggestions_enabled", True):
            for sym_k, ana_v in list(analyses.items())[:4]:
                if ana_v.get("numerical_available"):
                    sug = generate_trade_suggestion(
                        instrument=sym_k,
                        timeframe=ana_v.get("timeframe", "5m"),
                        analysis=ana_v,
                        awareness=awareness_10d,
                        quant=probs,
                        data_freshness=ana_v.get("data_freshness", overall_freshness),
                        risk_limits=self._configured_risk_limits or None,
                        now=ts,
                    )
                    active_suggestions.append(sug)
        context["active_suggestions"] = active_suggestions
        context["latest_judgment"] = self._latest_judgment
        context["suggestion_history"] = self.suggestions.recent_suggestions(limit=6)
        context["forecast_calibration"] = self.suggestions.forecast_calibration_summary()
        context["awareness"] = self.awareness_snapshot(context, now=ts)
        self._last_context = context
        return context

    def evaluate_decision(
        self,
        proposal_or_text: str | dict[str, Any],
        *,
        strategy: dict[str, Any] | None = None,
        risk_limits: dict[str, Any] | None = None,
        historical_trades: list[dict[str, Any]] | None = None,
        preferences: dict[str, Any] | None = None,
        now: int | None = None,
    ) -> dict[str, Any]:
        """Run independent non-sycophantic evaluation on a user proposal or trading opinion."""
        with self._lock:
            ctx = self._last_context or self.build_fused_context(check_broker=False, now=now)
            eff_limits = risk_limits if risk_limits is not None else (self._configured_risk_limits or None)
            res = evaluate_trading_decision(
                proposal_or_text,
                ctx,
                strategy=strategy,
                risk_limits=eff_limits,
                evaluator=self.awareness_eval,
                suggestion_engine=self.suggestions,
                prior_verdicts=self._prior_verdicts,
                historical_trades=historical_trades,
                language=self._language,
                preferences=preferences,
                now=now,
            )
            self._latest_judgment = res
            self._last_context = None
            self._prompt_cache = None
            if res.get("contradictions"):
                self.memory.record_warning("decision_contradiction", res["contradictions"][0]["detail"], observed_at=now)
            self.persist(now=now, force=True)
            return res

    def awareness_snapshot(self, context: dict[str, Any], *, now: int | None = None) -> dict[str, Any]:
        """15-dimension trading situational awareness snapshot (Phase 8)."""
        ts = int(time.time()) if now is None else int(now)
        dt = datetime.fromtimestamp(ts, IST)
        charts = context.get("charts") or []
        positions = context.get("positions") or []
        open_pos = [p for p in positions if p.get("is_open")]
        recent_events = context.get("recent_events") or []
        freshness = context.get("overall_freshness", "unknown")

        return {
            "visual": {
                "screen_sharing_active": context.get("screen_sharing_active", False),
                "visible_charts": len(charts),
                "trading_panels_detected": len((self._last_screen_obs or {}).get("trading_panels") or []),
            },
            "spatial": {
                "layout": (self._last_screen_obs or {}).get("layout", "unknown"),
                "locations": {c.get("spatial_location"): c.get("instrument") for c in charts if c.get("spatial_location")},
            },
            "instrument": {
                "identified": [c.get("instrument") for c in charts if c.get("identity_status") not in {"unknown", "ambiguous"}],
                "unidentified_count": sum(1 for c in charts if c.get("identity_status") in {"unknown", "ambiguous"}),
            },
            "position": {
                "open_count": len(open_pos),
                "states": [{"instrument": p.get("instrument"), "status": p.get("status"), "source": p.get("data_source"),
                            "stop_loss": p.get("current_stop_loss"), "unrealized_pnl": p.get("unrealized_pnl"),
                            "realized_pnl": p.get("realized_pnl")} for p in open_pos],
            },
            "trading_event": {
                "last_event": recent_events[-1] if recent_events else None,
                "trailing_sl_active": any(p.get("sl_trail_mode") is not None for p in open_pos),
            },
            "temporal": {
                "ist_time": dt.strftime("%Y-%m-%d %H:%M:%S IST"),
                "market_hours_ist": dt.weekday() < 5 and (9, 15) <= (dt.hour, dt.minute) <= (15, 30),
                "data_freshness": freshness,
            },
            "contextual": {
                "conversation_turns_tracked": len(self.memory.state.get("conversation_references") or []),
                "active_entry_known": bool(open_pos),
            },
            "strategy": {
                "configured_strategy": self.memory.state.get("current_strategy"),
                "setup_conditions": self.memory.state.get("setup_conditions"),
                "read_only": True,
            },
            "risk": {
                "risk_reward": (context.get("probabilities") or {}).get("risk_reward"),
                "positions_without_sl": [p.get("instrument") for p in open_pos if p.get("current_stop_loss") is None],
            },
            "market": {
                "analyses_count": len(context.get("analyses") or {}),
                "regimes": {k: (v.get("historical_context") or {}).get("regime") for k, v in (context.get("analyses") or {}).items()},
            },
            "emotional_behavioral_cues": {
                "recent_tentative_cues": self._recent_emotion_cues[-3:],
                "certainty": "never_claimed",
            },
            "proactive": {
                "ready": True,
                "cooldown_seconds": self.observer.cooldown_seconds,
            },
            "self_awareness": {
                "uncertainties": context.get("uncertainties") or [],
                "contradictions": context.get("contradictions") or [],
                "error_corrections_recorded": len(self.memory.state.get("corrections") or []),
            },
            "cross_chart": context.get("cross_chart"),
            "data_awareness": {
                "freshness_class": freshness,
                "provenance_timestamps": self.memory.state.get("source_timestamps"),
            },
        }

    def _apply_chart_correction(self, event: dict[str, Any], raw: str, ts: int) -> None:
        """Update chart registry identity immediately when user corrects a chart label."""
        visible = self.charts.all_charts(visible_only=True) or self.charts.all_charts(visible_only=False)
        if not visible:
            return
        ref = self.charts.resolve_reference(raw)
        target_id = (ref.get("chart") or {}).get("chart_id") if ref.get("matched") else None
        if not target_id:
            # If user said "woh index nahi, call option hai", pick any misclassified index chart or active/only chart
            if event.get("option_type") in {"CE", "PE"}:
                idx_charts = [c for c in visible if c.instrument_type == "index"]
                if len(idx_charts) == 1:
                    target_id = idx_charts[0].chart_id
            if not target_id and len(visible) == 1:
                target_id = visible[0].chart_id
        if not target_id:
            return
        chart = self.charts.get(target_id)
        if chart is None:
            return
        old_inst = chart.instrument
        if event.get("canonical_key"):
            chart.instrument = event["instrument"]
            chart.canonical_key = event["canonical_key"]
            chart.symbol = event.get("symbol")
            chart.exchange = event.get("exchange")
            chart.asset_class = event.get("asset_class", chart.asset_class)
            chart.instrument_type = event.get("instrument_type", chart.instrument_type)
            chart.underlying = event.get("underlying")
            chart.option_type = event.get("option_type")
            chart.strike_price = event.get("strike_price")
            chart.identity_status = "user_corrected"
        elif event.get("option_type") in {"CE", "PE"}:
            chart.instrument_type = "call_option" if event["option_type"] == "CE" else "put_option"
            chart.option_type = event["option_type"]
            chart.asset_class = "option"
            chart.instrument = event.get("instrument") or f"OPTION ({event['option_type']})"
            chart.canonical_key = None
            chart.symbol = None
            chart.identity_status = "user_corrected"
        chart.last_observed_at = ts
        chart.evidence.append(f"User correction at {ts}: {old_inst} -> {chart.instrument}")
        chart.symbol_change_history.append({"at": ts, "from_instrument": old_inst, "to_instrument": chart.instrument})
        if chart.chart_id in self._visual_tracker.panel_identities:
            self._visual_tracker.panel_identities[chart.chart_id] = {
                **self._visual_tracker.panel_identities[chart.chart_id],
                "instrument": chart.instrument,
                "canonical_key": chart.canonical_key,
                "symbol": chart.symbol,
                "instrument_type": chart.instrument_type,
                "identity_status": chart.identity_status,
                "identified": True,
            }

    def observe_continuous_cycle(self, *, now: int | None = None, check_broker: bool = True, db: Any | None = None) -> dict[str, Any]:
        """Run one adaptive context-fusion + change-detection observation cycle."""
        with self._lock:
            ctx = self._last_context if (self._last_context and now is None and not check_broker and db is None) else self.build_fused_context(now=now, check_broker=check_broker, db=db)
            notices = self.observer.observe(ctx, now=now)
            for n in notices:
                self.memory.record_warning(n.kind, n.message, observed_at=n.observed_at)
            if notices:
                self.persist(now=now, force=True)
            return {
                "context": ctx,
                "notices": [
                    {"key": n.key, "priority": n.priority, "kind": n.kind, "message": n.message,
                     "instrument": n.instrument, "observed_at": n.observed_at}
                    for n in notices
                ],
            }

    def validate_reply(self, response_text: str, *, proposed_claims: dict[str, Any] | None = None) -> dict[str, Any]:
        with self._lock:
            ctx = self._last_context or self.build_fused_context(check_broker=False)
            return validate_trading_response(response_text, ctx, proposed_claims=proposed_claims)

    def prompt_context_summary(self) -> str:
        """Concise grounded context note for injection into Live/offline turns when trading is active."""
        with self._lock:
            if self._prompt_cache is not None:
                return self._prompt_cache
            charts = [c.to_dict() for c in self.charts.all_charts(visible_only=True)]
            open_pos = [p.to_dict() for p in self.positions.open_positions()]
            recent_ev = self.events.recent(1)
            if not charts and not open_pos and not recent_ev:
                self._prompt_cache = ""
                return ""

            lines = ["[SIERRA TRADING CONTEXT — READ-ONLY]"]
            if charts:
                chart_bits = [
                    f"{c.get('spatial_location') or c.get('chart_id')}: {c.get('instrument') or c.get('identity_status')} "
                    f"({c.get('instrument_type')}, tf={c.get('timeframe') or '?'})"
                    for c in charts
                ]
                lines.append("Visible charts: " + "; ".join(chart_bits))
            if open_pos:
                pos_bits = []
                for p in open_pos:
                    sl_note = f"SL={p['current_stop_loss']}" if p.get("current_stop_loss") is not None else (
                        "SL=cost/breakeven" if p.get("sl_trail_mode") == "breakeven_cost" else "SL=unspecified"
                    )
                    pos_bits.append(
                        f"{p['instrument']} [{p['status']}, source={p['data_source']}, dir={p['direction']}, {sl_note}, "
                        f"realized_pnl={p.get('realized_pnl', 0.0)}, unrealized_pnl={p.get('unrealized_pnl')}]"
                    )
                lines.append("Active open positions (DO NOT ask if entered): " + "; ".join(pos_bits))
            if recent_ev:
                ev = recent_ev[-1]
                lines.append(f"Latest trading event: {ev.get('event_type')} — {ev.get('summary')}")
            if self._last_context:
                if (self._last_context.get("cross_chart") or {}).get("observations"):
                    lines.append("Cross-chart: " + " | ".join(self._last_context["cross_chart"]["observations"][:2]))
                if self._last_context.get("uncertainties"):
                    lines.append("Uncertainties: " + "; ".join(self._last_context["uncertainties"][:2]))
            if self._latest_judgment:
                j = self._latest_judgment
                lines.append(
                    f"Latest independent verdict ({j.get('instrument')}): {j.get('verdict')} "
                    f"[agreement={j.get('agreement_with_user')}] — {(j.get('challenged_assumptions') or ['evidence-gated'])[:1][0]}"
                )
            lines.append(
                "Rules: Evidence over preference — never sugarcoat or agree blindly with unsupported trades; no trade is a valid decision; "
                "never confuse option premium charts with index charts; never treat SL trail/modification as trade exit or guaranteed profit; "
                "never treat unrealized P&L as realized; remain strictly read-only."
            )
            self._prompt_cache = "\n".join(lines)
            return self._prompt_cache
