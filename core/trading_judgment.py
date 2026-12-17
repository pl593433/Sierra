"""Independent, Evidence-Driven Trading Judgment Engine (No-Sycophancy Policy).

Evaluates trading opinions, entries, and assumptions independently against market
structure, registered strategy rules, configured risk limits, quantitative calibration,
and tentative behavioral risk markers. Distinguishes facts, observations,
competing interpretations, and validated forecasts.
"""

from __future__ import annotations

import re
from typing import Any

from core.trading_behavioral_awareness import TradingAwarenessEvaluator
from core.trading_intelligence import number
from core.trading_suggestions import (
    TradeSuggestionEngine,
    compute_quantitative_validation,
    generate_trade_suggestion,
)
from core.trading_visual import normalize_instrument_text

_THESIS_QUERY_RE = re.compile(
    r"\b(?:buy\s+kar|sell\s+kar|short\s+kar|long\s+kar|enter\s+kar|le\s+lun|kya\s+(?:lagta|karun)|"
    r"should\s+i\s+(?:buy|sell|enter|hold|short|average)|good\s+(?:trade|entry|setup)|agree\s+karti|"
    r"bullish|bearish|breakout|breakdown|confirm\s+kar|hold\s+karun|sure\s*shot|double\s+(?:qty|down)|"
    r"recover\s+loss|without\s+sl|bina\s+sl|overtrading)\b",
    re.I,
)
_USER_CORRECTION_ACK_RE = re.compile(r"\b(?:galat\s+tha|mistake|you\s+were\s+right|correction|sahi\s+tha\s+tumhara\s+pehle)\b", re.I)


def parse_trading_thesis(text: str, *, default_instrument: str | None = None) -> dict[str, Any]:
    """Extract user's proposed trading direction, instrument, confidence cues, and params."""
    raw = " ".join(str(text or "").split())
    low = raw.casefold()
    inst_info = normalize_instrument_text(raw)
    instrument = inst_info["instrument"] if inst_info.get("identified") else (default_instrument or "UNSPECIFIED")

    direction: str | None = None
    if re.search(r"\b(?:buy|long|bullish|call|ce|upar\s+jayega|breakout)\b", low):
        direction = "long"
    elif re.search(r"\b(?:sell|short|bearish|put|pe|neeche\s+(?:aayega|jayega)|breakdown)\b", low):
        direction = "short"

    sl_m = re.search(r"\b(?:sl|stop\s*loss)\b[^0-9]{0,12}(\d{1,7}(?:\.\d{1,2})?)\b", raw, re.I)
    tgt_m = re.search(r"\b(?:target|tgt|tp)\b[^0-9]{0,12}(\d{1,7}(?:\.\d{1,2})?)\b", raw, re.I)
    entry_m = re.search(r"(?:@|at|entry)\s*[:=]?\s*(\d{1,7}(?:\.\d{1,2})?)\b", raw, re.I)
    qty_m = re.search(r"\b(\d{1,5})\s*(?:qty|quantity|lots?|shares?)\b", raw, re.I)

    without_sl = bool(re.search(r"\b(?:without\s+sl|bina\s+sl|no\s+sl)\b", low))
    user_confident = bool(re.search(r"\b(?:sure\s*shot|100\s*%|pakka|definitely|guaranteed|lagta\s+hai\s+zaroor|confirm\s+kar\s+do)\b", low))
    is_thesis = bool(_THESIS_QUERY_RE.search(raw) or (direction and (sl_m or tgt_m or entry_m or "?" in raw or user_confident)))

    return {
        "is_trading_judgment_query": is_thesis,
        "raw_text": raw[:280],
        "instrument": instrument,
        "instrument_type": inst_info.get("instrument_type", "unknown"),
        "direction": direction,
        "entry_price": float(entry_m.group(1)) if entry_m else None,
        "stop_loss": float(sl_m.group(1)) if sl_m else None,
        "target": float(tgt_m.group(1)) if tgt_m else None,
        "quantity": float(qty_m.group(1)) if qty_m else None,
        "without_sl": without_sl,
        "user_confident": user_confident,
        "user_pointing_error": bool(_USER_CORRECTION_ACK_RE.search(raw)),
    }


def _build_competing_hypotheses(ana: dict[str, Any], cross: dict[str, Any]) -> dict[str, dict[str, Any]]:
    hist = ana.get("historical_context") or {}
    regime = hist.get("regime") or {}
    struct = ana.get("market_structure") or {}
    bo = ana.get("breakout_status") or {}
    closed = (ana.get("closed_candle") or {}).get("ohlcv") or {}
    sup = number(hist.get("support_20"))
    res = number(hist.get("resistance_20"))
    close = number(closed.get("close"))

    bull_for: list[str] = []
    bull_against: list[str] = []
    bear_for: list[str] = []
    bear_against: list[str] = []
    neutral_for: list[str] = []

    if regime.get("trend") == "up":
        bull_for.append("Completed-bar trend regime is up.")
        bear_against.append("Opposes active uptrend regime.")
    elif regime.get("trend") == "down":
        bear_for.append("Completed-bar trend regime is down.")
        bull_against.append("Opposes active downtrend regime.")
    else:
        neutral_for.append(f"Trend regime is '{regime.get('trend', 'unknown')}' (non-trending / unclear).")

    if struct.get("bias") == "bullish_hh_hl":
        bull_for.append("Swing sequence shows Higher Highs & Higher Lows.")
    elif struct.get("bias") == "bearish_lh_ll":
        bear_for.append("Swing sequence shows Lower Highs & Lower Lows.")

    if bo.get("confirmed_breakout") == "breakout":
        bull_for.append("Completed candle closed above 20-bar resistance.")
    elif bo.get("confirmed_breakout") == "breakdown":
        bear_for.append("Completed candle closed below 20-bar support.")
    if bo.get("intrabar_breakout"):
        neutral_for.append(f"Move ({bo['intrabar_breakout']}) is intrabar only; candle close still unconfirmed.")
        bull_against.append("Lacks closed-candle breakout confirmation.")
        bear_against.append("Lacks closed-candle breakdown confirmation.")
    if bo.get("false_breakout"):
        bear_for.append("Upside breakout rejection / failed follow-through observed.")
        bull_against.append("Recent breakout attempt failed back inside range.")
    if bo.get("false_breakdown"):
        bull_for.append("Downside breakdown rejection / failed follow-through observed.")
        bear_against.append("Recent breakdown attempt failed back inside range.")

    if close is not None and sup is not None and res is not None and sup <= close <= res:
        neutral_for.append(f"Price ({close:g}) remains inside {sup:g}–{res:g} consolidation range.")

    if (cross or {}).get("alignment") == "bullish_aligned":
        bull_for.append("Cross-chart observations show aligned index/call strength.")
    elif (cross or {}).get("alignment") == "bearish_aligned":
        bear_for.append("Cross-chart observations show bearish/put pressure.")

    return {
        "bullish": {"supporting": bull_for or ["No decisive completed-bar bullish edge yet."], "contradicting": bull_against},
        "bearish": {"supporting": bear_for or ["No decisive completed-bar bearish edge yet."], "contradicting": bear_against},
        "neutral": {"supporting": neutral_for or ["Monitor range boundaries and wait for confirmed close."]},
    }


def compose_independent_reply(
    *,
    verdict: str,
    agreement: str,
    instrument: str,
    challenged: list[str],
    contradictions: list[dict[str, Any]],
    confirmations: list[str],
    risk_warnings: list[str],
    behavioral_cues: list[dict[str, Any]],
    probability: dict[str, Any],
    revision_note: str | None = None,
    language: str = "hinglish",
) -> str:
    """Render calm, direct, zero-sugarcoating evidence-based judgment."""
    lang = (language or "hinglish").lower()
    rev_prefix = f"{revision_note} " if revision_note else ""

    if verdict == "INSUFFICIENT DATA":
        if lang == "english":
            return (
                f"{rev_prefix}I cannot validate this trade on {instrument}: required live/completed market data or chart verification is missing or stale. "
                "No trade is a valid decision when evidence is incomplete."
            )
        return (
            f"{rev_prefix}Sir, main {instrument} par abhi trade validate nahi kar sakti kyunki verified chart/market data missing ya stale hai. "
            "Evidence ke bina no-trade hi sahi decision hai."
        )

    reasons: list[str] = []
    if contradictions:
        reasons.append(contradictions[0]["detail"])
    if challenged and not any(challenged[0] in r for r in reasons):
        reasons.append(challenged[0])
    if confirmations:
        reasons.append(confirmations[0])
    if risk_warnings:
        reasons.append(risk_warnings[0])
    beh_str = ""
    if behavioral_cues:
        c0 = behavioral_cues[0]
        beh_str = f" Tentative observation: {c0['pattern'].replace('_', ' ')} risk ({c0['trading_consequence']})."

    prob_note = ""
    if probability.get("status") == "ESTIMATED" and probability.get("probability") is not None:
        prob_note = f" Historical sample (n={probability['sample_size']}): {probability['probability']:.0%}, CI {probability.get('uncertainty_95')}."
    else:
        prob_note = " Reliable statistical probability unavailable (n < 30)."

    reason_text = " ".join(reasons[:2])

    if verdict in {"AVOID TRADE", "HIGH RISK", "WAIT FOR CONFIRMATION"} or agreement == "disagree":
        if lang == "english":
            return (
                f"{rev_prefix}I disagree with entering {instrument} right now (Verdict: {verdict}). "
                f"{reason_text}{beh_str}{prob_note} No trade is a valid decision until criteria are objectively met."
            ).strip()
        return (
            f"{rev_prefix}Sir, main is entry ({instrument}) se agree nahi karti — verdict: {verdict}. "
            f"{reason_text}{beh_str}{prob_note} Jab tak clear confirmation aur favorable risk-reward na mile, no-trade hi disciplined decision hai."
        ).strip()

    # VALID SETUP: still calm, zero exaggeration, explicitly notes invalidation/uncertainty
    if lang == "english":
        return (
            f"{rev_prefix}Available evidence supports {instrument} as a {verdict}, subject to pre-defined stop-loss and risk limits.{prob_note} "
            "No setup is guaranteed — monitor invalidation objectively."
        ).strip()
    return (
        f"{rev_prefix}Sir, available evidence {instrument} par {verdict} dikha rahi hai, lekin strict stop-loss aur configured risk limits follow karna zaroori hai.{prob_note} "
        "Koi bhi setup guaranteed nahi hota; invalidation par exit zaroori rahega."
    ).strip()


def evaluate_trading_decision(
    proposal_or_text: str | dict[str, Any],
    context: dict[str, Any],
    *,
    strategy: dict[str, Any] | None = None,
    risk_limits: dict[str, Any] | None = None,
    quantitative: dict[str, Any] | None = None,
    evaluator: TradingAwarenessEvaluator | None = None,
    suggestion_engine: TradeSuggestionEngine | None = None,
    prior_verdicts: dict[str, dict[str, Any]] | None = None,
    historical_trades: list[dict[str, Any]] | None = None,
    language: str | None = None,
    preferences: dict[str, Any] | None = None,
    now: int | None = None,
) -> dict[str, Any]:
    """Evaluate a trading decision/opinion independently without sycophancy."""
    eval_obj = evaluator or TradingAwarenessEvaluator()
    ctx = context or {}
    lang = language or str(ctx.get("language") or "hinglish")

    analyses = ctx.get("analyses") or {}
    default_inst = next(iter(analyses.keys()), None) or (
        next((c.get("instrument") for c in (ctx.get("charts") or []) if c.get("instrument")), None)
    )

    if isinstance(proposal_or_text, str):
        parsed = parse_trading_thesis(proposal_or_text, default_instrument=default_inst)
        user_text = proposal_or_text
        prop = {
            "instrument": parsed["instrument"],
            "instrument_type": parsed["instrument_type"],
            "direction": parsed["direction"],
            "entry_price": parsed["entry_price"],
            "stop_loss": parsed["stop_loss"],
            "target": parsed["target"],
            "quantity": parsed["quantity"],
            "without_sl": parsed["without_sl"],
            "user_confident": parsed["user_confident"],
            "user_pointing_error": parsed["user_pointing_error"],
        }
    else:
        prop = dict(proposal_or_text or {})
        user_text = str(prop.get("rationale") or "")
        prop.setdefault("instrument", default_inst or "UNSPECIFIED")

    inst = prop.get("instrument") or "UNSPECIFIED"
    ana = analyses.get(inst) or {}
    if not ana and inst != "UNSPECIFIED" and analyses:
        req_norm = normalize_instrument_text(inst)
        req_key = req_norm.get("canonical_key")
        req_type = req_norm.get("instrument_type")
        if req_key:
            for k, candidate_ana in analyses.items():
                cand_norm = normalize_instrument_text(k)
                if cand_norm.get("canonical_key") == req_key and cand_norm.get("instrument_type") == req_type:
                    ana = candidate_ana
                    break
    if not ana and inst == "UNSPECIFIED" and len(analyses) == 1:
        ana = next(iter(analyses.values()), {})
    # Never evaluate an option/specific instrument using spot index bars when its own bars are absent!
    tf = prop.get("timeframe") or ana.get("timeframe") or "5m"
    freshness = str(ana.get("data_freshness") or ctx.get("overall_freshness") or "unknown")

    closed_ohlc = (ana.get("closed_candle") or {}).get("ohlcv") or {}
    if prop.get("entry_price") is None and closed_ohlc.get("close") is not None:
        prop["entry_price"] = closed_ohlc["close"]

    strategy_results = prop.get("strategy_results") or []
    awareness = eval_obj.assess_all(
        user_text=user_text,
        proposal=prop,
        context=ctx,
        analysis=ana,
        strategy_results=strategy_results,
        risk_limits=risk_limits,
        preferences=preferences,
        now=now,
    )

    quant = quantitative or (
        compute_quantitative_validation(
            historical_trades=historical_trades,
            regime_label=f"{(awareness['market'].get('regime') or {}).get('trend', 'unknown')}/{(awareness['market'].get('regime') or {}).get('volatility', 'unknown')}",
            timeframe=tf,
            rr=(awareness["risk"] or {}).get("risk_reward_ratio"),
            now=now,
        )
        if historical_trades
        else ctx.get("probabilities")
    )

    suggestion = generate_trade_suggestion(
        instrument=inst,
        timeframe=tf,
        analysis=ana,
        strategy=strategy,
        strategy_signal=strategy_results[0] if strategy_results else prop.get("strategy_signal"),
        awareness=awareness,
        quant=quant,
        data_freshness=freshness,
        risk_limits=risk_limits,
        now=now,
    )

    verdict = suggestion["verdict"]
    challenged: list[str] = []

    if prop.get("without_sl") or (prop.get("direction") and prop.get("stop_loss") is None and (not strategy or strategy.get("stop") is None)):
        challenged.append("No objective stop-loss/invalidation price is defined for this trade.")
        if verdict == "VALID SETUP":
            verdict = "HIGH RISK"
    if prop.get("user_confident") and verdict != "VALID SETUP":
        challenged.append("Confidence alone does not override missing strategy confirmations or opposing market evidence.")
    if prop.get("direction") and (ana.get("breakout_status") or {}).get("intrabar_breakout") and not (ana.get("breakout_status") or {}).get("confirmed_breakout"):
        challenged.append("Breakout/breakdown is only intrabar right now; completed candle close is still pending.")
        if verdict == "VALID SETUP":
            verdict = "WAIT FOR CONFIRMATION"
    if (awareness["risk"] or {}).get("risk_breach"):
        challenged.append("Trade parameters violate favorable risk-reward or configured position-risk thresholds.")
        if verdict == "VALID SETUP":
            verdict = "HIGH RISK"
    if awareness["behavioral"]["count"] > 0:
        for cue in awareness["behavioral"]["cues"]:
            if cue["pattern"] in {"fomo", "revenge_trading", "loss_aversion", "impulsive_entry", "confirmation_bias"}:
                challenged.append(f"Possible {cue['pattern'].replace('_', ' ')} cue: {cue['trading_consequence']}")
                if verdict == "VALID SETUP":
                    verdict = "HIGH RISK"

    # Determine agreement vs disagreement cleanly
    user_dir = (prop.get("direction") or "").lower()
    if verdict == "INSUFFICIENT DATA":
        agreement = "insufficient_evidence"
    elif user_dir and user_dir != suggestion["directional_bias"] and suggestion["directional_bias"] != "neutral":
        agreement = "disagree"
        if verdict == "VALID SETUP":
            verdict = "AVOID TRADE"
    elif verdict in {"AVOID TRADE", "HIGH RISK"}:
        agreement = "disagree"
    elif verdict == "WAIT FOR CONFIRMATION":
        agreement = "disagree" if user_dir else "conditional_wait"
    else:
        agreement = "agree"

    suggestion["verdict"] = verdict

    # Revision & self-correction awareness across sequential checks
    revision_note = None
    conclusion_revised = False
    prior_map = prior_verdicts if prior_verdicts is not None else {}
    prev = prior_map.get(inst)
    if prop.get("user_pointing_error"):
        revision_note = "Acknowledged: re-evaluating from current verified evidence and updating prior conclusion cleanly."
        conclusion_revised = True
    elif prev and prev.get("verdict") != verdict:
        conclusion_revised = True
        revision_note = f"Updated conclusion on {inst}: changed from '{prev.get('verdict')}' to '{verdict}' based on new market/context evidence."
    prior_map[inst] = {"verdict": verdict, "timestamp": suggestion["timestamp"], "bias": suggestion["directional_bias"]}

    if suggestion_engine is not None and inst != "UNSPECIFIED":
        try:
            suggestion_engine.record_suggestion(suggestion, now=now)
        except Exception:
            pass

    hypotheses = _build_competing_hypotheses(ana, ctx.get("cross_chart") or {})
    facts = [
        f"Instrument: {inst} ({tf}), freshness={freshness}",
        f"Closed OHLCV close={closed_ohlc.get('close')}, support={awareness['market'].get('support')}, resistance={awareness['market'].get('resistance')}",
        f"Regime: {suggestion['market_regime']}, risk_limits_configured={awareness['risk']['risk_limits_configured']}",
    ]
    observations = [
        f"Market structure: {awareness['market'].get('structure')}; setup={awareness['opportunity'].get('setup_status')}",
        f"Temporal: venue={awareness['temporal']['venue']}, market_open={awareness['temporal']['market_open']}",
        *(awareness["risk"].get("warnings") or []),
    ]

    response = compose_independent_reply(
        verdict=verdict,
        agreement=agreement,
        instrument=inst,
        challenged=challenged,
        contradictions=awareness["contradictions"],
        confirmations=suggestion["confirmation_conditions"],
        risk_warnings=awareness["risk"].get("warnings") or [],
        behavioral_cues=awareness["behavioral"].get("cues") or [],
        probability=suggestion["probability_estimate"],
        revision_note=revision_note,
        language=lang,
    )

    return {
        "read_only": True,
        "broker_action_taken": False,
        "instrument": inst,
        "timeframe": tf,
        "verdict": verdict,
        "agreement_with_user": agreement,
        "no_trade_valid": suggestion["no_trade_valid"],
        "conclusion_revised": conclusion_revised,
        "revision_note": revision_note,
        "facts": facts,
        "observations": observations,
        "competing_hypotheses": hypotheses,
        "forecasts": suggestion["probability_estimate"],
        "challenged_assumptions": challenged,
        "contradictions": awareness["contradictions"],
        "behavioral": awareness["behavioral"],
        "risk": awareness["risk"],
        "temporal": awareness["temporal"],
        "self_awareness": awareness["self_awareness"],
        "suggestion": suggestion,
        "response": response,
    }
