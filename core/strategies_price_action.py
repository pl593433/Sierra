"""Category A: Price Action Strategies (A01–A16) built on causal shared primitives."""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from core.strategy_engine import (
    BarSeries,
    build_signal,
    causal_swings,
    cluster_sr_levels,
    compute_indicators,
    ctx_meta,
    detect_breakout_retest,
    detect_liquidity_sweep,
    detect_market_regime,
    ema_series,
    hypothetical_risk,
    parse_bars,
    session_mask,
)


def _trend_direction(bars: BarSeries, idx: int, ema_period: int = 20) -> tuple[str, list[dict], list[dict]]:
    sw = causal_swings(bars.highs[: idx + 1], bars.lows[: idx + 1], left=2, right=2)
    highs = [s for s in sw["highs"] if s["confirmed_at"] <= idx]
    lows = [s for s in sw["lows"] if s["confirmed_at"] <= idx]
    ema = ema_series(bars.closes[: idx + 1], min(ema_period, max(2, idx)))
    c = float(bars.closes[idx])
    ema_now = float(ema[idx]) if math.isfinite(ema[idx]) else c
    if len(highs) >= 2 and len(lows) >= 2:
        hh = highs[-1]["price"] > highs[-2]["price"]
        hl = lows[-1]["price"] > lows[-2]["price"]
        lh = highs[-1]["price"] < highs[-2]["price"]
        ll = lows[-1]["price"] < lows[-2]["price"]
        if hh and hl and c >= ema_now:
            return "uptrend", highs, lows
        if lh and ll and c <= ema_now:
            return "downtrend", highs, lows
    if c > ema_now * 1.002 and len(highs) >= 1 and c > highs[-1]["price"] * 0.995:
        return "uptrend", highs, lows
    if c < ema_now * 0.998 and len(lows) >= 1 and c < lows[-1]["price"] * 1.005:
        return "downtrend", highs, lows
    return "range", highs, lows


def _atr_at(ind: dict[str, np.ndarray], bars: BarSeries, idx: int) -> float:
    val = float(ind["atr_wilder"][idx]) if math.isfinite(ind["atr_wilder"][idx]) else float(np.mean(bars.highs[: idx + 1] - bars.lows[: idx + 1]))
    return max(val, 1e-9)


def _eval_a01(bars: BarSeries, idx: int, ind: dict[str, np.ndarray], params: dict[str, Any]) -> dict[str, Any]:
    left = int(params.get("left", 2))
    right = int(params.get("right", 2))
    tol = float(params.get("tolerance_pct", 0.004))
    min_t = int(params.get("min_touches", 2))
    levels = cluster_sr_levels(bars, idx, left=left, right=right, tolerance_pct=tol, min_touches=min_t)
    c = float(bars.closes[idx])
    o = float(bars.opens[idx])
    h = float(bars.highs[idx])
    l = float(bars.lows[idx])
    atr = _atr_at(ind, bars, idx)
    if not levels:
        return {"state": "NO_SETUP", "dir": "neutral", "observed": ["No clustered horizontal S/R levels with >= min_touches"], "missing": ["Repeated swing level touches"], "levels": {}, "invalidation": None, "support": [], "contra": []}
    nearest = min(levels, key=lambda lv: abs(lv["level"] - c))
    lv_px = nearest["level"]
    dist = abs(c - lv_px)
    observed = [f"Nearest {nearest['role']} at {lv_px:.4f} (touches={nearest['touches']}, strength={nearest['strength_score']})"]
    if nearest.get("role_flip"):
        observed.append(f"Role transition detected: {nearest['role_flip']}")
    # Support bounce
    if l <= lv_px * (1 + tol) and c > lv_px and c > o:
        return {"state": "CONFIRMED", "dir": "long", "observed": [*observed, "Price tested support and closed bullishly above level"], "missing": [], "levels": {"support": lv_px, "entry_ref": c}, "invalidation": min(l, lv_px) - 0.5 * atr, "support": observed, "contra": []}
    # Resistance rejection
    if h >= lv_px * (1 - tol) and c < lv_px and c < o:
        return {"state": "CONFIRMED", "dir": "short", "observed": [*observed, "Price tested resistance and closed bearishly below level"], "missing": [], "levels": {"resistance": lv_px, "entry_ref": c}, "invalidation": max(h, lv_px) + 0.5 * atr, "support": observed, "contra": []}
    if dist <= 1.2 * atr:
        return {"state": "DEVELOPING", "dir": "long" if c >= lv_px else "short", "observed": observed, "missing": ["Rejection/break confirmation candle at level"], "levels": {"level": lv_px}, "invalidation": None, "support": observed, "contra": []}
    return {"state": "NO_SETUP", "dir": "neutral", "observed": observed, "missing": ["Price proximity to S/R level"], "levels": {"nearest_level": lv_px}, "invalidation": None, "support": [], "contra": ["Price is mid-range away from key S/R"]}


def _eval_a02(bars: BarSeries, idx: int, ind: dict[str, np.ndarray], params: dict[str, Any]) -> dict[str, Any]:
    lb = min(int(params.get("lookback", 20)), max(3, idx - 1))
    retest_tol = float(params.get("retest_tol", 0.002))
    min_rv = float(params.get("min_rel_vol", 1.1))
    hi = float(np.max(bars.highs[max(0, idx - lb) : idx - 2])) if idx > 3 else float(np.max(bars.highs[:idx]))
    lo = float(np.min(bars.lows[max(0, idx - lb) : idx - 2])) if idx > 3 else float(np.min(bars.lows[:idx]))
    res = detect_breakout_retest(bars, hi, lo, idx, breakout_lookback=min(8, lb), retest_tol=retest_tol)
    rv = float(ind["relative_volume"][idx]) if math.isfinite(ind["relative_volume"][idx]) else 1.0
    atr = _atr_at(ind, bars, idx)
    c = float(bars.closes[idx])
    ev = res["event"]
    if ev == "retest_confirmed":
        d = res["direction"]
        inv = res["level"] - atr if d == "long" else res["level"] + atr
        sup = [f"Breakout above/below {res['level']:.4f} followed by successful retest rejection"]
        contra = [] if rv >= min_rv else [f"Relative volume {rv:.2f} below filter {min_rv:.2f}"]
        return {"state": "CONFIRMED", "dir": d, "observed": sup, "missing": [], "levels": {"breakout_level": res["level"], "entry_ref": c}, "invalidation": inv, "support": sup, "contra": contra}
    if ev == "breakout":
        return {"state": "DEVELOPING", "dir": res["direction"], "observed": [f"Initial breakout of {res['level']:.4f}"], "missing": ["Retest and rejection confirmation"], "levels": {"breakout_level": res["level"]}, "invalidation": None, "support": [f"Relative volume={rv:.2f}"], "contra": []}
    if ev == "false_breakout":
        return {"state": "INVALIDATED", "dir": "neutral", "observed": [f"Failed retest / false breakout at {res['level']:.4f}"], "missing": ["Retest hold"], "levels": {"failed_level": res["level"]}, "invalidation": res["level"], "support": [], "contra": ["Price re-entered prior range"]}
    return {"state": "NO_SETUP", "dir": "neutral", "observed": [f"Consolidation range [{lo:.4f}, {hi:.4f}]"], "missing": ["Range breakout and retest"], "levels": {"range_high": hi, "range_low": lo}, "invalidation": None, "support": [], "contra": []}


def _eval_a03(bars: BarSeries, idx: int, ind: dict[str, np.ndarray], params: dict[str, Any]) -> dict[str, Any]:
    lb = min(int(params.get("lookback", 20)), max(3, idx))
    hi = float(np.max(bars.highs[max(0, idx - lb) : idx]))
    lo = float(np.min(bars.lows[max(0, idx - lb) : idx]))
    res = detect_breakout_retest(bars, hi, lo, idx, breakout_lookback=int(params.get("confirm_bars", 2)))
    atr = _atr_at(ind, bars, idx)
    c = float(bars.closes[idx])
    if res["event"] == "false_breakout":
        d = res["direction"]
        inv = float(bars.highs[idx]) + 0.3 * atr if d == "short" else float(bars.lows[idx]) - 0.3 * atr
        return {"state": "CONFIRMED", "dir": d, "observed": [f"Range boundary {res['level']:.4f} violated and rejected back inside"], "missing": [], "levels": {"violated_boundary": res["level"], "entry_ref": c}, "invalidation": inv, "support": ["Failed acceptance outside range"], "contra": []}
    return {"state": "NO_SETUP", "dir": "neutral", "observed": [f"Prior {lb}-bar range [{lo:.4f}, {hi:.4f}]"], "missing": ["Boundary violation with failed acceptance"], "levels": {"range_high": hi, "range_low": lo}, "invalidation": None, "support": [], "contra": []}


def _eval_a04(bars: BarSeries, idx: int, ind: dict[str, np.ndarray], params: dict[str, Any]) -> dict[str, Any]:
    ema_p = int(params.get("ema_period", 20))
    min_r = float(params.get("min_retrace", 0.236))
    max_r = float(params.get("max_retrace", 0.786))
    trend, highs, lows = _trend_direction(bars, idx, ema_p)
    c, o = float(bars.closes[idx]), float(bars.opens[idx])
    atr = _atr_at(ind, bars, idx)
    if trend == "range" or not highs or not lows:
        return {"state": "NO_SETUP", "dir": "neutral", "observed": ["No clear directional HH/HL or LH/LL trend"], "missing": ["Confirmed trend structure"], "levels": {}, "invalidation": None, "support": [], "contra": ["Market in sideways range"]}
    sh, sl = highs[-1]["price"], lows[-1]["price"]
    rng = max(sh - sl, 1e-9)
    if trend == "uptrend":
        depth = (sh - float(bars.lows[idx])) / rng
        if min_r <= depth <= max_r and c > o and c > float(bars.closes[idx - 1]):
            return {"state": "CONFIRMED", "dir": "long", "observed": [f"Uptrend pullback depth={depth:.2%}, bullish recovery candle"], "missing": [], "levels": {"swing_high": sh, "swing_low": sl, "entry_ref": c}, "invalidation": sl - 0.25 * atr, "support": ["Intact HH/HL structure"], "contra": []}
        if depth > 1.0:
            return {"state": "INVALIDATED", "dir": "neutral", "observed": ["Pullback broke prior higher low"], "missing": [], "levels": {"broken_low": sl}, "invalidation": sl, "support": [], "contra": ["Trend structure broken"]}
        return {"state": "DEVELOPING", "dir": "long", "observed": [f"Uptrend active, pullback depth={depth:.2%}"], "missing": ["Pullback entry zone + momentum recovery candle"], "levels": {"swing_high": sh, "swing_low": sl}, "invalidation": sl, "support": [], "contra": []}
    depth = (float(bars.highs[idx]) - sl) / rng
    if min_r <= depth <= max_r and c < o and c < float(bars.closes[idx - 1]):
        return {"state": "CONFIRMED", "dir": "short", "observed": [f"Downtrend pullback depth={depth:.2%}, bearish recovery candle"], "missing": [], "levels": {"swing_high": sh, "swing_low": sl, "entry_ref": c}, "invalidation": sh + 0.25 * atr, "support": ["Intact LH/LL structure"], "contra": []}
    if depth > 1.0:
        return {"state": "INVALIDATED", "dir": "neutral", "observed": ["Rally broke prior lower high"], "missing": [], "levels": {"broken_high": sh}, "invalidation": sh, "support": [], "contra": ["Downtrend structure broken"]}
    return {"state": "DEVELOPING", "dir": "short", "observed": [f"Downtrend active, pullback depth={depth:.2%}"], "missing": ["Pullback zone + bearish continuation candle"], "levels": {"swing_high": sh, "swing_low": sl}, "invalidation": sh, "support": [], "contra": []}


def _eval_a05(bars: BarSeries, idx: int, ind: dict[str, np.ndarray], params: dict[str, Any]) -> dict[str, Any]:
    if idx < 2:
        return {"state": "INSUFFICIENT_DATA", "dir": "neutral", "observed": [], "missing": ["At least 3 bars"], "levels": {}, "invalidation": None, "support": [], "contra": []}
    # Check if previous bar was an inside bar of mother bar, and current bar breaks out, OR current bar is inside bar
    mother_idx = idx - 1
    inside_count = 0
    j = idx - 1
    while j >= 1 and bars.highs[j] < bars.highs[j - 1] and bars.lows[j] > bars.lows[j - 1]:
        inside_count += 1
        mother_idx = j - 1
        j -= 1
    atr = _atr_at(ind, bars, idx)
    c = float(bars.closes[idx])
    if inside_count >= int(params.get("min_inside_bars", 1)):
        mh, ml = float(bars.highs[mother_idx]), float(bars.lows[mother_idx])
        if c > mh:
            return {"state": "CONFIRMED", "dir": "long", "observed": [f"Breakout above {inside_count}-bar inside compression (mother high={mh:.4f})"], "missing": [], "levels": {"mother_high": mh, "mother_low": ml, "entry_ref": c}, "invalidation": ml - 0.2 * atr, "support": ["Volatility compression release"], "contra": []}
        if c < ml:
            return {"state": "CONFIRMED", "dir": "short", "observed": [f"Breakdown below {inside_count}-bar inside compression (mother low={ml:.4f})"], "missing": [], "levels": {"mother_high": mh, "mother_low": ml, "entry_ref": c}, "invalidation": mh + 0.2 * atr, "support": ["Volatility compression release"], "contra": []}
    if bars.highs[idx] < bars.highs[idx - 1] and bars.lows[idx] > bars.lows[idx - 1]:
        return {"state": "DEVELOPING", "dir": "neutral", "observed": ["Current completed bar is an inside bar (volatility compression)"], "missing": ["Close breakout above mother high or below mother low"], "levels": {"mother_high": float(bars.highs[idx - 1]), "mother_low": float(bars.lows[idx - 1])}, "invalidation": None, "support": [], "contra": []}
    return {"state": "NO_SETUP", "dir": "neutral", "observed": ["No inside bar compression sequence"], "missing": ["Inside bar pattern"], "levels": {}, "invalidation": None, "support": [], "contra": []}


def _eval_a06(bars: BarSeries, idx: int, ind: dict[str, np.ndarray], params: dict[str, Any]) -> dict[str, Any]:
    if idx < 1:
        return {"state": "INSUFFICIENT_DATA", "dir": "neutral", "observed": [], "missing": ["Prior bar"], "levels": {}, "invalidation": None, "support": [], "contra": []}
    h, l, o, c = float(bars.highs[idx]), float(bars.lows[idx]), float(bars.opens[idx]), float(bars.closes[idx])
    ph, pl = float(bars.highs[idx - 1]), float(bars.lows[idx - 1])
    atr = _atr_at(ind, bars, idx)
    min_atr = float(params.get("min_range_atr", 1.0))
    clv_th = float(params.get("close_location_thresh", 0.65))
    rng = max(h - l, 1e-12)
    if h > ph and l < pl and rng >= min_atr * atr:
        clv = (c - l) / rng
        if clv >= clv_th and c > o:
            return {"state": "CONFIRMED", "dir": "long", "observed": [f"Bullish outside bar (range={rng/atr:.2f} ATR, close_pos={clv:.2f})"], "missing": [], "levels": {"outside_high": h, "outside_low": l, "entry_ref": c}, "invalidation": l - 0.2 * atr, "support": ["Range expansion + strong upper-third close"], "contra": []}
        if (1.0 - clv) >= clv_th and c < o:
            return {"state": "CONFIRMED", "dir": "short", "observed": [f"Bearish outside bar (range={rng/atr:.2f} ATR, close_pos={clv:.2f})"], "missing": [], "levels": {"outside_high": h, "outside_low": l, "entry_ref": c}, "invalidation": h + 0.2 * atr, "support": ["Range expansion + strong lower-third close"], "contra": []}
        return {"state": "DEVELOPING", "dir": "neutral", "observed": ["Outside bar detected without decisive directional close"], "missing": ["Directional close near candle extreme"], "levels": {"high": h, "low": l}, "invalidation": None, "support": [], "contra": []}
    return {"state": "NO_SETUP", "dir": "neutral", "observed": ["No outside bar range expansion"], "missing": ["Outside bar"], "levels": {}, "invalidation": None, "support": [], "contra": []}


def _eval_a07(bars: BarSeries, idx: int, ind: dict[str, np.ndarray], params: dict[str, Any]) -> dict[str, Any]:
    h, l, o, c = float(bars.highs[idx]), float(bars.lows[idx]), float(bars.opens[idx]), float(bars.closes[idx])
    rng = max(h - l, 1e-12)
    body = max(abs(c - o), rng * 0.05)
    uw = h - max(o, c)
    lw = min(o, c) - l
    ratio_th = float(params.get("min_wick_body_ratio", 2.0))
    opp_max = float(params.get("max_opposite_wick_pct", 0.25))
    atr = _atr_at(ind, bars, idx)
    if lw / body >= ratio_th and uw / rng <= opp_max:
        return {"state": "CONFIRMED", "dir": "long", "observed": [f"Bullish pin bar (lower_wick/body={lw/body:.2f})"], "missing": [], "levels": {"pin_low": l, "entry_ref": c}, "invalidation": l - 0.15 * atr, "support": ["Strong lower-wick price rejection"], "contra": []}
    if uw / body >= ratio_th and lw / rng <= opp_max:
        return {"state": "CONFIRMED", "dir": "short", "observed": [f"Bearish pin bar (upper_wick/body={uw/body:.2f})"], "missing": [], "levels": {"pin_high": h, "entry_ref": c}, "invalidation": h + 0.15 * atr, "support": ["Strong upper-wick price rejection"], "contra": []}
    return {"state": "NO_SETUP", "dir": "neutral", "observed": ["No pin bar wick-to-body rejection"], "missing": [f"Wick/body >= {ratio_th}"], "levels": {}, "invalidation": None, "support": [], "contra": []}


def _eval_a08(bars: BarSeries, idx: int, ind: dict[str, np.ndarray], params: dict[str, Any]) -> dict[str, Any]:
    if idx < 1:
        return {"state": "INSUFFICIENT_DATA", "dir": "neutral", "observed": [], "missing": ["Prior bar"], "levels": {}, "invalidation": None, "support": [], "contra": []}
    o1, h1, l1, c1 = float(bars.opens[idx - 1]), float(bars.highs[idx - 1]), float(bars.lows[idx - 1]), float(bars.closes[idx - 1])
    o2, h2, l2, c2 = float(bars.opens[idx]), float(bars.highs[idx]), float(bars.lows[idx]), float(bars.closes[idx])
    mode = str(params.get("mode", "body"))
    atr = _atr_at(ind, bars, idx)
    bull_body = c1 < o1 and c2 > o2 and c2 >= o1 and o2 <= c1
    bear_body = c1 > o1 and c2 < o2 and o2 >= c1 and c2 <= o1
    full_range = h2 >= h1 and l2 <= l1
    if bull_body and (mode != "full_range" or full_range):
        return {"state": "CONFIRMED", "dir": "long", "observed": ["Bullish engulfing candle absorbing prior bearish body"], "missing": [], "levels": {"engulfing_low": min(l1, l2), "entry_ref": c2}, "invalidation": min(l1, l2) - 0.2 * atr, "support": ["Full body absorption"], "contra": []}
    if bear_body and (mode != "full_range" or full_range):
        return {"state": "CONFIRMED", "dir": "short", "observed": ["Bearish engulfing candle absorbing prior bullish body"], "missing": [], "levels": {"engulfing_high": max(h1, h2), "entry_ref": c2}, "invalidation": max(h1, h2) + 0.2 * atr, "support": ["Full body absorption"], "contra": []}
    return {"state": "NO_SETUP", "dir": "neutral", "observed": ["No engulfing candle pattern"], "missing": ["Opposing body engulfing candle"], "levels": {}, "invalidation": None, "support": [], "contra": []}


def _eval_a09(bars: BarSeries, idx: int, ind: dict[str, np.ndarray], params: dict[str, Any]) -> dict[str, Any]:
    lb = min(int(params.get("lookback", 25)), max(5, idx))
    hi = float(np.max(bars.highs[max(0, idx - lb) : idx]))
    lo = float(np.min(bars.lows[max(0, idx - lb) : idx]))
    atr = _atr_at(ind, bars, idx)
    width = hi - lo
    max_ratio = float(params.get("max_range_atr_ratio", 7.0))
    zone_pct = float(params.get("zone_pct", 0.15))
    c = float(bars.closes[idx])
    adx = float(ind["adx_wilder"][idx]) if math.isfinite(ind["adx_wilder"][idx]) else 20.0
    if c > hi or c < lo:
        return {"state": "INVALIDATED", "dir": "neutral", "observed": [f"Close {c:.4f} broke range [{lo:.4f}, {hi:.4f}]"], "missing": [], "levels": {"range_high": hi, "range_low": lo}, "invalidation": c, "support": [], "contra": ["Range boundary broken"]}
    if width > max_ratio * atr or adx > 28.0:
        return {"state": "NO_SETUP", "dir": "neutral", "observed": [f"Not a stable range (width/ATR={width/atr:.2f}, ADX={adx:.1f})"], "missing": ["Bounded range + low ADX"], "levels": {"range_high": hi, "range_low": lo}, "invalidation": None, "support": [], "contra": ["Excessive volatility or trend strength"]}
    pos = (c - lo) / max(width, 1e-9)
    if pos <= zone_pct:
        return {"state": "CONFIRMED", "dir": "long", "observed": [f"Price at lower range boundary ({pos:.1%})"], "missing": [], "levels": {"range_low": lo, "midpoint": 0.5 * (hi + lo), "range_high": hi, "entry_ref": c}, "invalidation": lo - 0.5 * atr, "support": [f"Range stability ADX={adx:.1f}"], "contra": []}
    if pos >= 1.0 - zone_pct:
        return {"state": "CONFIRMED", "dir": "short", "observed": [f"Price at upper range boundary ({pos:.1%})"], "missing": [], "levels": {"range_low": lo, "midpoint": 0.5 * (hi + lo), "range_high": hi, "entry_ref": c}, "invalidation": hi + 0.5 * atr, "support": [f"Range stability ADX={adx:.1f}"], "contra": []}
    return {"state": "DEVELOPING", "dir": "neutral", "observed": [f"Stable range [{lo:.4f}, {hi:.4f}], position={pos:.1%}"], "missing": ["Price arrival at outer 15% range boundary"], "levels": {"range_low": lo, "range_high": hi}, "invalidation": None, "support": [], "contra": []}


def _eval_a10(bars: BarSeries, idx: int, ind: dict[str, np.ndarray], params: dict[str, Any]) -> dict[str, Any]:
    min_dep = float(params.get("min_departure_atr", 1.5))
    atr = _atr_at(ind, bars, idx)
    c = float(bars.closes[idx])
    # Scan past base candles followed by explosive departure before idx - 1
    demand_zones: list[dict[str, float]] = []
    supply_zones: list[dict[str, float]] = []
    for i in range(1, max(1, idx - 1)):
        dep_body = float(bars.closes[i + 1] - bars.opens[i + 1])
        if dep_body >= min_dep * atr and abs(float(bars.closes[i] - bars.opens[i])) < 0.7 * atr:
            z_low, z_high = float(bars.lows[i]), float(bars.highs[i])
            retests = int(np.sum(bars.lows[i + 2 : idx] <= z_high))
            broken = bool(np.any(bars.closes[i + 2 : idx] < z_low))
            if not broken:
                demand_zones.append({"low": z_low, "high": z_high, "touches": retests, "origin_idx": i})
        elif -dep_body >= min_dep * atr and abs(float(bars.closes[i] - bars.opens[i])) < 0.7 * atr:
            z_low, z_high = float(bars.lows[i]), float(bars.highs[i])
            retests = int(np.sum(bars.highs[i + 2 : idx] >= z_low))
            broken = bool(np.any(bars.closes[i + 2 : idx] > z_high))
            if not broken:
                supply_zones.append({"low": z_low, "high": z_high, "touches": retests, "origin_idx": i})

    for dz in reversed(demand_zones):
        if float(bars.lows[idx]) <= dz["high"] and c >= dz["low"] and dz["touches"] == 0:
            return {"state": "CONFIRMED", "dir": "long", "observed": [f"First retest of fresh demand zone [{dz['low']:.4f}, {dz['high']:.4f}]"], "missing": [], "levels": {"demand_low": dz["low"], "demand_high": dz["high"], "entry_ref": c}, "invalidation": dz["low"] - 0.25 * atr, "support": ["Fresh unmitigated base + strong departure"], "contra": []}
    for sz in reversed(supply_zones):
        if float(bars.highs[idx]) >= sz["low"] and c <= sz["high"] and sz["touches"] == 0:
            return {"state": "CONFIRMED", "dir": "short", "observed": [f"First retest of fresh supply zone [{sz['low']:.4f}, {sz['high']:.4f}]"], "missing": [], "levels": {"supply_low": sz["low"], "supply_high": sz["high"], "entry_ref": c}, "invalidation": sz["high"] + 0.25 * atr, "support": ["Fresh unmitigated base + strong departure"], "contra": []}
    if demand_zones or supply_zones:
        return {"state": "DEVELOPING", "dir": "neutral", "observed": [f"Active unmitigated zones: {len(demand_zones)} demand, {len(supply_zones)} supply"], "missing": ["Retest into fresh zone"], "levels": {"latest_demand": demand_zones[-1] if demand_zones else None, "latest_supply": supply_zones[-1] if supply_zones else None}, "invalidation": None, "support": [], "contra": []}
    return {"state": "NO_SETUP", "dir": "neutral", "observed": ["No fresh supply/demand departure zones"], "missing": [f"Base + departure >= {min_dep} ATR"], "levels": {}, "invalidation": None, "support": [], "contra": []}


def _eval_a11(bars: BarSeries, idx: int, ind: dict[str, np.ndarray], params: dict[str, Any]) -> dict[str, Any]:
    left = int(params.get("left", 2))
    right = int(params.get("right", 2))
    min_wick = float(params.get("min_wick_ratio", 0.35))
    confirm_bars = int(params.get("confirm_bars", 2))
    sw = causal_swings(bars.highs[:idx], bars.lows[:idx], left=left, right=right)
    cand_levels = [s["price"] for s in sw["highs"][-5:] if s["confirmed_at"] < idx] + [s["price"] for s in sw["lows"][-5:] if s["confirmed_at"] < idx]
    sweep = detect_liquidity_sweep(bars, cand_levels, idx, min_wick_ratio=min_wick, confirm_bars=confirm_bars)
    atr = _atr_at(ind, bars, idx)
    c = float(bars.closes[idx])
    if sweep["detected"]:
        d = sweep["direction"]
        inv = sweep["sweep_extreme"] + 0.2 * atr if d == "short" else sweep["sweep_extreme"] - 0.2 * atr
        return {"state": "CONFIRMED", "dir": d, "observed": [f"{sweep['sweep_type']} of level {sweep['swept_level']:.4f} with close rejection"], "missing": [], "levels": {"swept_level": sweep["swept_level"], "sweep_extreme": sweep["sweep_extreme"], "entry_ref": c}, "invalidation": inv, "support": [f"Wick ratio={sweep['wick_ratio']:.2f}"], "contra": []}
    return {"state": "NO_SETUP", "dir": "neutral", "observed": [f"Monitoring {len(cand_levels)} prior confirmed swing liquidity levels"], "missing": ["Level sweep and close back inside structure"], "levels": {"candidate_levels": cand_levels[:6]}, "invalidation": None, "support": [], "contra": []}


def _eval_a12(bars: BarSeries, idx: int, ind: dict[str, np.ndarray], params: dict[str, Any]) -> dict[str, Any]:
    session = str(params.get("session", "nse_ist"))
    range_bars = max(1, int(params.get("range_bars", 3)))
    mask, dates = session_mask(bars.stamps[: idx + 1], session_name=session)
    today = dates[idx]
    today_session_idxs = [i for i in range(idx + 1) if dates[i] == today and mask[i]]
    if len(today_session_idxs) <= range_bars:
        return {"state": "DEVELOPING" if today_session_idxs else "NO_SETUP", "dir": "neutral", "observed": [f"Opening range forming ({len(today_session_idxs)}/{range_bars} bars in {session})"], "missing": ["Completed opening range + breakout bar"], "levels": {}, "invalidation": None, "support": [], "contra": []}
    or_idxs = today_session_idxs[:range_bars]
    or_hi = float(np.max(bars.highs[or_idxs]))
    or_lo = float(np.min(bars.lows[or_idxs]))
    c = float(bars.closes[idx])
    atr = _atr_at(ind, bars, idx)
    rv = float(ind["relative_volume"][idx]) if math.isfinite(ind["relative_volume"][idx]) else 1.0
    if c > or_hi:
        return {"state": "CONFIRMED", "dir": "long", "observed": [f"Opening range breakout above {or_hi:.4f} (rel_vol={rv:.2f})"], "missing": [], "levels": {"or_high": or_hi, "or_low": or_lo, "entry_ref": c}, "invalidation": or_lo, "support": [f"Session={session}"], "contra": [] if rv >= 1.0 else ["Below-average breakout volume"]}
    if c < or_lo:
        return {"state": "CONFIRMED", "dir": "short", "observed": [f"Opening range breakdown below {or_lo:.4f} (rel_vol={rv:.2f})"], "missing": [], "levels": {"or_high": or_hi, "or_low": or_lo, "entry_ref": c}, "invalidation": or_hi, "support": [f"Session={session}"], "contra": [] if rv >= 1.0 else ["Below-average breakout volume"]}
    return {"state": "DEVELOPING", "dir": "neutral", "observed": [f"Opening range [{or_lo:.4f}, {or_hi:.4f}] established"], "missing": ["Close outside opening range"], "levels": {"or_high": or_hi, "or_low": or_lo}, "invalidation": None, "support": [], "contra": []}


def _eval_a13(bars: BarSeries, idx: int, ind: dict[str, np.ndarray], params: dict[str, Any]) -> dict[str, Any]:
    if idx < 2:
        return {"state": "INSUFFICIENT_DATA", "dir": "neutral", "observed": [], "missing": ["Prior bar"], "levels": {}, "invalidation": None, "support": [], "contra": []}
    min_gap = float(params.get("min_gap_atr", 0.3))
    max_gap = float(params.get("max_gap_atr", 2.5))
    prev_c = float(bars.closes[idx - 1])
    o, h, l, c = float(bars.opens[idx]), float(bars.highs[idx]), float(bars.lows[idx]), float(bars.closes[idx])
    atr = _atr_at(ind, bars, idx)
    gap = o - prev_c
    gap_atr = abs(gap) / atr
    if min_gap <= gap_atr <= max_gap:
        # Gap fill fades initial gap toward prev_c if price starts reverting
        if gap > 0 and c < o and l > prev_c:
            return {"state": "CONFIRMED", "dir": "short", "observed": [f"Upward gap ({gap_atr:.2f} ATR) fading back toward prior close {prev_c:.4f}"], "missing": [], "levels": {"prior_close": prev_c, "gap_open": o, "entry_ref": c}, "invalidation": h + 0.2 * atr, "support": ["Unfilled gap target remaining"], "contra": ["Gap continuation risk if high is reclaimed"]}
        if gap < 0 and c > o and h < prev_c:
            return {"state": "CONFIRMED", "dir": "long", "observed": [f"Downward gap ({gap_atr:.2f} ATR) filling back toward prior close {prev_c:.4f}"], "missing": [], "levels": {"prior_close": prev_c, "gap_open": o, "entry_ref": c}, "invalidation": l - 0.2 * atr, "support": ["Unfilled gap target remaining"], "contra": ["Gap continuation risk if low breaks"]}
        return {"state": "DEVELOPING", "dir": "short" if gap > 0 else "long", "observed": [f"Opening gap of {gap_atr:.2f} ATR detected"], "missing": ["Counter-gap reversal bar"], "levels": {"prior_close": prev_c, "gap_open": o}, "invalidation": None, "support": [], "contra": []}
    return {"state": "NO_SETUP", "dir": "neutral", "observed": [f"Gap size {gap_atr:.2f} ATR outside [{min_gap}, {max_gap}]"], "missing": ["Normalized gap within bounds"], "levels": {}, "invalidation": None, "support": [], "contra": []}


def _eval_a14(bars: BarSeries, idx: int, ind: dict[str, np.ndarray], params: dict[str, Any]) -> dict[str, Any]:
    if idx < 2:
        return {"state": "INSUFFICIENT_DATA", "dir": "neutral", "observed": [], "missing": ["Prior bar"], "levels": {}, "invalidation": None, "support": [], "contra": []}
    min_gap = float(params.get("min_gap_atr", 0.5))
    min_rv = float(params.get("min_rel_vol", 1.2))
    prev_c = float(bars.closes[idx - 1])
    o, h, l, c = float(bars.opens[idx]), float(bars.highs[idx]), float(bars.lows[idx]), float(bars.closes[idx])
    atr = _atr_at(ind, bars, idx)
    rv = float(ind["relative_volume"][idx]) if math.isfinite(ind["relative_volume"][idx]) else 1.0
    gap = o - prev_c
    gap_atr = abs(gap) / atr
    if gap_atr >= min_gap:
        if gap > 0 and c > o and rv >= min_rv:
            return {"state": "CONFIRMED", "dir": "long", "observed": [f"Gap-and-Go up ({gap_atr:.2f} ATR) with rel_vol={rv:.2f}"], "missing": [], "levels": {"gap_open": o, "prior_close": prev_c, "entry_ref": c}, "invalidation": l - 0.2 * atr, "support": ["Momentum continuation + volume expansion"], "contra": []}
        if gap < 0 and c < o and rv >= min_rv:
            return {"state": "CONFIRMED", "dir": "short", "observed": [f"Gap-and-Go down ({gap_atr:.2f} ATR) with rel_vol={rv:.2f}"], "missing": [], "levels": {"gap_open": o, "prior_close": prev_c, "entry_ref": c}, "invalidation": h + 0.2 * atr, "support": ["Momentum continuation + volume expansion"], "contra": []}
        return {"state": "DEVELOPING", "dir": "long" if gap > 0 else "short", "observed": [f"Gap {gap_atr:.2f} ATR detected, rel_vol={rv:.2f}"], "missing": ["Directional follow-through + relative volume confirmation"], "levels": {"gap_open": o}, "invalidation": None, "support": [], "contra": []}
    return {"state": "NO_SETUP", "dir": "neutral", "observed": ["No qualifying opening gap"], "missing": [f"Gap >= {min_gap} ATR"], "levels": {}, "invalidation": None, "support": [], "contra": []}


def _eval_a15(bars: BarSeries, idx: int, ind: dict[str, np.ndarray], params: dict[str, Any]) -> dict[str, Any]:
    if idx < 1:
        return {"state": "INSUFFICIENT_DATA", "dir": "neutral", "observed": [], "missing": ["Prior session bar"], "levels": {}, "invalidation": None, "support": [], "contra": []}
    _, dates = session_mask(bars.stamps[: idx + 1], session_name="asian", tz_name=str(params.get("tz", "UTC")))
    today = dates[idx]
    prev_idxs = [i for i in range(idx) if dates[i] != today]
    if prev_idxs:
        prev_day = dates[prev_idxs[-1]]
        day_bars = [i for i in prev_idxs if dates[i] == prev_day]
        pdh = float(np.max(bars.highs[day_bars]))
        pdl = float(np.min(bars.lows[day_bars]))
    else:
        pdh = float(bars.highs[idx - 1])
        pdl = float(bars.lows[idx - 1])
    c = float(bars.closes[idx])
    atr = _atr_at(ind, bars, idx)
    res = detect_breakout_retest(bars, pdh, pdl, idx, breakout_lookback=3)
    if res["event"] in ("breakout", "retest_confirmed"):
        d = res["direction"]
        inv = pdh - 0.5 * atr if d == "long" else pdl + 0.5 * atr
        return {"state": "CONFIRMED", "dir": d, "observed": [f"PDH/PDL {res['event']} at {res['level']:.4f}"], "missing": [], "levels": {"pdh": pdh, "pdl": pdl, "entry_ref": c}, "invalidation": inv, "support": ["Prior session extreme breach"], "contra": []}
    if res["event"] == "false_breakout":
        d = res["direction"]
        inv = float(bars.highs[idx]) + 0.2 * atr if d == "short" else float(bars.lows[idx]) - 0.2 * atr
        return {"state": "CONFIRMED", "dir": d, "observed": [f"PDH/PDL rejection at {res['level']:.4f}"], "missing": [], "levels": {"pdh": pdh, "pdl": pdl, "entry_ref": c}, "invalidation": inv, "support": ["Rejection back inside prior day range"], "contra": []}
    return {"state": "NO_SETUP", "dir": "neutral", "observed": [f"Price inside PDH/PDL [{pdl:.4f}, {pdh:.4f}]"], "missing": ["Breakout or rejection of PDH/PDL"], "levels": {"pdh": pdh, "pdl": pdl}, "invalidation": None, "support": [], "contra": []}


def _eval_a16(bars: BarSeries, idx: int, ind: dict[str, np.ndarray], params: dict[str, Any], htf_bars: BarSeries | None = None) -> dict[str, Any]:
    htf_factor = max(2, int(params.get("htf_factor", 4)))
    itf_factor = max(2, int(params.get("itf_factor", 2)))
    ltf_trend, _, _ = _trend_direction(bars, idx, 14)

    if htf_bars is not None:
        htf_trend, _, _ = _trend_direction(htf_bars, len(htf_bars) - 1, 14)
        itf_trend = ltf_trend
    else:
        # Causal synthetic aggregation strictly from completed chunks <= idx
        def _agg_trend(factor: int) -> str:
            usable = ((idx + 1) // factor) * factor
            if usable < factor * 4:
                return "range"
            chunks_c = bars.closes[:usable].reshape(-1, factor)[:, -1]
            e_fast = ema_series(chunks_c, min(5, len(chunks_c) - 1))
            e_slow = ema_series(chunks_c, min(12, len(chunks_c) - 1))
            if math.isfinite(e_fast[-1]) and math.isfinite(e_slow[-1]):
                if e_fast[-1] > e_slow[-1] * 1.001:
                    return "uptrend"
                if e_fast[-1] < e_slow[-1] * 0.999:
                    return "downtrend"
            return "range"

        htf_trend = _agg_trend(htf_factor)
        itf_trend = _agg_trend(itf_factor)

    atr = _atr_at(ind, bars, idx)
    c = float(bars.closes[idx])
    if htf_trend == itf_trend == ltf_trend and htf_trend in ("uptrend", "downtrend"):
        d = "long" if htf_trend == "uptrend" else "short"
        inv = c - 1.5 * atr if d == "long" else c + 1.5 * atr
        return {"state": "CONFIRMED", "dir": d, "observed": [f"HTF={htf_trend}, ITF={itf_trend}, LTF={ltf_trend} aligned"], "missing": [], "levels": {"entry_ref": c}, "invalidation": inv, "support": ["Full multi-timeframe directional alignment"], "contra": []}
    if htf_trend != ltf_trend and htf_trend != "range" and ltf_trend != "range":
        return {"state": "INVALIDATED", "dir": "neutral", "observed": [f"HTF ({htf_trend}) disagrees with LTF ({ltf_trend})"], "missing": ["LTF alignment with HTF"], "levels": {}, "invalidation": c, "support": [], "contra": ["Timeframe disagreement"]}
    return {"state": "DEVELOPING", "dir": "long" if htf_trend == "uptrend" else "short" if htf_trend == "downtrend" else "neutral", "observed": [f"HTF={htf_trend}, ITF={itf_trend}, LTF={ltf_trend}"], "missing": ["Alignment across all three timeframes"], "levels": {}, "invalidation": None, "support": [], "contra": []}


_HANDLERS = {
    "A01": _eval_a01,
    "A02": _eval_a02,
    "A03": _eval_a03,
    "A04": _eval_a04,
    "A05": _eval_a05,
    "A06": _eval_a06,
    "A07": _eval_a07,
    "A08": _eval_a08,
    "A09": _eval_a09,
    "A10": _eval_a10,
    "A11": _eval_a11,
    "A12": _eval_a12,
    "A13": _eval_a13,
    "A14": _eval_a14,
    "A15": _eval_a15,
}


def evaluate(strategy_id: str, data: dict[str, Any], params: dict[str, Any] | None = None, context: dict[str, Any] | None = None) -> dict[str, Any]:
    """Evaluate Category A strategy (A01–A16) at latest completed bar with Section 13 signal schema."""
    sid = strategy_id.strip().upper()
    if sid not in _HANDLERS and sid != "A16":
        raise ValueError(f"Unknown Category A strategy ID: {strategy_id}")
    bars = parse_bars(data.get("bars"))
    p = params or {}
    ind = compute_indicators(bars, lookback=int(p.get("lookback", 14)))
    regime = detect_market_regime(bars)
    idx = len(bars) - 1
    if sid == "A16":
        htf = parse_bars(data["htf_bars"]) if data.get("htf_bars") else None
        raw = _eval_a16(bars, idx, ind, p, htf_bars=htf)
    else:
        raw = _HANDLERS[sid](bars, idx, ind, p)
    meta = ctx_meta(context, bars)
    entry_ref = raw["levels"].get("entry_ref", float(bars.closes[idx]))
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
        known_limitations=["Completed-bar price-action rule evaluation only; unvalidated out-of-sample profitability."],
    )


def generate_signals(strategy_id: str, data: dict[str, Any], params: dict[str, Any] | None = None) -> list[int]:
    """Generate causal bar-by-bar directional signals (+1, -1, 0) for backtesting without look-ahead."""
    sid = strategy_id.strip().upper()
    bars = parse_bars(data.get("bars"))
    p = params or {}
    ind = compute_indicators(bars, lookback=int(p.get("lookback", 14)))
    n = len(bars)
    signals = [0] * n
    warmup = min(max(5, int(p.get("warmup", 15))), max(2, n - 2))
    for idx in range(warmup, n):
        if sid == "A16":
            res = _eval_a16(bars, idx, ind, p, htf_bars=None)
        else:
            res = _HANDLERS[sid](bars, idx, ind, p)
        if res["state"] == "CONFIRMED":
            signals[idx] = 1 if res["dir"] == "long" else -1 if res["dir"] == "short" else 0
    return signals
