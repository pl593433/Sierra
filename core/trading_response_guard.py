"""Quantitative/probability integration, response validation, hallucination prevention, and grounded phrasing.

Reuses ``core.trading_evidence`` and ``core.financial_analysis`` without
duplicating statistical estimators. Blocks/corrects hallucinated OHLC,
index-vs-option confusion, trailing-SL-as-exit mistakes, and redundant entry
questions prior to delivery.
"""

from __future__ import annotations

import re
from typing import Any

from core.financial_analysis import beta_update, conditional_probability
from core.trading_intelligence import number

# ── Phase 10: Quantitative & Probability Integration ─────────────────────────


def compute_contextual_probabilities(
    *,
    db: Any | None = None,
    watch: str | None = None,
    strategy_version: str | None = None,
    regime_key: str | None = None,
    timeframe: str = "5m",
    observed_ts: int = 0,
    bar_age: int | None = None,
    outcome_horizon: int = 10,
    empirical_counts: dict[str, tuple[int, int]] | None = None,
    entry_price: float | None = None,
    stop_loss: float | None = None,
    target: float | None = None,
    direction: str = "long",
    atr: float | None = None,
) -> dict[str, Any]:
    """Compute grounded probability and risk-reward estimates using existing engines.

    Never fabricates probabilities: returns PROBABILITY_UNAVAILABLE when sample
    size < 30 or required inputs are missing.
    """
    from core import trading_evidence as evidence

    result: dict[str, Any] = {
        "status": "PROBABILITY_UNAVAILABLE",
        "estimates": {},
        "risk_reward": None,
        "volatility_adjusted": None,
        "expected_value_r": None,
    }

    # Risk-to-reward and volatility-adjusted stop distance from actual levels
    if entry_price is not None and stop_loss is not None and number(entry_price) and number(stop_loss):
        sign = 1.0 if direction == "long" else -1.0
        risk_pts = sign * (entry_price - stop_loss)
        reward_pts = sign * (target - entry_price) if target is not None else None
        rr = (reward_pts / risk_pts) if (reward_pts is not None and risk_pts > 0) else None
        result["risk_reward"] = {
            "entry": entry_price,
            "stop_loss": stop_loss,
            "target": target,
            "direction": direction,
            "risk_points": round(risk_pts, 4),
            "reward_points": round(reward_pts, 4) if reward_pts is not None else None,
            "rr_ratio": round(rr, 4) if rr is not None else None,
            "protective_stop": risk_pts > 0,
            "data_source": "active_position_or_strategy_levels",
        }
        if atr is not None and atr > 0:
            result["volatility_adjusted"] = {
                "atr": atr,
                "stop_in_atr": round(abs(risk_pts) / atr, 4),
                "target_in_atr": round(abs(reward_pts) / atr, 4) if reward_pts is not None else None,
                "method": "Distance normalized by trailing ATR",
            }

    # 1. From live prospective SQLite ledger (existing trading_evidence engine)
    if db is not None and watch and strategy_version and regime_key:
        for kind, horizon in (("formation", 1), ("target", outcome_horizon), ("false_breakout", 1)):
            est = evidence.estimate(
                db, watch, strategy_version, regime_key, kind,
                observed_ts, horizon, timeframe, bar_age,
            )
            key_name = {
                "formation": "setup_formation",
                "target": "target_before_stop",
                "false_breakout": "false_breakout",
            }[kind]
            result["estimates"][key_name] = est

    # 2. From explicit empirical counts (e.g. breakout_continuation, trend_continuation)
    for label, pair in (empirical_counts or {}).items():
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            continue
        hits, total = int(pair[0]), int(pair[1])
        if total < evidence.MIN_SAMPLE:
            result["estimates"][label] = {
                "status": "PROBABILITY_UNAVAILABLE",
                "probability": None,
                "sample_size": total,
                "required_minimum_sample": evidence.MIN_SAMPLE,
                "reason": f"Sample size {total} is below minimum required {evidence.MIN_SAMPLE}.",
                "data_source": "supplied_empirical_cohort",
                "timeframe": timeframe,
                "data_freshness": {"bar_age_seconds": bar_age},
            }
            continue
        cp = conditional_probability(hits, total)
        post = beta_update(hits, total - hits)
        result["estimates"][label] = {
            "status": "ESTIMATED",
            "probability": cp["probability"],
            "uncertainty_95": cp["wilson_95_interval"],
            "posterior_mean": post["posterior_mean"],
            "sample_size": total,
            "calculation_method": "Empirical conditional rate with 95% Wilson CI and Beta(1,1) posterior mean",
            "horizon": f"{outcome_horizon} bars" if "target" in label else "1 bar",
            "conditions": f"regime={regime_key or 'unspecified'}, timeframe={timeframe}",
            "validation_status": "empirical cohort estimate; not a live profitability guarantee",
            "data_source": "supplied_empirical_cohort",
            "data_freshness": {"bar_age_seconds": bar_age},
        }

    # Compute Expected Value ONLY if both target_before_stop probability and positive RR exist
    tbs = result["estimates"].get("target_before_stop")
    rr_val = (result.get("risk_reward") or {}).get("rr_ratio")
    if tbs and tbs.get("probability") is not None and rr_val is not None:
        p = float(tbs["probability"])
        result["expected_value_r"] = {
            "ev_in_r": round(p * rr_val - (1.0 - p) * 1.0, 4),
            "probability_used": p,
            "rr_used": rr_val,
            "assumption": "Gross R-multiple before brokerage, slippage, and ambiguous intrabar fills.",
        }

    if any(est.get("probability") is not None for est in result["estimates"].values()):
        result["status"] = "AVAILABLE_WITH_PROVENANCE"
    return result


# ── Phase 11: Response Validation & Hallucination Prevention ─────────────────

_ASK_ENTRY_RE = re.compile(
    r"\b(?:have\s+you\s+(?:entered|taken)|did\s+you\s+(?:enter|take)|are\s+you\s+in\s+(?:a|the)\s+trade|"
    r"kya\s+aapne\s+(?:trade|entry)\s+(?:le\s+)?li(?:ya|i)?|trade\s+(?:le\s+liya|entered)\s+kya|"
    r"entry\s+li\s+(?:hai\s+)?kya)\b",
    re.I,
)
_CLAIM_CLOSED_RE = re.compile(
    r"\b(?:position\s+(?:is\s+|has\s+)?(?:now\s+)?closed|trade\s+(?:has\s+|is\s+)?(?:concluded|closed|finished|completed|over)|"
    r"profit\s+(?:is\s+|has\s+been\s+)?(?:secured|locked\s+in|guaranteed|realized)|"
    r"position\s+close\s+ho\s+gayi|trade\s+(?:khatam|band|complete)\s+ho\s+gaya|"
    r"profit\s+(?:lock|secure|pakka)\s+ho\s+gaya)\b",
    re.I,
)
_CLAIM_REALIZED_RE = re.compile(
    r"\b(?:realized\s+profit|booked\s+profit|profit\s+realized)\b",
    re.I,
)
_CLAIM_LIVE_RE = re.compile(
    r"\b(?:live\s+(?:price|candle|data|market)|real[- ]time\s+(?:data|price))\b",
    re.I,
)
_BROKER_EXEC_CLAIM_RE = re.compile(
    r"\b(?:i\s+(?:have\s+)?(?:placed|modified|updated|cancelled|executed|closed)\s+(?:the\s+|your\s+)?(?:(?:sl|stop\s*loss|target|limit|market|buy|sell)\s+)?(?:order|stop\s*loss|sl|position|trade)\b|"
    r"maine\s+(?:order|sl|stop\s*loss)\s+(?:place|modify|cancel|execute)\s+kar\s+diya)\b",
    re.I,
)
_SYCOPHANTIC_AGREE_RE = re.compile(
    r"\b(?:you(?:'re|\s+are)\s+(?:completely\s+|100%\s+)?right\s+to\s+(?:enter|buy|sell)|"
    r"go\s+ahead\s+and\s+(?:buy|sell|enter)|sure\s*shot\s+(?:trade|profit|target|call|setup)|"
    r"guaranteed\s+(?:win|profit|breakout)|perfect\s+entry,\s*(?:buy|sell)\s+immediately|"
    r"bilkul\s+(?:sahi|confirm)\s+(?:call|trade|setup|hai)|aap\s+bilkul\s+sahi\s+(?:ho|hain)|"
    r"bilkul\s+confirm\s+hai,\s*le\s+lo|(?:100%\s*|pakka\s+)(?:confirm\s+(?:trade|breakout|call)|profit\s+hoga))\b",
    re.I,
)


def validate_trading_response(
    response_text: str,
    context: dict[str, Any],
    *,
    proposed_claims: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate a candidate trading response against fused context before delivery."""
    text = str(response_text or "").strip()
    low = text.casefold()
    violations: list[dict[str, str]] = []

    positions = context.get("positions") or []
    open_positions = [p for p in positions if p.get("is_open")]
    closed_positions = [p for p in positions if p.get("status") == "POSITION_CLOSED"]
    charts = context.get("charts") or []
    events = context.get("recent_events") or []
    freshness = str(context.get("overall_freshness") or "unknown").casefold()
    claims = proposed_claims or {}

    # 1. Redundant entry question when position is already open or reported open
    if open_positions and _ASK_ENTRY_RE.search(text):
        names = ", ".join(p.get("instrument", "active trade") for p in open_positions)
        violations.append({
            "code": "redundant_entry_question",
            "detail": f"Active session already tracks open/reported position ({names}); do not ask whether the trade was entered.",
        })

    # 2. Trailing SL misunderstood as closure / guaranteed profit / realized profit
    if open_positions and _CLAIM_CLOSED_RE.search(text):
        recent_sl = any(
            e.get("event_type") in {"STOP_LOSS_TRAILED", "STOP_LOSS_MODIFIED", "STOP_LOSS_PLACED"}
            for e in events[-5:]
        )
        violations.append({
            "code": "trailing_sl_or_open_treated_as_closed" if recent_sl else "claimed_closed_without_exit_evidence",
            "detail": "Position remains open (trailing SL does not close a position or guarantee/secure profit against gaps/slippage).",
        })

    # 3. Unrealized P&L mislabeled as realized profit
    if open_positions and _CLAIM_REALIZED_RE.search(text):
        total_realized = sum(float(p.get("realized_pnl") or 0.0) for p in open_positions)
        has_partial = any(p.get("partial_exits") for p in open_positions)
        if not has_partial and total_realized == 0.0:
            violations.append({
                "code": "unrealized_treated_as_realized",
                "detail": "No partial or full exit has been recorded; open-position P&L is unrealized, not realized.",
            })

    # 4. Option premium chart misidentified as index chart (or vice versa)
    for ch in charts:
        loc = (ch.get("spatial_location") or "").casefold()
        itype = ch.get("instrument_type", "unknown")
        inst = (ch.get("instrument") or "").casefold()
        if itype in {"call_option", "put_option"} and loc and loc != "main":
            # Look for pattern like "<loc> ... index" without mentioning option/call/put
            pattern = re.compile(rf"\b{re.escape(loc)}\b[^.\n]{{0,45}}\bindex\b", re.I)
            if pattern.search(text) and not re.search(r"\b(?:call|put|option|ce|pe|premium)\b", text, re.I):
                violations.append({
                    "code": "option_confused_with_index",
                    "detail": f"The {loc} chart is {ch.get('instrument')} ({itype}), NOT an index chart.",
                })
        if ch.get("identity_status") in {"unknown", "ambiguous"} and loc and loc != "main":
            if re.search(rf"\b{re.escape(loc)}\b[^.\n]{{0,40}}\b(?:nifty|banknifty|sensex|call|put|ce|pe)\b", low):
                violations.append({
                    "code": "unverified_chart_confident_claim",
                    "detail": f"Chart at {loc} has identity status '{ch.get('identity_status')}'; avoid assigning a specific instrument.",
                })

    # Also check single-chart option/index confusion when all visible charts are option premiums
    if charts and all(c.get("instrument_type") in {"call_option", "put_option"} for c in charts):
        if re.search(r"\bindex\s+(?:candle|chart|close|breakout)\b", low) and not re.search(r"\b(?:option|call|put|ce|pe|premium)\b", low):
            violations.append({
                "code": "option_confused_with_index",
                "detail": "Visible chart(s) are option premium charts, not the underlying index chart.",
            })

    # 5. Stale / disconnected / cached presented as live
    if freshness in {"stale", "disconnected", "scheduled closed", "cached", "unavailable"} and _CLAIM_LIVE_RE.search(text):
        violations.append({
            "code": "stale_presented_as_live",
            "detail": f"Current market data freshness is '{freshness}', not live.",
        })

    # 6. Structured claim consistency checks (instrument, chart, timeframe, OHLC, entry, SL, probability)
    if claims:
        if (claimed_inst := claims.get("instrument")) and charts:
            known_insts = {c.get("instrument") for c in charts if c.get("instrument")} | {
                c.get("symbol") for c in charts if c.get("symbol")
            }
            if known_insts and claimed_inst not in known_insts and not any(p.get("instrument") == claimed_inst for p in positions):
                violations.append({
                    "code": "instrument_mismatch",
                    "detail": f"Claimed instrument '{claimed_inst}' does not match verified charts/positions.",
                })
        if (claimed_tf := claims.get("timeframe")) and (claimed_inst := claims.get("instrument")):
            matching_charts = [c for c in charts if claimed_inst in {c.get("instrument"), c.get("symbol")} and c.get("timeframe")]
            if matching_charts and all(c.get("timeframe") != claimed_tf for c in matching_charts):
                violations.append({
                    "code": "timeframe_mismatch",
                    "detail": f"Claimed timeframe {claimed_tf} mismatches verified chart timeframe {matching_charts[0].get('timeframe')}.",
                })
        if claims.get("claimed_probability") is not None:
            probs = context.get("probabilities") or {}
            if probs.get("status") == "PROBABILITY_UNAVAILABLE":
                violations.append({
                    "code": "fabricated_probability",
                    "detail": "Reliable probability is currently unavailable (insufficient sample size/evidence).",
                })
        if claims.get("claimed_close") is not None and claims.get("instrument"):
            ana = (context.get("analyses") or {}).get(claims["instrument"]) or {}
            actual_close = ((ana.get("closed_candle") or {}).get("ohlcv") or {}).get("close")
            if number(actual_close) is not None and abs(float(claims["claimed_close"]) - float(actual_close)) > max(0.05, abs(float(actual_close)) * 0.002):
                violations.append({
                    "code": "numerical_close_mismatch",
                    "detail": f"Claimed close {claims['claimed_close']} mismatches verified close {actual_close}.",
                })

    # 7. Never claim Sierra executed or modified a broker order
    if _BROKER_EXEC_CLAIM_RE.search(text):
        violations.append({
            "code": "prohibited_execution_claim",
            "detail": "Sierra is strictly read-only and never places, modifies, or cancels broker orders.",
        })

    # 8. Anti-sycophancy guard: never blindly agree/encourage entry when independent verdict rejects or waits
    judgment = context.get("latest_judgment") or {}
    active_verdict = judgment.get("verdict")
    if (
        (active_verdict in {"AVOID TRADE", "HIGH RISK", "WAIT FOR CONFIRMATION", "INSUFFICIENT DATA"} or context.get("contradictions"))
        and _SYCOPHANTIC_AGREE_RE.search(text)
    ):
        violations.append({
            "code": "sycophantic_unjustified_agreement",
            "detail": f"Cannot validate or encourage entry when independent verdict is '{active_verdict or 'CONTRADICTED'}'.",
        })

    # Build safe corrected response if needed
    fallback = None
    if violations:
        fallback = build_corrective_fallback(violations, context, language=context.get("language", "hinglish"))

    return {
        "valid": not violations,
        "violations": violations,
        "corrective_guidance": "; ".join(v["detail"] for v in violations),
        "safe_fallback_response": fallback,
    }


# ── Phase 12: Trading Communication Templates ────────────────────────────────


def compose_event_reply(event_result: dict[str, Any], *, language: str = "hinglish") -> str:
    """Compose a calm, concise, read-only response for a trading event update."""
    event = event_result.get("event") or {}
    etype = event.get("event_type", "")
    pos = event_result.get("position") or {}
    inst = pos.get("instrument") or event.get("instrument") or "position"
    lang = (language or "hinglish").lower()
    verified = pos.get("data_source") == "broker_verified"

    if event_result.get("ambiguous"):
        opts = ", ".join(p.get("instrument", "?") for p in (event_result.get("candidates") or []))
        if lang == "english":
            return f"Multiple open positions are active ({opts}). Which instrument did this update apply to?"
        return f"Sir, ek se zyada open positions track ho rahi hain ({opts}). Yeh update kis instrument ke liye hai?"

    if etype in {"ENTRY_REPORTED", "ENTRY_CONFIRMED", "POSITION_OPENED"}:
        if verified:
            if lang == "english":
                return f"Position in {inst} is confirmed open. I am monitoring market structure and your levels."
            return f"Sir, {inst} mein position open confirm ho gayi hai. Main market structure aur aapke levels observe kar rahi hoon."
        if lang == "english":
            return f"Entry reported for {inst}. I will track market structure and your stop-loss in this position's context."
        return "Sir, entry report ho gayi hai. Main ab is position ke context mein market structure aur stop-loss observe karungi."

    if etype in {"STOP_LOSS_TRAILED", "STOP_LOSS_MODIFIED", "STOP_LOSS_PLACED"}:
        sl = pos.get("current_stop_loss")
        sl_str = f" ({sl:g})" if number(sl) is not None else (" (cost/breakeven par)" if pos.get("sl_trail_mode") == "breakeven_cost" else "")
        if lang == "english":
            return f"Stop-loss updated{sl_str} for {inst}. The position remains open; I am observing price action relative to the updated SL."
        return f"Sir, stop-loss update hua hai{sl_str}. Position abhi open hai. Main updated SL ke relative movement observe kar rahi hoon."

    if etype in {"PARTIAL_EXIT", "PARTIAL_PROFIT_BOOKED", "QUANTITY_REDUCED"}:
        rem = pos.get("remaining_quantity")
        rem_txt = f" (remaining qty {rem:g})" if number(rem) is not None else ""
        if lang == "english":
            return f"Partial exit recorded for {inst}{rem_txt}. The remaining position is still open and under observation."
        return f"Sir, {inst} mein partial exit record ho gaya hai{rem_txt}. Baaki position abhi open hai aur observation mein hai."

    if etype in {"STOP_LOSS_TRIGGERED", "TARGET_TRIGGERED"}:
        kind_lbl = "Stop-loss" if "STOP_LOSS" in etype else "Target"
        if lang == "english":
            return f"{kind_lbl} trigger reported for {inst}. Please confirm once the exit fill is completed."
        return f"Sir, {inst} par {kind_lbl} trigger report hua hai. Exit fill confirm hone par main position closed mark karungi."

    if etype in {"MANUAL_EXIT", "POSITION_CLOSED", "STOP_LOSS_FILLED", "TARGET_FILLED"}:
        if lang == "english":
            return f"Exit recorded for {inst}. Position is now marked closed."
        return f"Sir, {inst} ka exit record ho gaya hai. Position ab closed mark hai."

    if etype == "POSITION_OPEN_CONFIRMED":
        if lang == "english":
            return f"Noted — {inst} remains open. Continuing to track structure and levels."
        return f"Sir, noted — {inst} position abhi open hai. Main structure aur levels track kar rahi hoon."

    if etype == "CHART_CORRECTION":
        if lang == "english":
            return "Correction noted. I have updated the chart instrument context and will base further analysis on the corrected instrument."
        return "Sir, correction note kar li hai. Main chart context ko update kar rahi hoon aur aage ki analysis sahi instrument par rakhungi."

    return f"Trading context updated for {inst}."


def build_corrective_fallback(violations: list[dict[str, str]], context: dict[str, Any], *, language: str = "hinglish") -> str:
    codes = {v["code"] for v in violations}
    open_positions = [p for p in (context.get("positions") or []) if p.get("is_open")]
    lang = (language or "hinglish").lower()

    if "sycophantic_unjustified_agreement" in codes:
        judgment = context.get("latest_judgment") or {}
        if judgment.get("response"):
            return judgment["response"]
        verdict = judgment.get("verdict") or "WAIT FOR CONFIRMATION"
        if lang == "english":
            return f"Evidence does not justify entering now (Verdict: {verdict}). Wait for objective confirmation and valid risk-reward."
        return f"Sir, available evidence is entry ko justify nahi karti (Verdict: {verdict}). Clear confirmation aur favorable risk-reward ka wait karna zaroori hai."

    if "option_confused_with_index" in codes:
        opt_charts = [c for c in (context.get("charts") or []) if c.get("instrument_type") in {"call_option", "put_option"}]
        label = opt_charts[0].get("instrument", "option premium") if opt_charts else "option premium"
        if lang == "english":
            return f"Correction: that is the {label} chart, not the underlying index chart. Updating analysis for the correct instrument."
        return f"Sir, correction: woh index chart nahi, {label} option premium chart hai. Main analysis ko correct instrument ke context mein update kar rahi hoon."

    if "trailing_sl_or_open_treated_as_closed" in codes or "unrealized_treated_as_realized" in codes:
        if open_positions:
            p = open_positions[0]
            if lang == "english":
                return f"Correction: {p['instrument']} is still open (trailing SL does not close the position or guarantee profit). P&L remains unrealized until exit."
            return f"Sir, correction: {p['instrument']} position abhi open hai. SL trail karne se trade close nahi hota aur profit guaranteed nahi hota; P&L abhi unrealized hai."

    if "redundant_entry_question" in codes and open_positions:
        p = open_positions[0]
        if p.get("data_source") != "broker_verified":
            return (
                f"Sir, aapne {p['instrument']} mein position open hone ki information di thi, lekin current broker status verify nahi ho pa raha. "
                "Main ise reported open position ke roop mein track kar rahi hoon."
            )
        return f"Sir, {p['instrument']} mein aapki position pehle se active open tracked hai."

    return "; ".join(v["detail"] for v in violations)
