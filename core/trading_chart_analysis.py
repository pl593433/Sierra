"""Independent, multi-chart, multi-timeframe technical and structural chart analysis.

Reuses ``core.trading_intelligence.chart``, ``core.strategy_engine`` primitives,
and ``core.trading_intrabar`` without duplicating quantitative logic or inventing
OHLC values from pixels.
"""

from __future__ import annotations

import math
from typing import Any

from core.strategy_engine import (
    causal_swings,
    cluster_sr_levels,
    compute_indicators,
    detect_breakout_retest,
    detect_liquidity_sweep,
    parse_bars,
)
from core.trading_intelligence import TIMEFRAMES, chart as base_chart, number, personal
from core.trading_intrabar import anticipate as intrabar_anticipate


def _candle_character(row: list[float]) -> dict[str, Any]:
    _, o, h, low, c, v = row[:6]
    span = max(0.0, h - low)
    body = abs(c - o)
    upper_wick = max(0.0, h - max(o, c))
    lower_wick = max(0.0, min(o, c) - low)
    direction = "bullish" if c > o else "bearish" if c < o else "doji"
    body_ratio = (body / span) if span > 0 else 0.0
    closing_strength = ((c - low) / span) if span > 0 else None
    signals: list[str] = []
    if span > 0 and body_ratio <= 0.12:
        signals.append("doji / indecision")
    if body > 0 and lower_wick >= 2.0 * body and upper_wick <= body:
        signals.append("bullish rejection / hammer-like lower wick")
    if body > 0 and upper_wick >= 2.0 * body and lower_wick <= body:
        signals.append("bearish rejection / shooting-star upper wick")
    if body_ratio >= 0.70 and direction == "bullish":
        signals.append("strong bullish body")
    elif body_ratio >= 0.70 and direction == "bearish":
        signals.append("strong bearish body")
    return {
        "direction": direction,
        "body": body,
        "range": span,
        "body_ratio": round(body_ratio, 4),
        "upper_wick": upper_wick,
        "lower_wick": lower_wick,
        "closing_strength": round(closing_strength, 4) if closing_strength is not None else None,
        "signals": signals,
    }


def _market_structure(swings: dict[str, list[dict]], last_close: float) -> dict[str, Any]:
    highs = swings.get("highs") or []
    lows = swings.get("lows") or []
    high_seq = []
    for a, b in zip(highs[-3:], highs[-2:]):
        if b["price"] > a["price"]:
            high_seq.append("HH")
        elif b["price"] < a["price"]:
            high_seq.append("LH")
        else:
            high_seq.append("EH")
    low_seq = []
    for a, b in zip(lows[-3:], lows[-2:]):
        if b["price"] > a["price"]:
            low_seq.append("HL")
        elif b["price"] < a["price"]:
            low_seq.append("LL")
        else:
            low_seq.append("EL")

    last_hh_lh = high_seq[-1] if high_seq else None
    last_hl_ll = low_seq[-1] if low_seq else None
    if last_hh_lh == "HH" and last_hl_ll == "HL":
        bias = "bullish (HH/HL)"
    elif last_hh_lh == "LH" and last_hl_ll == "LL":
        bias = "bearish (LH/LL)"
    elif last_hh_lh in {"HH", "LH"} and last_hl_ll in {"HL", "LL"}:
        bias = "transitioning / mixed"
    else:
        bias = "insufficient_swings"

    recent_swing_high = highs[-1]["price"] if highs else None
    recent_swing_low = lows[-1]["price"] if lows else None
    bos_state = "none"
    if recent_swing_high is not None and last_close > recent_swing_high:
        bos_state = "bullish_structure_break"
    elif recent_swing_low is not None and last_close < recent_swing_low:
        bos_state = "bearish_structure_break"

    return {
        "swing_highs": highs[-4:],
        "swing_lows": lows[-4:],
        "high_sequence": high_seq,
        "low_sequence": low_seq,
        "last_high_label": last_hh_lh,
        "last_low_label": last_hl_ll,
        "bias": bias,
        "structure_break": bos_state,
    }


def _interpret_indicators(facts: dict[str, Any], regime: dict[str, Any]) -> dict[str, Any]:
    close = number(facts.get("close"))
    ema = number(facts.get("ema"))
    sma = number(facts.get("sma"))
    vwap = number(facts.get("vwap_proxy"))
    rsi = number(facts.get("rsi"))
    adx = number(facts.get("adx"))
    macd = number(facts.get("macd"))
    macd_sig = number(facts.get("macd_signal"))
    bb_up = number(facts.get("bollinger_upper"))
    bb_lo = number(facts.get("bollinger_lower"))

    notes: list[str] = []
    if close is not None and ema is not None:
        notes.append(f"close {'above' if close > ema else 'below' if close < ema else 'at'} EMA")
    if close is not None and vwap is not None:
        notes.append(f"close {'above' if close > vwap else 'below' if close < vwap else 'at'} VWAP proxy")
    rsi_state = "unavailable"
    if rsi is not None:
        rsi_state = "overbought" if rsi >= 70 else "oversold" if rsi <= 30 else "bullish_zone" if rsi >= 55 else "bearish_zone" if rsi <= 45 else "neutral"
        notes.append(f"RSI {rsi:.1f} ({rsi_state})")
    macd_state = "unavailable"
    if macd is not None and macd_sig is not None:
        macd_state = "bullish" if macd > macd_sig else "bearish" if macd < macd_sig else "flat"
        notes.append(f"MACD {macd_state} vs signal")
    adx_state = "unavailable"
    if adx is not None:
        adx_state = "trending" if adx >= 25 else "weak_or_ranging" if adx < 18 else "moderate"
    bb_state = "unavailable"
    if close is not None and bb_up is not None and bb_lo is not None:
        bb_state = "above_upper_band" if close > bb_up else "below_lower_band" if close < bb_lo else "inside_bands"

    return {
        "ema_relation": ("above" if close > ema else "below") if (close is not None and ema is not None) else "unavailable",
        "sma_relation": ("above" if close > sma else "below") if (close is not None and sma is not None) else "unavailable",
        "vwap_relation": ("above" if close > vwap else "below") if (close is not None and vwap is not None) else "unavailable",
        "rsi_state": rsi_state,
        "macd_state": macd_state,
        "adx_state": adx_state,
        "bollinger_state": bb_state,
        "volatility_regime": regime.get("volatility", "unknown"),
        "squeeze": regime.get("squeeze"),
        "summary": notes,
    }


def _classify_setup_lifecycle(
    *,
    usable: bool,
    strategy_signal: dict[str, Any] | None,
    anticipation: dict[str, Any] | None,
    events: list[str],
    intrabar_break: str | None,
) -> dict[str, Any]:
    """Distinguish potential, developing, confirmed, and invalidated setups."""
    if strategy_signal:
        state = strategy_signal.get("state", "no setup")
        mapped = {
            "strategy confirmed": "confirmed_setup",
            "invalidated": "invalidated_setup",
            "risk rejected": "invalidated_setup",
            "expired": "invalidated_setup",
            "missed setup": "invalidated_setup",
            "developing setup": "developing_setup",
            "confirmation pending": "potential_setup",
            "potential setup": "potential_setup",
        }.get(state, "no_setup")
        return {
            "setup_status": mapped,
            "raw_strategy_state": state,
            "source": "completed_bar_strategy" if usable else "unusable_or_stale_bars",
            "confirmed_breakout": "breakout" in events or "breakdown" in events,
            "intrabar_breakout": intrabar_break,
        }
    if anticipation:
        astate = anticipation.get("state", "watching")
        mapped = (
            "invalidated_setup" if astate in {"provisional invalidation", "provisional risk exceeded"}
            else "developing_setup" if astate in {"approaching confirmation", "developing conditions"}
            else "potential_setup"
        )
        return {
            "setup_status": mapped,
            "raw_strategy_state": astate,
            "source": "developing_candle_provisional",
            "confirmed_breakout": False,
            "intrabar_breakout": intrabar_break,
        }
    if "breakout" in events or "breakdown" in events:
        status = "confirmed_setup" if usable else "potential_setup"
    elif intrabar_break or any("retest" in e or "rejection" in e for e in events):
        status = "potential_setup"
    else:
        status = "no_setup"
    return {
        "setup_status": status,
        "raw_strategy_state": None,
        "source": "price_structure",
        "confirmed_breakout": usable and ("breakout" in events or "breakdown" in events),
        "intrabar_breakout": intrabar_break,
    }


def analyze_instrument_chart(
    instrument: str,
    *,
    timeframe: str = "5m",
    closed_bars: list[list[float]] | None = None,
    developing_candle: dict[str, Any] | None = None,
    developing_points: list[Any] | None = None,
    visual_panel: dict[str, Any] | None = None,
    strategy: dict[str, Any] | None = None,
    candle_close_epoch: int | None = None,
    data_usable: bool = True,
    data_freshness: str = "recent completed bars",
    historical_only: bool = False,
) -> dict[str, Any]:
    """Produce a complete, provenance-labelled analysis for one instrument chart."""
    analysis: dict[str, Any] = {
        "instrument": instrument,
        "timeframe": timeframe,
        "data_freshness": data_freshness,
        "numerical_available": False,
        "candle_lifecycle": "unknown",
        "closed_candle": None,
        "forming_candle": None,
        "historical_context": None,
        "market_structure": None,
        "support_resistance": [],
        "breakout_status": {"confirmed_breakout": None, "intrabar_breakout": None, "retest": None, "false_breakout": None},
        "liquidity": None,
        "momentum": None,
        "volatility": None,
        "volume": None,
        "indicators": None,
        "setup": None,
        "visual_supplement": None,
        "limitations": [],
    }

    if visual_panel is not None:
        ident = visual_panel.get("identity") or {}
        analysis["visual_supplement"] = {
            "chart_type": ident.get("chart_type", "unknown"),
            "visible_indicators": ident.get("indicators", []),
            "displayed_price": ident.get("displayed_price"),
            "price_scale_status": (ident.get("price_scale") or {}).get("status", "uncalibrated"),
            "spatial_location": visual_panel.get("spatial_location"),
            "partially_obscured": bool(visual_panel.get("partially_obscured")),
            "pixel_geometry": visual_panel.get("geometry") or {},
            "note": "Visual geometry is supplemental only; exact OHLC is never fabricated from pixels.",
        }

    if not closed_bars or len(closed_bars) < 2:
        analysis["limitations"].append("Verified closed OHLCV bars are unavailable for numerical analysis.")
        if developing_candle:
            analysis["candle_lifecycle"] = "forming_candle_only"
            analysis["forming_candle"] = developing_candle
        return analysis

    analysis["numerical_available"] = True
    analysis["candle_lifecycle"] = "historical_candle" if historical_only else ("forming_and_closed" if developing_candle else "closed_candle")

    base = base_chart(closed_bars)
    facts = base["facts"]
    bars_obj = parse_bars([row[:6] for row in closed_bars])
    swings = causal_swings(bars_obj.highs, bars_obj.lows)
    sr_clusters = cluster_sr_levels(bars_obj, len(bars_obj) - 1) if len(bars_obj) >= 6 else []
    support = facts["support"]
    resistance = facts["resistance"]
    bo_retest = detect_breakout_retest(bars_obj, resistance, support, len(bars_obj) - 1) if len(bars_obj) >= 3 else {"event": "none"}
    liq_levels = [c["level"] for c in sr_clusters[:4]] or [resistance, support]
    liquidity = detect_liquidity_sweep(bars_obj, liq_levels, len(bars_obj) - 1)

    last_candle_char = _candle_character(closed_bars[-1])
    structure = _market_structure(swings, facts["close"])
    ind_interp = _interpret_indicators(facts, base["regime"])

    # Momentum across recent 3 closed bars
    roc_3 = None
    if len(closed_bars) >= 4 and closed_bars[-4][4] > 0:
        roc_3 = (closed_bars[-1][4] / closed_bars[-4][4] - 1.0) * 100.0
    consec_bull = 0
    for row in reversed(closed_bars[-5:]):
        if row[4] > row[1]:
            consec_bull += 1
        else:
            break
    consec_bear = 0
    for row in reversed(closed_bars[-5:]):
        if row[4] < row[1]:
            consec_bear += 1
        else:
            break

    # Intrabar forming candle & intrabar breakout distinction
    intrabar_break: str | None = None
    if developing_candle and not historical_only:
        cur_p = number((developing_candle.get("observed_ohlc") or {}).get("close"))
        if cur_p is not None:
            if cur_p > resistance:
                intrabar_break = f"intrabar_breakout_above_{resistance:g}_unconfirmed"
            elif cur_p < support:
                intrabar_break = f"intrabar_breakdown_below_{support:g}_unconfirmed"
        analysis["forming_candle"] = {
            "status": "forming_candle",
            "observed_ohlc": developing_candle.get("observed_ohlc"),
            "body": developing_candle.get("body"),
            "upper_wick": developing_candle.get("upper_wick"),
            "lower_wick": developing_candle.get("lower_wick"),
            "velocity_per_second": developing_candle.get("velocity_per_second"),
            "acceleration_per_second2": developing_candle.get("acceleration_per_second2"),
            "seconds_remaining": developing_candle.get("seconds_remaining"),
            "stream_coverage_pass": developing_candle.get("stream_coverage_pass"),
        }

    # Optional personal strategy & anticipation
    strat_signal = None
    anticipation = None
    if strategy is not None:
        stamp = candle_close_epoch or (int(closed_bars[-1][0]) + TIMEFRAMES.get(timeframe, 300))
        strat_signal = personal(strategy, facts, base["regime"], stamp, usable=data_usable and not historical_only, timeframe=timeframe)
        if developing_candle and developing_points is not None and not historical_only:
            anticipation = intrabar_anticipate(strategy, developing_candle, base, developing_points, timeframe=timeframe)

    confirmed_bo = None
    if "breakout" in base["events"] or bo_retest.get("event") == "breakout":
        confirmed_bo = f"confirmed_breakout_above_{resistance:g}"
    elif "breakdown" in base["events"] or bo_retest.get("event") == "breakdown":
        confirmed_bo = f"confirmed_breakdown_below_{support:g}"

    false_bo = None
    if any("rejection" in e or "failed" in e for e in base["events"]) or bo_retest.get("event") == "false_breakout":
        false_bo = bo_retest if bo_retest.get("event") == "false_breakout" else [e for e in base["events"] if "rejection" in e or "failed" in e]

    retest_info = None
    if any("retest" in e for e in base["events"]) or bo_retest.get("event") in {"retest_confirmed", "post_breakout_hold"}:
        retest_info = bo_retest if bo_retest.get("event") != "none" else [e for e in base["events"] if "retest" in e]

    vol_val = facts.get("volume")
    rel_vol = facts.get("relative_volume")
    analysis.update({
        "closed_candle": {
            "status": "historical_candle" if historical_only else "closed_candle",
            "timestamp": int(closed_bars[-1][0]),
            "ohlcv": {
                "open": facts["open"],
                "high": facts["high"],
                "low": facts["low"],
                "close": facts["close"],
                "volume": vol_val,
            },
            "pattern": base["pattern"],
            "structure": last_candle_char,
            "opening_gap": base["opening_gap"],
        },
        "historical_context": {
            "sample_size": len(closed_bars),
            "support_20": support,
            "resistance_20": resistance,
            "regime": base["regime"],
        },
        "market_structure": structure,
        "support_resistance": sr_clusters[:6] or [
            {"level": support, "role": "support", "source": "20-bar low"},
            {"level": resistance, "role": "resistance", "source": "20-bar high"},
        ],
        "breakout_status": {
            "confirmed_breakout": confirmed_bo,
            "intrabar_breakout": intrabar_break,
            "retest": retest_info,
            "false_breakout": false_bo,
            "rejection_events": [e for e in base["events"] if "rejection" in e],
        },
        "liquidity": {
            "sweep": liquidity,
            "recent_swing_highs": swings["highs"][-3:],
            "recent_swing_lows": swings["lows"][-3:],
        },
        "momentum": {
            "roc_3_bars_pct": round(roc_3, 4) if roc_3 is not None else None,
            "consecutive_bullish_bars": consec_bull,
            "consecutive_bearish_bars": consec_bear,
            "closing_strength": last_candle_char["closing_strength"],
            "intrabar_velocity": (developing_candle or {}).get("velocity_per_second"),
        },
        "volatility": {
            "atr": facts.get("atr"),
            "atr_pct": round(100.0 * facts["atr"] / facts["close"], 4) if facts.get("atr") and facts["close"] else None,
            "regime": base["regime"].get("volatility", "unknown"),
            "squeeze": base["regime"].get("squeeze"),
        },
        "volume": {
            "latest_closed_volume": vol_val,
            "relative_volume": rel_vol,
            "oi": facts.get("oi"),
            "oi_change": facts.get("oi_change"),
            "available": vol_val is not None and vol_val > 0,
        },
        "indicators": ind_interp,
        "setup": _classify_setup_lifecycle(
            usable=data_usable and not historical_only,
            strategy_signal=strat_signal,
            anticipation=anticipation,
            events=base["events"],
            intrabar_break=intrabar_break,
        ),
        "strategy_signal": strat_signal,
        "intrabar_anticipation": anticipation,
    })
    return analysis


def multi_timeframe_summary(analyses_by_tf: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Compare trend and structure across multiple timeframes of one instrument."""
    trends = {}
    biases = {}
    for tf, item in analyses_by_tf.items():
        if not item.get("numerical_available"):
            continue
        hist = item.get("historical_context") or {}
        struct = item.get("market_structure") or {}
        trends[tf] = (hist.get("regime") or {}).get("trend", "unknown")
        biases[tf] = struct.get("bias", "unknown")
    known = [v for v in trends.values() if v != "unknown"]
    alignment = "aligned" if len(known) >= 2 and len(set(known)) == 1 else "mixed" if len(known) >= 2 else "single_or_unavailable"
    return {
        "timeframes_analyzed": list(analyses_by_tf.keys()),
        "trends": trends,
        "structure_biases": biases,
        "alignment": alignment,
    }
