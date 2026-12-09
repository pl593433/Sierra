"""Category B: Smart Money Concepts and ICT Research Strategies (B01–B20)."""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from core.strategy_engine import (
    BarSeries,
    build_signal,
    causal_swings,
    compute_indicators,
    ctx_meta,
    data_required_signal,
    detect_liquidity_sweep,
    detect_market_regime,
    hypothetical_risk,
    parse_bars,
    session_mask,
)


def _atr(ind: dict[str, np.ndarray], bars: BarSeries, idx: int) -> float:
    v = float(ind["atr_wilder"][idx]) if math.isfinite(ind["atr_wilder"][idx]) else float(np.mean(bars.highs[: idx + 1] - bars.lows[: idx + 1]))
    return max(v, 1e-9)


def _detect_fvgs(bars: BarSeries, idx: int, min_gap_atr: float, atr: float) -> tuple[list[dict], list[dict]]:
    bull_fvgs: list[dict] = []
    bear_fvgs: list[dict] = []
    for i in range(2, idx):
        # Bullish FVG: bar i-2 high < bar i low
        if bars.highs[i - 2] < bars.lows[i]:
            gap_lo, gap_hi = float(bars.highs[i - 2]), float(bars.lows[i])
            if (gap_hi - gap_lo) >= min_gap_atr * atr:
                ce = 0.5 * (gap_lo + gap_hi)
                broken = bool(np.any(bars.closes[i + 1 : idx] < gap_lo))
                bull_fvgs.append({"low": gap_lo, "high": gap_hi, "ce": ce, "idx": i, "broken": broken})
        # Bearish FVG: bar i-2 low > bar i high
        if bars.lows[i - 2] > bars.highs[i]:
            gap_lo, gap_hi = float(bars.highs[i]), float(bars.lows[i - 2])
            if (gap_hi - gap_lo) >= min_gap_atr * atr:
                ce = 0.5 * (gap_lo + gap_hi)
                broken = bool(np.any(bars.closes[i + 1 : idx] > gap_hi))
                bear_fvgs.append({"low": gap_lo, "high": gap_hi, "ce": ce, "idx": i, "broken": broken})
    return bull_fvgs, bear_fvgs


def _detect_order_blocks(bars: BarSeries, idx: int, disp_atr: float, atr: float, variant: str = "wick_and_body") -> tuple[list[dict], list[dict]]:
    bull_obs: list[dict] = []
    bear_obs: list[dict] = []
    for i in range(1, max(1, idx - 1)):
        body_next = float(bars.closes[i + 1] - bars.opens[i + 1])
        # Bullish OB: last down candle before strong bullish displacement
        if bars.closes[i] < bars.opens[i] and body_next >= disp_atr * atr:
            lo = float(bars.lows[i])
            hi = float(bars.highs[i]) if variant == "wick_and_body" else float(bars.opens[i])
            mitigated = bool(np.any(bars.lows[i + 2 : idx] <= hi))
            invalidated = bool(np.any(bars.closes[i + 2 : idx] < lo))
            bull_obs.append({"low": lo, "high": hi, "idx": i, "mitigated": mitigated, "invalidated": invalidated})
        # Bearish OB: last up candle before strong bearish displacement
        if bars.closes[i] > bars.opens[i] and -body_next >= disp_atr * atr:
            hi = float(bars.highs[i])
            lo = float(bars.lows[i]) if variant == "wick_and_body" else float(bars.opens[i])
            mitigated = bool(np.any(bars.highs[i + 2 : idx] >= lo))
            invalidated = bool(np.any(bars.closes[i + 2 : idx] > hi))
            bear_obs.append({"low": lo, "high": hi, "idx": i, "mitigated": mitigated, "invalidated": invalidated})
    return bull_obs, bear_obs


def _structure_events(bars: BarSeries, idx: int, variant: str = "close", left: int = 2, right: int = 2) -> dict[str, Any]:
    sw = causal_swings(bars.highs[: idx + 1], bars.lows[: idx + 1], left=left, right=right)
    shs = [s for s in sw["highs"] if s["confirmed_at"] < idx]
    sls = [s for s in sw["lows"] if s["confirmed_at"] < idx]
    if not shs or not sls:
        return {"bos": None, "choch": None, "trend": "unknown", "last_sh": None, "last_sl": None}

    last_sh = shs[-1]["price"]
    last_sl = sls[-1]["price"]
    trend = "unknown"
    if len(shs) >= 2 and len(sls) >= 2:
        if shs[-1]["price"] > shs[-2]["price"] and sls[-1]["price"] > sls[-2]["price"]:
            trend = "uptrend"
        elif shs[-1]["price"] < shs[-2]["price"] and sls[-1]["price"] < sls[-2]["price"]:
            trend = "downtrend"

    ref_hi = float(bars.closes[idx]) if variant == "close" else float(bars.highs[idx])
    ref_lo = float(bars.closes[idx]) if variant == "close" else float(bars.lows[idx])
    prev_hi = float(bars.closes[idx - 1]) if variant == "close" else float(bars.highs[idx - 1])
    prev_lo = float(bars.closes[idx - 1]) if variant == "close" else float(bars.lows[idx - 1])

    bull_break = ref_hi > last_sh and prev_hi <= last_sh
    bear_break = ref_lo < last_sl and prev_lo >= last_sl
    bos = "bullish_bos" if bull_break and trend != "downtrend" else "bearish_bos" if bear_break and trend != "uptrend" else None
    choch = "bullish_choch" if bull_break and trend == "downtrend" else "bearish_choch" if bear_break and trend == "uptrend" else None
    return {"bos": bos, "choch": choch, "trend": trend, "last_sh": last_sh, "last_sl": last_sl}


def _eval_b01(bars: BarSeries, idx: int, ind: dict[str, np.ndarray], params: dict[str, Any]) -> dict[str, Any]:
    atr = _atr(ind, bars, idx)
    disp = float(params.get("displacement_atr", 1.3))
    variant = str(params.get("variant", "wick_and_body"))
    bull_obs, bear_obs = _detect_order_blocks(bars, idx, disp, atr, variant=variant)
    c = float(bars.closes[idx])
    for ob in reversed(bull_obs):
        if not ob["invalidated"] and not ob["mitigated"] and float(bars.lows[idx]) <= ob["high"] and c >= ob["low"]:
            return {"state": "CONFIRMED", "dir": "long", "observed": [f"Price mitigated bullish order block [{ob['low']:.4f}, {ob['high']:.4f}]"], "missing": [], "levels": {"ob_low": ob["low"], "ob_high": ob["high"], "entry_ref": c}, "invalidation": ob["low"] - 0.15 * atr, "support": ["Unmitigated bullish OB with prior displacement"], "contra": []}
    for ob in reversed(bear_obs):
        if not ob["invalidated"] and not ob["mitigated"] and float(bars.highs[idx]) >= ob["low"] and c <= ob["high"]:
            return {"state": "CONFIRMED", "dir": "short", "observed": [f"Price mitigated bearish order block [{ob['low']:.4f}, {ob['high']:.4f}]"], "missing": [], "levels": {"ob_low": ob["low"], "ob_high": ob["high"], "entry_ref": c}, "invalidation": ob["high"] + 0.15 * atr, "support": ["Unmitigated bearish OB with prior displacement"], "contra": []}
    active = [o for o in bull_obs + bear_obs if not o["invalidated"] and not o["mitigated"]]
    if active:
        return {"state": "DEVELOPING", "dir": "neutral", "observed": [f"{len(active)} unmitigated order blocks tracked"], "missing": ["Price return into OB zone"], "levels": {"latest_ob": active[-1]}, "invalidation": None, "support": [], "contra": []}
    return {"state": "NO_SETUP", "dir": "neutral", "observed": ["No active unmitigated order blocks"], "missing": [f"Opposing candle + >= {disp} ATR displacement"], "levels": {}, "invalidation": None, "support": [], "contra": []}


def _eval_b02(bars: BarSeries, idx: int, ind: dict[str, np.ndarray], params: dict[str, Any]) -> dict[str, Any]:
    atr = _atr(ind, bars, idx)
    disp = float(params.get("displacement_atr", 1.2))
    bull_obs, bear_obs = _detect_order_blocks(bars, idx, disp, atr)
    c = float(bars.closes[idx])
    # Failed bullish OB becomes bearish breaker; failed bearish OB becomes bullish breaker
    for ob in reversed(bull_obs):
        if ob["invalidated"] and float(bars.highs[idx]) >= ob["low"] and c <= ob["high"]:
            return {"state": "CONFIRMED", "dir": "short", "observed": [f"Retest of bearish breaker (failed bullish OB [{ob['low']:.4f}, {ob['high']:.4f}])"], "missing": [], "levels": {"breaker_low": ob["low"], "breaker_high": ob["high"], "entry_ref": c}, "invalidation": ob["high"] + 0.2 * atr, "support": ["Polarity flip after structural failure"], "contra": []}
    for ob in reversed(bear_obs):
        if ob["invalidated"] and float(bars.lows[idx]) <= ob["high"] and c >= ob["low"]:
            return {"state": "CONFIRMED", "dir": "long", "observed": [f"Retest of bullish breaker (failed bearish OB [{ob['low']:.4f}, {ob['high']:.4f}])"], "missing": [], "levels": {"breaker_low": ob["low"], "breaker_high": ob["high"], "entry_ref": c}, "invalidation": ob["low"] - 0.2 * atr, "support": ["Polarity flip after structural failure"], "contra": []}
    return {"state": "NO_SETUP", "dir": "neutral", "observed": ["No invalidated OB retested as breaker"], "missing": ["Failed OB + retest from opposite side"], "levels": {}, "invalidation": None, "support": [], "contra": []}


def _eval_b03(bars: BarSeries, idx: int, ind: dict[str, np.ndarray], params: dict[str, Any]) -> dict[str, Any]:
    atr = _atr(ind, bars, idx)
    left, right = int(params.get("left", 2)), int(params.get("right", 2))
    sw = causal_swings(bars.highs[: idx + 1], bars.lows[: idx + 1], left=left, right=right)
    shs = [s for s in sw["highs"] if s["confirmed_at"] < idx]
    sls = [s for s in sw["lows"] if s["confirmed_at"] < idx]
    c = float(bars.closes[idx])
    if len(sls) >= 2 and c > sls[-1]["price"] and float(bars.lows[idx]) <= sls[-2]["price"] <= c and sls[-1]["price"] < sls[-2]["price"]:
        lvl = sls[-2]["price"]
        return {"state": "CONFIRMED", "dir": "long", "observed": [f"Return to failed swing-low mitigation zone at {lvl:.4f}"], "missing": [], "levels": {"mitigation_level": lvl, "entry_ref": c}, "invalidation": sls[-1]["price"] - 0.2 * atr, "support": ["Structural return-to-origin"], "contra": []}
    if len(shs) >= 2 and c < shs[-1]["price"] and float(bars.highs[idx]) >= shs[-2]["price"] >= c and shs[-1]["price"] > shs[-2]["price"]:
        lvl = shs[-2]["price"]
        return {"state": "CONFIRMED", "dir": "short", "observed": [f"Return to failed swing-high mitigation zone at {lvl:.4f}"], "missing": [], "levels": {"mitigation_level": lvl, "entry_ref": c}, "invalidation": shs[-1]["price"] + 0.2 * atr, "support": ["Structural return-to-origin"], "contra": []}
    return {"state": "NO_SETUP", "dir": "neutral", "observed": ["No mitigation block retest"], "missing": ["Failed swing zone retest"], "levels": {}, "invalidation": None, "support": [], "contra": []}


def _eval_b04(bars: BarSeries, idx: int, ind: dict[str, np.ndarray], params: dict[str, Any]) -> dict[str, Any]:
    atr = _atr(ind, bars, idx)
    min_gap = float(params.get("min_gap_atr", 0.15))
    bull_fvgs, bear_fvgs = _detect_fvgs(bars, idx, min_gap, atr)
    c = float(bars.closes[idx])
    for g in reversed(bull_fvgs):
        if not g["broken"] and float(bars.lows[idx]) <= g["high"] and c >= g["low"]:
            return {"state": "CONFIRMED", "dir": "long", "observed": [f"Price tapped bullish FVG [{g['low']:.4f}, {g['high']:.4f}] (CE={g['ce']:.4f})"], "missing": [], "levels": {"fvg_low": g["low"], "fvg_ce": g["ce"], "fvg_high": g["high"], "entry_ref": c}, "invalidation": g["low"] - 0.15 * atr, "support": ["Active three-candle bullish imbalance"], "contra": []}
    for g in reversed(bear_fvgs):
        if not g["broken"] and float(bars.highs[idx]) >= g["low"] and c <= g["high"]:
            return {"state": "CONFIRMED", "dir": "short", "observed": [f"Price tapped bearish FVG [{g['low']:.4f}, {g['high']:.4f}] (CE={g['ce']:.4f})"], "missing": [], "levels": {"fvg_low": g["low"], "fvg_ce": g["ce"], "fvg_high": g["high"], "entry_ref": c}, "invalidation": g["high"] + 0.15 * atr, "support": ["Active three-candle bearish imbalance"], "contra": []}
    open_fvg = [g for g in bull_fvgs + bear_fvgs if not g["broken"]]
    if open_fvg:
        return {"state": "DEVELOPING", "dir": "neutral", "observed": [f"{len(open_fvg)} unfilled FVG(s) detected"], "missing": ["Retracement into FVG boundaries"], "levels": {"latest_fvg": open_fvg[-1]}, "invalidation": None, "support": [], "contra": []}
    return {"state": "NO_SETUP", "dir": "neutral", "observed": ["No active Fair Value Gaps"], "missing": ["3-candle FVG imbalance"], "levels": {}, "invalidation": None, "support": [], "contra": []}


def _eval_b05(bars: BarSeries, idx: int, ind: dict[str, np.ndarray], params: dict[str, Any]) -> dict[str, Any]:
    atr = _atr(ind, bars, idx)
    min_gap = float(params.get("min_gap_atr", 0.15))
    bull_fvgs, bear_fvgs = _detect_fvgs(bars, idx, min_gap, atr)
    c = float(bars.closes[idx])
    for g in reversed(bull_fvgs):
        if g["broken"] and float(bars.highs[idx]) >= g["low"] and c <= g["high"]:
            return {"state": "CONFIRMED", "dir": "short", "observed": [f"Retest of broken bullish FVG as bearish IFVG [{g['low']:.4f}, {g['high']:.4f}]"], "missing": [], "levels": {"ifvg_low": g["low"], "ifvg_high": g["high"], "entry_ref": c}, "invalidation": g["high"] + 0.2 * atr, "support": ["Failed bullish FVG polarity reversal"], "contra": []}
    for g in reversed(bear_fvgs):
        if g["broken"] and float(bars.lows[idx]) <= g["high"] and c >= g["low"]:
            return {"state": "CONFIRMED", "dir": "long", "observed": [f"Retest of broken bearish FVG as bullish IFVG [{g['low']:.4f}, {g['high']:.4f}]"], "missing": [], "levels": {"ifvg_low": g["low"], "ifvg_high": g["high"], "entry_ref": c}, "invalidation": g["low"] - 0.2 * atr, "support": ["Failed bearish FVG polarity reversal"], "contra": []}
    return {"state": "NO_SETUP", "dir": "neutral", "observed": ["No inverted FVG retest"], "missing": ["Broken FVG retest from inverse side"], "levels": {}, "invalidation": None, "support": [], "contra": []}


def _eval_sweep_shared(bars: BarSeries, idx: int, ind: dict[str, np.ndarray], params: dict[str, Any], label: str) -> dict[str, Any]:
    sw = causal_swings(bars.highs[:idx], bars.lows[:idx], left=2, right=2)
    levels = [s["price"] for s in sw["highs"][-6:] if s["confirmed_at"] < idx] + [s["price"] for s in sw["lows"][-6:] if s["confirmed_at"] < idx]
    if idx >= 2:
        lb = min(20, idx)
        levels.extend([float(np.max(bars.highs[idx - lb : idx])), float(np.min(bars.lows[idx - lb : idx]))])
    sweep = detect_liquidity_sweep(
        bars,
        list(dict.fromkeys(levels)),
        idx,
        min_wick_ratio=float(params.get("min_wick_ratio", 0.35)),
        confirm_bars=int(params.get("confirm_bars", 2)),
    )
    atr = _atr(ind, bars, idx)
    c = float(bars.closes[idx])
    if sweep["detected"]:
        d = sweep["direction"]
        inv = sweep["sweep_extreme"] + 0.2 * atr if d == "short" else sweep["sweep_extreme"] - 0.2 * atr
        return {"state": "CONFIRMED", "dir": d, "observed": [f"{label}: {sweep['sweep_type']} at {sweep['swept_level']:.4f}"], "missing": [], "levels": {"swept_level": sweep["swept_level"], "sweep_extreme": sweep["sweep_extreme"], "entry_ref": c}, "invalidation": inv, "support": ["Shared A11 liquidity sweep engine"], "contra": []}
    return {"state": "NO_SETUP", "dir": "neutral", "observed": [f"{label}: monitoring {len(levels)} liquidity levels"], "missing": ["Temporary violation + rejection close"], "levels": {}, "invalidation": None, "support": [], "contra": []}


def _eval_b08(bars: BarSeries, idx: int, ind: dict[str, np.ndarray], params: dict[str, Any]) -> dict[str, Any]:
    ev = _structure_events(bars, idx, variant=str(params.get("variant", "close")), left=int(params.get("left", 2)), right=int(params.get("right", 2)))
    atr = _atr(ind, bars, idx)
    c = float(bars.closes[idx])
    if ev["bos"] == "bullish_bos":
        return {"state": "CONFIRMED", "dir": "long", "observed": [f"Bullish BOS above swing high {ev['last_sh']:.4f} ({params.get('variant', 'close')})"], "missing": [], "levels": {"broken_high": ev["last_sh"], "swing_low": ev["last_sl"], "entry_ref": c}, "invalidation": ev["last_sl"] - 0.2 * atr, "support": [f"Prior trend={ev['trend']}"], "contra": []}
    if ev["bos"] == "bearish_bos":
        return {"state": "CONFIRMED", "dir": "short", "observed": [f"Bearish BOS below swing low {ev['last_sl']:.4f} ({params.get('variant', 'close')})"], "missing": [], "levels": {"broken_low": ev["last_sl"], "swing_high": ev["last_sh"], "entry_ref": c}, "invalidation": ev["last_sh"] + 0.2 * atr, "support": [f"Prior trend={ev['trend']}"], "contra": []}
    return {"state": "NO_SETUP", "dir": "neutral", "observed": [f"Structure trend={ev['trend']}"], "missing": ["Confirmed break of external swing high/low"], "levels": {"swing_high": ev["last_sh"], "swing_low": ev["last_sl"]}, "invalidation": None, "support": [], "contra": []}


def _eval_b09(bars: BarSeries, idx: int, ind: dict[str, np.ndarray], params: dict[str, Any]) -> dict[str, Any]:
    ev = _structure_events(bars, idx, variant=str(params.get("variant", "close")), left=int(params.get("left", 2)), right=int(params.get("right", 2)))
    atr = _atr(ind, bars, idx)
    c = float(bars.closes[idx])
    if ev["choch"] == "bullish_choch":
        return {"state": "CONFIRMED", "dir": "long", "observed": [f"Bullish CHoCH against prior downtrend (broke {ev['last_sh']:.4f})"], "missing": [], "levels": {"choch_level": ev["last_sh"], "swing_low": ev["last_sl"], "entry_ref": c}, "invalidation": ev["last_sl"] - 0.2 * atr, "support": ["Opposing structural break"], "contra": ["Reversal remains unconfirmed until follow-through BOS"]}
    if ev["choch"] == "bearish_choch":
        return {"state": "CONFIRMED", "dir": "short", "observed": [f"Bearish CHoCH against prior uptrend (broke {ev['last_sl']:.4f})"], "missing": [], "levels": {"choch_level": ev["last_sl"], "swing_high": ev["last_sh"], "entry_ref": c}, "invalidation": ev["last_sh"] + 0.2 * atr, "support": ["Opposing structural break"], "contra": ["Reversal remains unconfirmed until follow-through BOS"]}
    return {"state": "NO_SETUP", "dir": "neutral", "observed": [f"Trend={ev['trend']}; no opposing break"], "missing": ["Counter-trend structural break"], "levels": {}, "invalidation": None, "support": [], "contra": []}


def _eval_b10(bars: BarSeries, idx: int, ind: dict[str, np.ndarray], params: dict[str, Any]) -> dict[str, Any]:
    ev = _structure_events(bars, idx, variant="close", left=int(params.get("left", 2)), right=int(params.get("right", 2)))
    atr = _atr(ind, bars, idx)
    disp_req = float(params.get("displacement_atr", 1.3))
    body = float(bars.closes[idx] - bars.opens[idx])
    c = float(bars.closes[idx])
    if ev["choch"] == "bullish_choch" and body >= disp_req * atr:
        return {"state": "CONFIRMED", "dir": "long", "observed": [f"Bullish MSS: CHoCH + displacement ({body/atr:.2f} ATR)"], "missing": [], "levels": {"mss_level": ev["last_sh"], "entry_ref": c}, "invalidation": float(bars.lows[idx]) - 0.2 * atr, "support": ["Structural shift + energetic displacement"], "contra": []}
    if ev["choch"] == "bearish_choch" and -body >= disp_req * atr:
        return {"state": "CONFIRMED", "dir": "short", "observed": [f"Bearish MSS: CHoCH + displacement ({-body/atr:.2f} ATR)"], "missing": [], "levels": {"mss_level": ev["last_sl"], "entry_ref": c}, "invalidation": float(bars.highs[idx]) + 0.2 * atr, "support": ["Structural shift + energetic displacement"], "contra": []}
    if ev["choch"]:
        return {"state": "DEVELOPING", "dir": "long" if "bullish" in ev["choch"] else "short", "observed": [f"{ev['choch']} occurred without >= {disp_req} ATR displacement"], "missing": ["Displacement confirmation"], "levels": {}, "invalidation": None, "support": [], "contra": []}
    return {"state": "NO_SETUP", "dir": "neutral", "observed": ["No Market Structure Shift"], "missing": ["Opposing structural break + displacement"], "levels": {}, "invalidation": None, "support": [], "contra": []}


def _eval_b11(bars: BarSeries, idx: int, ind: dict[str, np.ndarray], params: dict[str, Any]) -> dict[str, Any]:
    sw = causal_swings(bars.highs[: idx + 1], bars.lows[: idx + 1], left=2, right=2)
    shs = [s for s in sw["highs"] if s["confirmed_at"] <= idx]
    sls = [s for s in sw["lows"] if s["confirmed_at"] <= idx]
    if not shs or not sls:
        return {"state": "NO_SETUP", "dir": "neutral", "observed": ["Insufficient swing legs"], "missing": ["Confirmed swing high and low"], "levels": {}, "invalidation": None, "support": [], "contra": []}
    fib_lo, fib_hi = float(params.get("fib_low", 0.618)), float(params.get("fib_high", 0.786))
    sh, sl = shs[-1], sls[-1]
    c = float(bars.closes[idx])
    rng = sh["price"] - sl["price"]
    if rng <= 0:
        return {"state": "NO_SETUP", "dir": "neutral", "observed": ["Invalid swing leg"], "missing": ["Positive range"], "levels": {}, "invalidation": None, "support": [], "contra": []}
    atr = _atr(ind, bars, idx)
    if sl["index"] < sh["index"]:
        retrace = (sh["price"] - c) / rng
        if fib_lo <= retrace <= fib_hi and c > float(bars.opens[idx]):
            return {"state": "CONFIRMED", "dir": "long", "observed": [f"Bullish OTE zone hit (retracement={retrace:.3f} in [{fib_lo}, {fib_hi}])"], "missing": [], "levels": {"swing_low": sl["price"], "swing_high": sh["price"], "entry_ref": c}, "invalidation": sl["price"] - 0.1 * atr, "support": ["Impulse swing + deep Fibonacci pullback"], "contra": []}
        return {"state": "DEVELOPING", "dir": "long", "observed": [f"Bullish impulse leg, current retrace={retrace:.3f}"], "missing": [f"Pullback into [{fib_lo}, {fib_hi}]"], "levels": {"ote_low": sh["price"] - fib_hi * rng, "ote_high": sh["price"] - fib_lo * rng}, "invalidation": sl["price"], "support": [], "contra": []}
    retrace = (c - sl["price"]) / rng
    if fib_lo <= retrace <= fib_hi and c < float(bars.opens[idx]):
        return {"state": "CONFIRMED", "dir": "short", "observed": [f"Bearish OTE zone hit (retracement={retrace:.3f} in [{fib_lo}, {fib_hi}])"], "missing": [], "levels": {"swing_low": sl["price"], "swing_high": sh["price"], "entry_ref": c}, "invalidation": sh["price"] + 0.1 * atr, "support": ["Impulse swing + deep Fibonacci pullback"], "contra": []}
    return {"state": "DEVELOPING", "dir": "short", "observed": [f"Bearish impulse leg, current retrace={retrace:.3f}"], "missing": [f"Pullback into [{fib_lo}, {fib_hi}]"], "levels": {"ote_low": sl["price"] + fib_lo * rng, "ote_high": sl["price"] + fib_hi * rng}, "invalidation": sh["price"], "support": [], "contra": []}


def _eval_b12(bars: BarSeries, idx: int, ind: dict[str, np.ndarray], params: dict[str, Any]) -> dict[str, Any]:
    lb = min(int(params.get("lookback", 30)), idx + 1)
    hi = float(np.max(bars.highs[idx - lb + 1 : idx + 1]))
    lo = float(np.min(bars.lows[idx - lb + 1 : idx + 1]))
    eq = 0.5 * (hi + lo)
    c = float(bars.closes[idx])
    o = float(bars.opens[idx])
    atr = _atr(ind, bars, idx)
    pos = (c - lo) / max(hi - lo, 1e-9)
    if pos < 0.35 and c > o:
        return {"state": "CONFIRMED", "dir": "long", "observed": [f"Discount zone ({pos:.1%} of dealing range) with bullish reaction"], "missing": [], "levels": {"range_low": lo, "equilibrium": eq, "range_high": hi, "entry_ref": c}, "invalidation": lo - 0.25 * atr, "support": ["Below 50% equilibrium"], "contra": []}
    if pos > 0.65 and c < o:
        return {"state": "CONFIRMED", "dir": "short", "observed": [f"Premium zone ({pos:.1%} of dealing range) with bearish reaction"], "missing": [], "levels": {"range_low": lo, "equilibrium": eq, "range_high": hi, "entry_ref": c}, "invalidation": hi + 0.25 * atr, "support": ["Above 50% equilibrium"], "contra": []}
    zone = "discount" if c < eq else "premium"
    return {"state": "DEVELOPING", "dir": "neutral", "observed": [f"Dealing range [{lo:.4f}, {hi:.4f}], eq={eq:.4f}, price in {zone} ({pos:.1%})"], "missing": ["Outer discount/premium reaction candle"], "levels": {"equilibrium": eq, "range_high": hi, "range_low": lo}, "invalidation": None, "support": [], "contra": []}


def _eval_b13_b14(bars: BarSeries, idx: int, ind: dict[str, np.ndarray], params: dict[str, Any], mode: str) -> dict[str, Any]:
    sess = str(params.get("session", "london" if mode == "po3" else "new_york"))
    mask, dates = session_mask(bars.stamps[: idx + 1], session_name=sess)
    today = dates[idx]
    sess_idxs = [i for i in range(idx + 1) if dates[i] == today and mask[i]]
    if len(sess_idxs) < 4:
        return {"state": "DEVELOPING" if sess_idxs else "NO_SETUP", "dir": "neutral", "observed": [f"Insufficient bars ({len(sess_idxs)}) in {sess} session"], "missing": ["Session opening range + counter-move + expansion"], "levels": {}, "invalidation": None, "support": [], "contra": []}
    open_px = float(bars.opens[sess_idxs[0]])
    init_hi = float(np.max(bars.highs[sess_idxs[:2]]))
    init_lo = float(np.min(bars.lows[sess_idxs[:2]]))
    c = float(bars.closes[idx])
    atr = _atr(ind, bars, idx)
    swept_lo = any(bars.lows[i] < init_lo for i in sess_idxs[2:])
    swept_hi = any(bars.highs[i] > init_hi for i in sess_idxs[2:])
    if swept_lo and not swept_hi and c > open_px:
        return {"state": "CONFIRMED", "dir": "long", "observed": [f"{mode.upper()} pattern: early drop below {init_lo:.4f} reversed above session open {open_px:.4f}"], "missing": [], "levels": {"session_open": open_px, "initial_low": init_lo, "entry_ref": c}, "invalidation": float(np.min(bars.lows[sess_idxs])) - 0.2 * atr, "support": ["Alternative hypothesis: standard liquidity absorption / opening volatility"], "contra": ["Does not prove deliberate market manipulation"]}
    if swept_hi and not swept_lo and c < open_px:
        return {"state": "CONFIRMED", "dir": "short", "observed": [f"{mode.upper()} pattern: early spike above {init_hi:.4f} reversed below session open {open_px:.4f}"], "missing": [], "levels": {"session_open": open_px, "initial_high": init_hi, "entry_ref": c}, "invalidation": float(np.max(bars.highs[sess_idxs])) + 0.2 * atr, "support": ["Alternative hypothesis: opening auction rejection"], "contra": ["Does not prove deliberate market manipulation"]}
    return {"state": "DEVELOPING", "dir": "neutral", "observed": [f"Session open={open_px:.4f}, initial range=[{init_lo:.4f}, {init_hi:.4f}]"], "missing": ["Failed initial swing + expansion across session open"], "levels": {"session_open": open_px}, "invalidation": None, "support": [], "contra": []}


def _eval_b15_b16(bars: BarSeries, idx: int, ind: dict[str, np.ndarray], params: dict[str, Any], is_sb: bool) -> dict[str, Any]:
    win = str(params.get("window", "silver_bullet_ny_am" if is_sb else "killzone_london"))
    mask, _ = session_mask(bars.stamps[: idx + 1], session_name=win)
    if not mask[idx]:
        return {"state": "NO_SETUP", "dir": "neutral", "observed": [f"Bar timestamp outside configured window '{win}'"], "missing": [f"Active {win} session bar"], "levels": {}, "invalidation": None, "support": [], "contra": []}
    if is_sb:
        fvg_res = _eval_b04(bars, idx, ind, params)
        if fvg_res["state"] == "CONFIRMED":
            fvg_res["observed"].append(f"Confirmed inside DST-aware {win} window")
            return fvg_res
        return {"state": "DEVELOPING", "dir": "neutral", "observed": [f"Inside {win} window; scanning for FVG + displacement"], "missing": ["Active FVG reaction inside window"], "levels": {}, "invalidation": None, "support": [], "contra": []}
    # Kill zone: evaluate range expansion relative to ATR inside active window
    atr = _atr(ind, bars, idx)
    body = float(bars.closes[idx] - bars.opens[idx])
    c = float(bars.closes[idx])
    if abs(body) >= 1.1 * atr:
        d = "long" if body > 0 else "short"
        inv = float(bars.lows[idx]) - 0.2 * atr if d == "long" else float(bars.highs[idx]) + 0.2 * atr
        return {"state": "CONFIRMED", "dir": d, "observed": [f"Kill zone '{win}' directional impulse ({abs(body)/atr:.2f} ATR)"], "missing": [], "levels": {"entry_ref": c}, "invalidation": inv, "support": [f"Active {win} liquidity window"], "contra": []}
    return {"state": "DEVELOPING", "dir": "neutral", "observed": [f"Inside kill zone '{win}'"], "missing": ["Directional impulse >= 1.1 ATR"], "levels": {}, "invalidation": None, "support": [], "contra": []}


def _eval_b17(bars: BarSeries, sec_bars: BarSeries, params: dict[str, Any]) -> dict[str, Any]:
    n = min(len(bars), len(sec_bars))
    if n < 12:
        return {"state": "INSUFFICIENT_DATA", "dir": "neutral", "observed": [], "missing": ["At least 12 synchronized bars across both instruments"], "levels": {}, "invalidation": None, "support": [], "contra": []}
    # Align by timestamp intersection
    map_sec = {int(ts): i for i, ts in enumerate(sec_bars.stamps)}
    idx_a, idx_b = [], []
    for i, ts in enumerate(bars.stamps):
        j = map_sec.get(int(ts))
        if j is not None:
            idx_a.append(i)
            idx_b.append(j)
    if len(idx_a) < 12:
        return {"state": "INSUFFICIENT_DATA", "dir": "neutral", "observed": [], "missing": ["At least 12 timestamp-aligned bars"], "levels": {}, "invalidation": None, "support": [], "contra": []}

    c1 = bars.closes[idx_a]
    c2 = sec_bars.closes[idx_b]
    h1, l1 = bars.highs[idx_a], bars.lows[idx_a]
    h2, l2 = sec_bars.highs[idx_b], sec_bars.lows[idx_b]
    cw = min(int(params.get("corr_window", 20)), len(c1) - 1)
    r1 = np.diff(c1[-cw - 1 :]) / c1[-cw - 1 : -1]
    r2 = np.diff(c2[-cw - 1 :]) / c2[-cw - 1 : -1]
    sd1, sd2 = float(np.std(r1)), float(np.std(r2))
    corr = float(np.corrcoef(r1, r2)[0, 1]) if sd1 > 1e-12 and sd2 > 1e-12 else 0.0
    min_corr = float(params.get("min_corr", 0.5))
    if corr < min_corr:
        return {"state": "INVALIDATED", "dir": "neutral", "observed": [f"Rolling correlation={corr:.2f} < {min_corr:.2f}"], "missing": ["Positive baseline correlation"], "levels": {}, "invalidation": None, "support": [], "contra": ["Correlation breakdown invalidates SMT divergence"]}

    sw1 = causal_swings(h1, l1, left=2, right=2)
    sw2 = causal_swings(h2, l2, left=2, right=2)
    sh1, sl1 = sw1["highs"], sw1["lows"]
    sh2, sl2 = sw2["highs"], sw2["lows"]
    c_now = float(c1[-1])
    if len(sh1) >= 2 and len(sh2) >= 2:
        if (sh1[-1]["price"] > sh1[-2]["price"] and sh2[-1]["price"] < sh2[-2]["price"]) or (sh1[-1]["price"] < sh1[-2]["price"] and sh2[-1]["price"] > sh2[-2]["price"]):
            return {"state": "CONFIRMED", "dir": "short", "observed": [f"Bearish SMT high divergence (corr={corr:.2f})"], "missing": [], "levels": {"primary_high": sh1[-1]["price"], "entry_ref": c_now}, "invalidation": sh1[-1]["price"] * 1.003, "support": ["Divergent correlated swing highs"], "contra": []}
    if len(sl1) >= 2 and len(sl2) >= 2:
        if (sl1[-1]["price"] < sl1[-2]["price"] and sl2[-1]["price"] > sl2[-2]["price"]) or (sl1[-1]["price"] > sl1[-2]["price"] and sl2[-1]["price"] < sl2[-2]["price"]):
            return {"state": "CONFIRMED", "dir": "long", "observed": [f"Bullish SMT low divergence (corr={corr:.2f})"], "missing": [], "levels": {"primary_low": sl1[-1]["price"], "entry_ref": c_now}, "invalidation": sl1[-1]["price"] * 0.997, "support": ["Divergent correlated swing lows"], "contra": []}
    return {"state": "NO_SETUP", "dir": "neutral", "observed": [f"Synchronized bars={len(c1)}, rolling corr={corr:.2f}"], "missing": ["Divergent swing highs or lows"], "levels": {}, "invalidation": None, "support": [], "contra": []}


def _eval_b19(bars: BarSeries, idx: int, ind: dict[str, np.ndarray], params: dict[str, Any]) -> dict[str, Any]:
    atr = _atr(ind, bars, idx)
    min_mult = float(params.get("min_atr_mult", 1.5))
    min_br = float(params.get("min_body_ratio", 0.65))
    h, l, o, c = float(bars.highs[idx]), float(bars.lows[idx]), float(bars.opens[idx]), float(bars.closes[idx])
    rng = max(h - l, 1e-12)
    body = abs(c - o)
    if rng >= min_mult * atr and body / rng >= min_br:
        d = "long" if c > o else "short"
        inv = l - 0.1 * atr if d == "long" else h + 0.1 * atr
        return {"state": "CONFIRMED", "dir": d, "observed": [f"Displacement candle ({rng/atr:.2f} ATR, body_ratio={body/rng:.2f})"], "missing": [], "levels": {"entry_ref": c}, "invalidation": inv, "support": ["Energetic momentum expansion"], "contra": []}
    return {"state": "NO_SETUP", "dir": "neutral", "observed": [f"Bar range {rng/atr:.2f} ATR"], "missing": [f"Range >= {min_mult} ATR and body ratio >= {min_br}"], "levels": {}, "invalidation": None, "support": [], "contra": []}


def _eval_b20(bars: BarSeries, idx: int, ind: dict[str, np.ndarray], params: dict[str, Any]) -> dict[str, Any]:
    if idx < 3:
        return {"state": "INSUFFICIENT_DATA", "dir": "neutral", "observed": [], "missing": ["At least 4 bars"], "levels": {}, "invalidation": None, "support": [], "contra": []}
    atr = _atr(ind, bars, idx)
    min_imp = float(params.get("min_impulse_atr", 2.0))
    # Scan for recent 3-bar low-overlap impulse void
    for i in range(3, idx):
        move = float(bars.closes[i] - bars.opens[i - 2])
        if abs(move) >= min_imp * atr:
            v_lo = min(float(bars.lows[i - 2]), float(bars.lows[i]))
            v_hi = max(float(bars.highs[i - 2]), float(bars.highs[i]))
            c = float(bars.closes[idx])
            if move > 0 and float(bars.lows[idx]) <= v_hi and c >= v_lo:
                return {"state": "CONFIRMED", "dir": "long", "observed": [f"Retest into bullish liquidity void [{v_lo:.4f}, {v_hi:.4f}]"], "missing": [], "levels": {"void_low": v_lo, "void_high": v_hi, "entry_ref": c}, "invalidation": v_lo - 0.2 * atr, "support": ["Rapid low-overlap repricing zone"], "contra": []}
            if move < 0 and float(bars.highs[idx]) >= v_lo and c <= v_hi:
                return {"state": "CONFIRMED", "dir": "short", "observed": [f"Retest into bearish liquidity void [{v_lo:.4f}, {v_hi:.4f}]"], "missing": [], "levels": {"void_low": v_lo, "void_high": v_hi, "entry_ref": c}, "invalidation": v_hi + 0.2 * atr, "support": ["Rapid low-overlap repricing zone"], "contra": []}
    return {"state": "NO_SETUP", "dir": "neutral", "observed": ["No active liquidity void retest"], "missing": ["Fast multi-bar impulse void + return"], "levels": {}, "invalidation": None, "support": [], "contra": []}


def evaluate(strategy_id: str, data: dict[str, Any], params: dict[str, Any] | None = None, context: dict[str, Any] | None = None) -> dict[str, Any]:
    """Evaluate Category B SMC/ICT strategy (B01–B20) framed strictly as research hypotheses."""
    sid = strategy_id.strip().upper()
    p = params or {}
    if sid == "B17":
        if not data.get("bars") or not data.get("secondary_bars"):
            return data_required_signal(
                strategy_id=sid,
                missing_data=["bars", "secondary_bars"],
                reason="SMT Divergence requires synchronized bars for two correlated instruments.",
                context=context,
            )
        bars = parse_bars(data["bars"])
        sec = parse_bars(data["secondary_bars"])
        ind = compute_indicators(bars)
        raw = _eval_b17(bars, sec, p)
    else:
        bars = parse_bars(data.get("bars"))
        ind = compute_indicators(bars)
        idx = len(bars) - 1
        dispatch = {
            "B01": _eval_b01,
            "B02": _eval_b02,
            "B03": _eval_b03,
            "B04": _eval_b04,
            "B05": _eval_b05,
            "B06": lambda b, i, d, pr: _eval_sweep_shared(b, i, d, pr, "Liquidity Grab (B06)"),
            "B07": lambda b, i, d, pr: _eval_sweep_shared(b, i, d, pr, "ICT Liquidity Sweep (B07)"),
            "B08": _eval_b08,
            "B09": _eval_b09,
            "B10": _eval_b10,
            "B11": _eval_b11,
            "B12": _eval_b12,
            "B13": lambda b, i, d, pr: _eval_b13_b14(b, i, d, pr, "po3"),
            "B14": lambda b, i, d, pr: _eval_b13_b14(b, i, d, pr, "judas"),
            "B15": lambda b, i, d, pr: _eval_b15_b16(b, i, d, pr, True),
            "B16": lambda b, i, d, pr: _eval_b15_b16(b, i, d, pr, False),
            "B18": lambda b, i, d, pr: _eval_sweep_shared(b, i, d, pr, "Turtle Soup (B18)"),
            "B19": _eval_b19,
            "B20": _eval_b20,
        }
        if sid not in dispatch:
            raise ValueError(f"Unknown Category B strategy ID: {strategy_id}")
        raw = dispatch[sid](bars, idx, ind, p)

    regime = detect_market_regime(bars)
    meta = ctx_meta(context, bars)
    entry_ref = raw["levels"].get("entry_ref", float(bars.closes[-1]))
    risk = hypothetical_risk(entry_ref, raw["invalidation"], raw["dir"]) if raw["state"] == "CONFIRMED" else hypothetical_risk(None, None, "long")
    return build_signal(
        strategy_id=sid,
        **meta,
        setup_state=raw["state"],
        observed_conditions=raw["observed"],
        confirmation_status="confirmed" if raw["state"] == "CONFIRMED" else raw["state"].lower(),
        missing_conditions=raw["missing"],
        directional_hypothesis=raw["dir"],
        relevant_price_levels=raw["levels"],
        hypothetical_invalidation_level=raw["invalidation"],
        hypothetical_risk_info=risk,
        market_regime=regime,
        supporting_evidence=raw["support"],
        contradictory_evidence=raw["contra"],
        validation_status="UNVALIDATED",
        known_limitations=[
            "SMC/ICT patterns are practitioner hypotheses and do not prove institutional order flow or deliberate manipulation.",
            "Subjective zone boundaries use explicitly parameterized rules.",
        ],
    )


def generate_signals(strategy_id: str, data: dict[str, Any], params: dict[str, Any] | None = None) -> list[int]:
    """Generate causal bar-by-bar directional signals (+1, -1, 0) for Category B."""
    sid = strategy_id.strip().upper()
    if sid == "B17":
        if not data.get("bars") or not data.get("secondary_bars"):
            raise ValueError("DATA_REQUIRED: secondary_bars required for B17 backtest.")
        bars = parse_bars(data["bars"])
        sec = parse_bars(data["secondary_bars"])
        n = min(len(bars), len(sec))
        signals = [0] * n
        for idx in range(min(15, n - 2), n):
            sub_b = BarSeries(bars.stamps[: idx + 1], bars.opens[: idx + 1], bars.highs[: idx + 1], bars.lows[: idx + 1], bars.closes[: idx + 1], bars.volumes[: idx + 1], bars.raw_rows[: idx + 1])
            sub_s = BarSeries(sec.stamps[: idx + 1], sec.opens[: idx + 1], sec.highs[: idx + 1], sec.lows[: idx + 1], sec.closes[: idx + 1], sec.volumes[: idx + 1], sec.raw_rows[: idx + 1])
            res = _eval_b17(sub_b, sub_s, params or {})
            if res["state"] == "CONFIRMED":
                signals[idx] = 1 if res["dir"] == "long" else -1
        return signals

    bars = parse_bars(data.get("bars"))
    p = params or {}
    ind = compute_indicators(bars)
    n = len(bars)
    signals = [0] * n
    warmup = min(max(6, int(p.get("warmup", 15))), max(2, n - 2))
    dispatch = {
        "B01": _eval_b01, "B02": _eval_b02, "B03": _eval_b03, "B04": _eval_b04, "B05": _eval_b05,
        "B06": lambda b, i, d, pr: _eval_sweep_shared(b, i, d, pr, "B06"),
        "B07": lambda b, i, d, pr: _eval_sweep_shared(b, i, d, pr, "B07"),
        "B08": _eval_b08, "B09": _eval_b09, "B10": _eval_b10, "B11": _eval_b11, "B12": _eval_b12,
        "B13": lambda b, i, d, pr: _eval_b13_b14(b, i, d, pr, "po3"),
        "B14": lambda b, i, d, pr: _eval_b13_b14(b, i, d, pr, "judas"),
        "B15": lambda b, i, d, pr: _eval_b15_b16(b, i, d, pr, True),
        "B16": lambda b, i, d, pr: _eval_b15_b16(b, i, d, pr, False),
        "B18": lambda b, i, d, pr: _eval_sweep_shared(b, i, d, pr, "B18"),
        "B19": _eval_b19, "B20": _eval_b20,
    }
    fn = dispatch[sid]
    for idx in range(warmup, n):
        res = fn(bars, idx, ind, p)
        if res["state"] == "CONFIRMED":
            signals[idx] = 1 if res["dir"] == "long" else -1 if res["dir"] == "short" else 0
    return signals
