"""Ten-dimensional Trading & Tentative Behavioral Awareness Engine.

Reuses fused visual, market-data, strategy, risk, calendar, and session-memory
inputs cleanly without modifying user strategy definitions or inventing limits.
Behavioral observations are strictly tentative decision-support signals, never
psychological diagnoses.
"""

from __future__ import annotations

from datetime import datetime, time as dtime
import re
from typing import Any

from core.trading_alerts import IST
from core.trading_intelligence import number

# ── Tentative Behavioral Cue Patterns ────────────────────────────────────────

_BEHAVIOR_PATTERNS: tuple[tuple[str, re.Pattern[str], str], ...] = (
    (
        "fomo",
        re.compile(r"\b(?:fomo|chhoot\s+ja|miss\s+(?:ho|kar|out)|bhag\s+gaya|jaldi\s+(?:le|buy|enter)|running\s+fast|chase)\b", re.I),
        "Entering solely to avoid missing a move risks buying at poor extension and wide stop distance.",
    ),
    (
        "revenge_trading",
        re.compile(r"\b(?:revenge|recover\s+(?:my\s+)?loss|loss\s+recover|wapas\s+nikalna|badla|make\s+it\s+back|double\s+down)\b", re.I),
        "Trying to immediately win back a prior loss often leads to oversized, unconfirmed setups and deeper drawdown.",
    ),
    (
        "confirmation_bias",
        re.compile(r"\b(?:pakka\s+(?:upar|neeche|jayega)|confirm\s+kar\s+do|tell\s+me\s+(?:it's|its)\s+(?:good|bullish|bearish)|lagta\s+hai\s+zaroor|definitely\s+(?:go\s+up|breakout))\b", re.I),
        "Seeking agreement for a pre-formed directional bias filters out valid opposing/invalidation signals.",
    ),
    (
        "recency_bias",
        re.compile(r"\b(?:last\s+(?:candle|trade|bar)\s+(?:was|tha|dekho)|kal\s+bhi\s+aisa|pichhli\s+baar\s+bhi|always\s+bounces|every\s+time)\b", re.I),
        "Overweighting one recent candle or outcome ignores sample size, regime shifts, and base rates.",
    ),
    (
        "loss_aversion",
        re.compile(r"\b(?:hope\s+(?:it|market)\s+comes?\s+back|loss\s+mein\s+cut\s+nahi|hold\s+karun\s+(?:kya\s+)?until\s+cost|sl\s+(?:hata|remove|widen|neeche|cancel)|average\s+down)\b", re.I),
        "Widening/removing stops or averaging losers turns controlled small risk into unbounded drawdown.",
    ),
    (
        "overconfidence",
        re.compile(r"\b(?:sure\s*shot|100\s*%|guaranteed|cannot\s+fail|pakka\s+profit|zero\s+risk|all[- ]?in|full\s+margin)\b", re.I),
        "Markets carry tail and gap uncertainty; treating any setup as certain encourages excess leverage.",
    ),
    (
        "entry_hesitation",
        re.compile(r"\b(?:darr\s+lag|hesitat|missing\s+every|unable\s+to\s+(?:press|pull)|scared\s+to\s+enter|phir\s+sochta\s+reh\s+gaya)\b", re.I),
        "Delayed execution after valid rules confirm often leads to chasing worse prices later.",
    ),
    (
        "impulsive_entry",
        re.compile(r"\b(?:bina\s+(?:sl|soch|check)|without\s+(?:sl|plan|confirmation)|abhi\s+turant\s+le\s+liya|just\s+jumped\s+in|randomly\s+bought)\b", re.I),
        "Unplanned entries without pre-defined invalidation expose capital to avoidable whipsaws.",
    ),
)

_TIMEFRAME_VALIDITY_SEC: dict[str, int] = {
    "1m": 120,
    "3m": 240,
    "5m": 420,
    "15m": 1200,
    "30m": 2400,
    "1h": 4200,
}


class TradingAwarenessEvaluator:
    """Computes read-only 10-dimensional situational awareness over fused context."""

    def __init__(self) -> None:
        self._prior_analyses: dict[str, str] = {}

    def evaluate_behavior(
        self,
        *,
        user_text: str = "",
        context: dict[str, Any] | None = None,
        proposal: dict[str, Any] | None = None,
        now: int | None = None,
    ) -> dict[str, Any]:
        """Identify tentative behavioral patterns from session history and conversation."""
        ctx = context or {}
        text = str(user_text or "").strip()
        events = list(ctx.get("recent_events") or [])
        positions = list(ctx.get("positions") or [])
        open_pos = [p for p in positions if p.get("is_open")]
        cues: list[dict[str, Any]] = []
        seen: set[str] = set()

        def _add(pattern: str, evidence: str, consequence: str, severity: str = "moderate") -> None:
            if pattern in seen:
                return
            seen.add(pattern)
            cues.append({
                "pattern": pattern,
                "severity": severity,
                "observed_evidence": evidence,
                "trading_consequence": consequence,
                "tentative_observation": True,
                "clinical_diagnosis": False,
            })

        # 1. Conversational wording cues
        if text:
            for pattern, regex, consequence in _BEHAVIOR_PATTERNS:
                match = regex.search(text)
                if match:
                    _add(
                        pattern,
                        f"Conversation phrasing matched '{match.group(0)}' alongside active trading context.",
                        consequence,
                        severity="high" if pattern in {"revenge_trading", "loss_aversion", "overconfidence", "impulsive_entry"} else "moderate",
                    )

        # 2. Record-driven behavioral patterns from session trade/event sequence
        entry_events = [e for e in events if e.get("event_type") in {"ENTRY_REPORTED", "ENTRY_CONFIRMED", "POSITION_OPENED"}]
        closed_losses = [p for p in positions if p.get("status") == "POSITION_CLOSED" and float(p.get("realized_pnl") or 0.0) < 0]
        if len(entry_events) >= 4:
            span = int(entry_events[-1].get("timestamp") or 0) - int(entry_events[0].get("timestamp") or 0)
            if 0 < span <= 2400 or len(entry_events) >= 6:
                _add(
                    "overtrading",
                    f"{len(entry_events)} entries recorded in the active session" + (f" within {max(1, span // 60)} min." if span > 0 else "."),
                    "High trade frequency increases transaction costs, noise exposure, and decision fatigue.",
                    severity="high" if len(entry_events) >= 6 else "moderate",
                )

        if closed_losses and entry_events:
            last_loss_ts = max(int(p.get("last_update_ts") or 0) for p in closed_losses)
            recent_after_loss = [e for e in entry_events if 0 <= int(e.get("timestamp") or 0) - last_loss_ts <= 300]
            if recent_after_loss:
                _add(
                    "revenge_trading",
                    f"New entry reported within {(int(recent_after_loss[-1]['timestamp']) - last_loss_ts)}s after a losing exit.",
                    "Rapid re-entry right after a realized loss increases emotional bias before setup resets.",
                    severity="high",
                )

        # Check unplanned stop-loss cancellation or widening away from entry
        for pos in open_pos:
            sl_hist = pos.get("sl_history") or []
            if any(h.get("action") == "STOP_LOSS_CANCELLED" for h in sl_hist):
                _add(
                    "unplanned_sl_modification",
                    f"Stop-loss was cancelled on open position {pos.get('instrument')}.",
                    "Removing a protective stop removes predefined maximum risk.",
                    severity="high",
                )
            elif len(sl_hist) >= 1 and pos.get("entry_price") is not None:
                entry = float(pos["entry_price"])
                for step in sl_hist:
                    prev_sl = number(step.get("from"))
                    new_sl = number(step.get("to"))
                    if prev_sl is not None and new_sl is not None:
                        widened = (pos.get("direction") == "long" and new_sl < prev_sl and new_sl < entry) or (
                            pos.get("direction") == "short" and new_sl > prev_sl and new_sl > entry
                        )
                        if widened:
                            _add(
                                "loss_aversion",
                                f"Stop-loss on {pos.get('instrument')} was moved farther away from entry ({prev_sl:g} -> {new_sl:g}).",
                                "Widening stops increases maximum loss beyond original trade plan parameters.",
                                severity="high",
                            )
                            _add(
                                "unplanned_sl_modification",
                                f"Stop-loss moved against position direction ({prev_sl:g} -> {new_sl:g}).",
                                "Altering risk boundaries mid-trade invalidates prior R:R assumptions.",
                                severity="high",
                            )

        # Hesitation check: multiple ENTRY_PLANNED without ENTRY_REPORTED
        planned = [e for e in events if e.get("event_type") == "ENTRY_PLANNED"]
        if len(planned) >= 2 and not entry_events:
            _add(
                "entry_hesitation",
                f"{len(planned)} planned entries noted without execution confirmation.",
                "Repeated hesitation can cause late chasing if setups move far past planned invalidation.",
            )

        # Emotional decision-making aggregate flag
        if any(c["severity"] == "high" for c in cues) or len(cues) >= 2:
            _add(
                "emotional_decision_making",
                "Multiple emotional/bias risk markers present across recent session context.",
                "Slow down and verify rule completion and objective invalidation before acting.",
                severity="moderate",
            )

        # Impulsive entry if open trade has no stop-loss and high-risk proposal lacks stop
        if open_pos and any(p.get("current_stop_loss") is None for p in open_pos) and not proposal:
            no_sl = [p.get("instrument", "position") for p in open_pos if p.get("current_stop_loss") is None]
            _add(
                "impulsive_entry",
                f"Active open position(s) without recorded stop-loss: {', '.join(no_sl)}.",
                "Uncapped downside leaves position vulnerable to sudden spikes.",
                severity="moderate",
            )

        return {
            "enabled": True,
            "cues": cues,
            "count": len(cues),
            "note": "Tentative behavioral observations derived strictly from trading records and phrasing; not psychological diagnoses.",
        }

    def evaluate_risk(
        self,
        *,
        proposal: dict[str, Any] | None = None,
        context: dict[str, Any] | None = None,
        risk_limits: dict[str, Any] | None = None,
        analysis: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Evaluate R:R, capital sizing, costs, liquidity, correlation, and event risk."""
        ctx = context or {}
        limits = dict(risk_limits or {})
        open_pos = [p for p in (ctx.get("positions") or []) if p.get("is_open")]
        closed_pos = [p for p in (ctx.get("positions") or []) if p.get("status") == "POSITION_CLOSED"]
        warnings: list[str] = []

        # Configured limits ONLY — never invent limits if user omitted them
        equity = number(limits.get("account_equity"))
        max_pos_risk_pct = number(limits.get("max_position_risk_pct"))
        max_daily_dd_pct = number(limits.get("max_daily_drawdown_pct"))
        max_loss_abs = number(limits.get("max_loss_amount"))
        min_rr = number(limits.get("min_rr"))
        cost_bps = number(limits.get("cost_bps"))
        limits_configured = any(x is not None for x in (equity, max_pos_risk_pct, max_daily_dd_pct, max_loss_abs, min_rr))

        prop = proposal or {}
        entry = number(prop.get("entry_price"))
        stop = number(prop.get("stop_loss"))
        target = number(prop.get("target"))
        qty = number(prop.get("quantity"))
        direction = (prop.get("direction") or "long").lower()
        sign = 1.0 if direction == "long" else -1.0

        rr = None
        risk_per_unit = None
        reward_per_unit = None
        if entry is not None and stop is not None:
            risk_per_unit = sign * (entry - stop)
            if risk_per_unit <= 0:
                warnings.append(f"Stop-loss ({stop:g}) sits on the invalid side of {direction} entry ({entry:g}).")
        if entry is not None and target is not None and risk_per_unit and risk_per_unit > 0:
            reward_per_unit = sign * (target - entry)
            if reward_per_unit <= 0:
                warnings.append(f"Target ({target:g}) is behind {direction} entry ({entry:g}).")
            else:
                rr = round(reward_per_unit / risk_per_unit, 3)
                if min_rr is not None and rr < min_rr:
                    warnings.append(f"Estimated R:R ({rr:.2f}) is below configured limit ({min_rr:.2f}).")
                elif rr < 1.2:
                    warnings.append(f"Estimated R:R ({rr:.2f}) offers unfavorable reward relative to risk.")

        # ATR volatility-adjusted stop check
        atr = number(((analysis or {}).get("volatility") or {}).get("atr_14"))
        atr_multiple = round(risk_per_unit / atr, 2) if (risk_per_unit and risk_per_unit > 0 and atr and atr > 0) else None
        if atr_multiple is not None:
            if atr_multiple < 0.35:
                warnings.append(f"Stop distance ({atr_multiple:.2f}× ATR) is tighter than normal bar noise; high whipsaw risk.")
            elif atr_multiple > 3.5:
                warnings.append(f"Stop distance ({atr_multiple:.2f}× ATR) is unusually wide relative to recent volatility.")

        # Capital exposure & position sizing strictly from configured limits
        recommended_max_qty = None
        estimated_loss_amt = round(risk_per_unit * qty, 2) if (risk_per_unit and risk_per_unit > 0 and qty and qty > 0) else None
        estimated_risk_pct = round(100.0 * estimated_loss_amt / equity, 3) if (estimated_loss_amt is not None and equity and equity > 0) else None
        if risk_per_unit and risk_per_unit > 0:
            allowed_loss = None
            if equity and equity > 0 and max_pos_risk_pct and max_pos_risk_pct > 0:
                allowed_loss = equity * (max_pos_risk_pct / 100.0)
            if max_loss_abs and max_loss_abs > 0:
                allowed_loss = max_loss_abs if allowed_loss is None else min(allowed_loss, max_loss_abs)
            if allowed_loss is not None:
                recommended_max_qty = max(0, int(allowed_loss // risk_per_unit))
                if qty is not None and qty > recommended_max_qty:
                    warnings.append(
                        f"Requested qty ({qty:g}) implies {estimated_loss_amt:g} risk, exceeding configured limit (~{allowed_loss:g}; max ~{recommended_max_qty} units)."
                    )
        if max_pos_risk_pct is not None and estimated_risk_pct is not None and estimated_risk_pct > max_pos_risk_pct:
            if not any("exceeding configured limit" in w for w in warnings):
                warnings.append(f"Position risk ({estimated_risk_pct:.2f}%) exceeds configured limit ({max_pos_risk_pct:.2f}%).")

        # Daily drawdown tracking across realized + unrealized MTM
        daily_realized = sum(float(p.get("realized_pnl") or 0.0) for p in closed_pos + open_pos)
        daily_unrealized = sum(float(p.get("unrealized_pnl") or 0.0) for p in open_pos)
        daily_net = daily_realized + daily_unrealized
        if equity and equity > 0 and max_daily_dd_pct and max_daily_dd_pct > 0 and daily_net < 0:
            dd_pct = abs(daily_net) * 100.0 / equity
            if dd_pct >= max_daily_dd_pct:
                warnings.append(f"Daily drawdown (~{dd_pct:.2f}%) reached or exceeded configured daily limit ({max_daily_dd_pct:.2f}%).")

        # Cost & liquidity adjustment
        net_rr_after_cost = None
        if cost_bps and cost_bps > 0 and entry and entry > 0 and risk_per_unit and reward_per_unit:
            roundtrip_cost = entry * (cost_bps / 10_000.0) * 2.0
            net_reward = reward_per_unit - roundtrip_cost
            net_risk = risk_per_unit + roundtrip_cost
            if net_risk > 0:
                net_rr_after_cost = round(net_reward / net_risk, 3)

        # Correlation check across active open positions
        correlated: list[str] = []
        if len(open_pos) >= 2:
            by_und: dict[str, list[str]] = {}
            for p in open_pos:
                key = str(p.get("underlying") or p.get("instrument", "")).split()[0]
                by_und.setdefault(key, []).append(f"{p.get('instrument')} ({p.get('direction')})")
            for key, items in by_und.items():
                if len(items) >= 2:
                    correlated.append(f"Multiple correlated positions on {key}: {', '.join(items)}")
                    warnings.append(correlated[-1])

        # Options decay / spread note
        if "option" in str(prop.get("instrument_type") or "") or any(t in str(prop.get("instrument") or "").upper() for t in (" CE", " PE")):
            warnings.append("Option premium exposure carries theta decay and IV-crush sensitivity beyond underlying direction.")

        return {
            "risk_limits_configured": limits_configured,
            "risk_reward_ratio": rr,
            "net_rr_after_costs": net_rr_after_cost,
            "risk_per_unit": round(risk_per_unit, 4) if risk_per_unit is not None else None,
            "atr_stop_multiple": atr_multiple,
            "estimated_loss_amount": estimated_loss_amt,
            "estimated_risk_pct": estimated_risk_pct,
            "recommended_max_quantity": recommended_max_qty,
            "daily_realized_pnl": round(daily_realized, 2),
            "daily_unrealized_pnl": round(daily_unrealized, 2),
            "correlated_positions": correlated,
            "warnings": warnings,
            "risk_breach": any("exceed" in w.casefold() or "invalid side" in w.casefold() or "below configured" in w.casefold() or "unfavorable reward" in w.casefold() for w in warnings),
        }

    def evaluate_temporal(
        self,
        *,
        instrument: str = "",
        timeframe: str = "5m",
        now: int | None = None,
        bar_timestamp: int | None = None,
        bar_age_seconds: int | None = None,
        calendar_file: str | None = None,
        news_events: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Assess exchange session timing, opening volatility, expiry, holidays, and setup freshness."""
        ts = int(datetime.now(IST).timestamp()) if now is None else int(now)
        dt = datetime.fromtimestamp(ts, IST)
        low_inst = str(instrument or "").upper()
        asset_venue = (
            "CRYPTO" if low_inst.startswith(("BINANCE:", "COINBASE:")) or "BTC" in low_inst or "ETH" in low_inst
            else "FOREX" if low_inst.startswith("FOREX:")
            else "MCX" if low_inst.startswith("MCX:")
            else "NSE/BSE"
        )
        t_now = dt.time()
        in_session = True if asset_venue == "CRYPTO" else (
            dt.weekday() < 5 and (
                dtime(9, 0) <= t_now <= dtime(23, 30) if asset_venue == "MCX"
                else True if asset_venue == "FOREX"
                else dtime(9, 15) <= t_now <= dtime(15, 30)
            )
        )
        opening_volatility = asset_venue == "NSE/BSE" and in_session and dtime(9, 15) <= t_now <= dtime(9, 30)
        closing_window = asset_venue == "NSE/BSE" and in_session and dtime(15, 0) <= t_now <= dtime(15, 30)
        expiry_day_risk = bool(re.search(r"\b(?:CE|PE)\b", low_inst)) and dt.weekday() in {1, 2, 3}  # index weekly expiry mid-week cluster

        holiday_note = None
        if calendar_file:
            try:
                from core.financial_calendar import load_calendar
                cal = load_calendar(calendar_file)
                info = cal.inspect(dt)
                in_session = bool(info.get("is_open", in_session))
                if not info.get("is_open") and info.get("reason"):
                    holiday_note = str(info["reason"])
            except Exception as exc:
                holiday_note = f"Calendar check unavailable ({type(exc).__name__})."

        max_valid_age = _TIMEFRAME_VALIDITY_SEC.get(timeframe, 600)
        age = bar_age_seconds if bar_age_seconds is not None else ((ts - int(bar_timestamp)) if bar_timestamp else None)
        setup_stale = age is not None and age > max_valid_age

        return {
            "venue": asset_venue,
            "ist_timestamp": dt.strftime("%Y-%m-%d %H:%M:%S IST"),
            "market_open": in_session,
            "opening_volatility_window": opening_volatility,
            "closing_window": closing_window,
            "expiry_gamma_theta_caution": expiry_day_risk,
            "holiday_note": holiday_note,
            "timeframe": timeframe,
            "bar_age_seconds": age,
            "setup_timely": not setup_stale if age is not None else None,
            "scheduled_events": list(news_events or [])[:5],
        }

    def evaluate_contradictions(
        self,
        *,
        proposal: dict[str, Any] | None = None,
        analysis: dict[str, Any] | None = None,
        strategy_results: list[dict[str, Any]] | None = None,
        risk_eval: dict[str, Any] | None = None,
        context: dict[str, Any] | None = None,
        forecast_outcomes: list[dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        """Detect all 6 contradiction categories without silently smoothing them over."""
        ctx = context or {}
        contradictions: list[dict[str, Any]] = []
        ana = analysis or {}
        prop = proposal or {}
        inst = prop.get("instrument") or ana.get("instrument") or "primary"

        # Existing context fusion contradictions (chart vs quote, broker vs local, visual vs local)
        for c in ctx.get("contradictions") or []:
            contradictions.append({
                "type": c.get("kind", "data_discrepancy"),
                "severity": "high",
                "detail": c.get("detail", str(c)),
            })

        # 1. User directional bias vs market structure/trend/breakout evidence
        user_dir = (prop.get("direction") or "").lower()
        trend = ((ana.get("historical_context") or {}).get("regime") or {}).get("trend")
        struct_bias = (ana.get("market_structure") or {}).get("bias")
        forming_pattern = (ana.get("closed_candle") or {}).get("pattern")
        if user_dir == "long" and (trend == "down" or struct_bias == "bearish_lh_ll"):
            contradictions.append({
                "type": "user_bias_vs_market_evidence",
                "severity": "high",
                "detail": f"Long thesis on {inst} opposes observed market trend ({trend}) / structure ({struct_bias}).",
            })
        elif user_dir == "short" and (trend == "up" or struct_bias == "bullish_hh_hl"):
            contradictions.append({
                "type": "user_bias_vs_market_evidence",
                "severity": "high",
                "detail": f"Short thesis on {inst} opposes observed market trend ({trend}) / structure ({struct_bias}).",
            })

        # False breakout / rejection contradiction
        bo = ana.get("breakout_status") or {}
        if user_dir == "long" and bo.get("false_breakout"):
            contradictions.append({
                "type": "user_bias_vs_market_evidence",
                "severity": "high",
                "detail": f"Long breakout thesis on {inst} conflicts with detected upside rejection / failed breakout.",
            })
        elif user_dir == "short" and bo.get("false_breakdown"):
            contradictions.append({
                "type": "user_bias_vs_market_evidence",
                "severity": "high",
                "detail": f"Short breakdown thesis on {inst} conflicts with detected downside rejection / failed breakdown.",
            })

        # 2. Proposed trade vs configured personal strategy rules
        for sig in strategy_results or []:
            state = sig.get("state")
            no_trade_hits = [r for r in sig.get("no_trade", []) if r.get("result") == "pass"]
            inval_hits = [r for r in sig.get("invalidation_rules", []) if r.get("result") == "pass"]
            pending = sig.get("pending_conditions") or []
            if no_trade_hits:
                contradictions.append({
                    "type": "proposed_trade_vs_strategy_rules",
                    "severity": "high",
                    "detail": f"Strategy '{sig.get('name')}' active NO-TRADE rule triggered ({no_trade_hits[0].get('field')} {no_trade_hits[0].get('op')} {no_trade_hits[0].get('value')}).",
                })
            elif inval_hits or state == "invalidated":
                contradictions.append({
                    "type": "proposed_trade_vs_strategy_rules",
                    "severity": "high",
                    "detail": f"Strategy '{sig.get('name')}' is currently invalidated.",
                })
            elif prop and state in {"developing setup", "potential setup", "confirmation pending", "no setup"} and pending:
                contradictions.append({
                    "type": "proposed_trade_vs_strategy_rules",
                    "severity": "high",
                    "detail": f"Strategy '{sig.get('name')}' state is '{state}' with {len(pending)} unconfirmed mandatory rule(s).",
                })
            elif prop and not sig.get("eligible_regime", True):
                contradictions.append({
                    "type": "proposed_trade_vs_strategy_rules",
                    "severity": "medium",
                    "detail": f"Current market regime is outside '{sig.get('name')}' permitted regime list.",
                })

        # 3. Entry decisions vs risk limits
        for w in (risk_eval or {}).get("warnings") or []:
            if any(k in w.casefold() for k in ("exceed", "below threshold", "invalid side", "drawdown")):
                contradictions.append({
                    "type": "entry_vs_risk_limits",
                    "severity": "high",
                    "detail": w,
                })

        # 4. Current vs prior analysis change
        prev_key = self._prior_analyses.get(inst)
        curr_key = f"{trend}:{struct_bias}:{forming_pattern}"
        if prev_key and prev_key != curr_key and trend not in (None, "unknown"):
            contradictions.append({
                "type": "current_vs_prior_analysis",
                "severity": "medium",
                "detail": f"Analysis shifted for {inst} from ({prev_key}) to ({curr_key}).",
            })
        if trend not in (None, "unknown"):
            self._prior_analyses[inst] = curr_key

        # 5. Multi-timeframe divergence & cross-chart index/option contradiction
        cross = ctx.get("cross_chart") or {}
        for obs in cross.get("observations") or []:
            if "diverg" in obs.casefold() or "disconnect" in obs.casefold() or "decay" in obs.casefold():
                contradictions.append({
                    "type": "cross_market_or_chart_divergence",
                    "severity": "medium",
                    "detail": obs,
                })

        # 6. Prior forecast vs realized outcome mismatch
        for fo in (forecast_outcomes or [])[:5]:
            p_val = number(fo.get("probability"))
            out = fo.get("outcome")
            if p_val is not None and out in (0, 1) and ((p_val >= 0.65 and out == 0) or (p_val <= 0.35 and out == 1)):
                contradictions.append({
                    "type": "forecast_vs_actual_outcome",
                    "severity": "medium",
                    "detail": f"Prior forecast ({p_val:.0%}) diverged from realized outcome ({fo.get('disposition') or out}).",
                })

        return contradictions

    def assess_all(
        self,
        *,
        user_text: str = "",
        proposal: dict[str, Any] | None = None,
        context: dict[str, Any] | None = None,
        analysis: dict[str, Any] | None = None,
        strategy_results: list[dict[str, Any]] | None = None,
        risk_limits: dict[str, Any] | None = None,
        forecast_outcomes: list[dict[str, Any]] | None = None,
        preferences: dict[str, Any] | None = None,
        now: int | None = None,
    ) -> dict[str, Any]:
        """Produce complete 10-dimension awareness snapshot respecting UI toggles."""
        ctx = context or {}
        prefs = preferences or {}
        ana = analysis or {}
        if not ana and ctx.get("analyses"):
            ana = next(iter(ctx["analyses"].values()))
        inst = (proposal or {}).get("instrument") or ana.get("instrument") or "UNSPECIFIED"
        tf = (proposal or {}).get("timeframe") or ana.get("timeframe") or "5m"

        risk_eval = self.evaluate_risk(
            proposal=proposal,
            context=ctx,
            risk_limits=risk_limits,
            analysis=ana,
        )
        behavior = (
            self.evaluate_behavior(user_text=user_text, context=ctx, proposal=proposal, now=now)
            if prefs.get("trading_behavioral_awareness_enabled", True)
            else {"enabled": False, "cues": [], "count": 0, "note": "Behavioral awareness toggle is OFF."}
        )
        temporal = self.evaluate_temporal(
            instrument=inst,
            timeframe=tf,
            now=now,
            bar_timestamp=(ana.get("closed_candle") or {}).get("timestamp"),
        )
        contradictions = self.evaluate_contradictions(
            proposal=proposal,
            analysis=ana,
            strategy_results=strategy_results,
            risk_eval=risk_eval,
            context=ctx,
            forecast_outcomes=forecast_outcomes,
        )

        # Market & Opportunity summaries
        freshness = str(ctx.get("overall_freshness") or ana.get("data_freshness") or "unknown")
        regime = (ana.get("historical_context") or {}).get("regime") or {}
        setup = ana.get("setup") or {}
        breakout = ana.get("breakout_status") or {}

        missing_sources: list[str] = []
        if not ana or not ana.get("numerical_available"):
            missing_sources.append("verified_ohlcv_bars")
        if freshness in {"stale", "disconnected", "unavailable", "unknown", "cached assessment", "visual_only"}:
            missing_sources.append(f"live_feed({freshness})")
        if not risk_eval["risk_limits_configured"]:
            missing_sources.append("user_risk_limits_unconfigured")

        probs = ctx.get("probabilities") or {}
        insufficient_sample = probs.get("status") == "PROBABILITY_UNAVAILABLE"

        return {
            "market": {
                "instrument": inst,
                "timeframe": tf,
                "regime": regime,
                "structure": (ana.get("market_structure") or {}).get("bias"),
                "support": (ana.get("historical_context") or {}).get("support_20"),
                "resistance": (ana.get("historical_context") or {}).get("resistance_20"),
                "volatility_atr": (ana.get("volatility") or {}).get("atr_14"),
                "cross_chart_observations": (ctx.get("cross_chart") or {}).get("observations") or [],
            },
            "strategy": {
                "read_only": True,
                "evaluated_count": len(strategy_results or []),
                "states": [{"name": s.get("name"), "state": s.get("state"), "completion_pct": s.get("condition_completion_pct")} for s in (strategy_results or [])],
            },
            "opportunity": {
                "setup_status": setup.get("setup_status", "no_setup"),
                "confirmed_vs_developing": "confirmed" if setup.get("setup_status") == "confirmed_setup" else (
                    "developing" if setup.get("setup_status") in {"developing_setup", "potential_setup"} else "none"
                ),
                "confirmed_breakout": breakout.get("confirmed_breakout"),
                "intrabar_breakout": breakout.get("intrabar_breakout"),
                "retest_or_rejection": breakout.get("retest") or breakout.get("rejection"),
                "failed_breakout": breakout.get("false_breakout") or breakout.get("false_breakdown"),
            },
            "risk": risk_eval,
            "behavioral": behavior,
            "contextual": {
                "open_positions_count": ctx.get("open_positions_count", 0),
                "recent_events_count": len(ctx.get("recent_events") or []),
                "active_charts_count": len(ctx.get("charts") or []),
            },
            "temporal": temporal,
            "contradictions": contradictions,
            "self_awareness": {
                "data_freshness": freshness,
                "missing_sources": missing_sources,
                "insufficient_probability_sample": insufficient_sample,
                "stale_or_disconnected": freshness in {"stale", "disconnected", "unavailable", "scheduled closed"},
                "limitations": [
                    "Visual chart observations alone never substitute for verified OHLCV data.",
                    "Unconfigured risk limits or broker position feeds are never invented.",
                ],
            },
            "proactive": {
                "enabled": bool(prefs.get("trading_proactive_alerts_enabled", True)) and not prefs.get("focus_mode", False) and not prefs.get("quiet_hours_enabled", False),
                "material_alert_count": len(contradictions) + len(risk_eval.get("warnings") or []),
            },
        }
