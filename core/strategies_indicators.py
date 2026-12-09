"""Category C: Technical Indicator Strategies (C01–C14) reusing Sierra indicator engines."""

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
    detect_market_regime,
    ema_series,
    hypothetical_risk,
    parse_bars,
    sma_series,
)


def _atr(ind: dict[str, np.ndarray], bars: BarSeries, idx: int) -> float:
    v = float(ind["atr_wilder"][idx]) if math.isfinite(ind["atr_wilder"][idx]) else float(np.mean(bars.highs[: idx + 1] - bars.lows[: idx + 1]))
    return max(v, 1e-9)


def _eval_c01(bars: BarSeries, idx: int, ind: dict[str, np.ndarray], params: dict[str, Any]) -> dict[str, Any]:
    ma_type = str(params.get("ma_type", "ema")).lower()
    fast_p = int(params.get("fast", 12))
    slow_p = int(params.get("slow", 26))
    if slow_p <= fast_p:
        raise ValueError("slow period must exceed fast period.")
    if idx < slow_p:
        return {"state": "INSUFFICIENT_DATA", "dir": "neutral", "observed": [], "missing": [f"{slow_p + 1} bars"], "levels": {}, "invalidation": None, "support": [], "contra": []}
    fn = ema_series if ma_type == "ema" else sma_series
    f_arr = fn(bars.closes[: idx + 1], fast_p)
    s_arr = fn(bars.closes[: idx + 1], slow_p)
    f0, f1 = float(f_arr[idx - 1]), float(f_arr[idx])
    s0, s1 = float(s_arr[idx - 1]), float(s_arr[idx])
    adx = float(ind["adx_wilder"][idx]) if math.isfinite(ind["adx_wilder"][idx]) else 20.0
    min_adx = float(params.get("filter_adx", 0.0))
    atr = _atr(ind, bars, idx)
    c = float(bars.closes[idx])
    if adx < min_adx:
        return {"state": "NO_SETUP", "dir": "neutral", "observed": [f"ADX {adx:.1f} below trend filter {min_adx:.1f}"], "missing": ["ADX trend strength"], "levels": {"fast_ma": f1, "slow_ma": s1}, "invalidation": None, "support": [], "contra": ["Low trend strength filter active"]}
    if f0 <= s0 and f1 > s1:
        return {"state": "CONFIRMED", "dir": "long", "observed": [f"{ma_type.upper()}({fast_p}) crossed above {ma_type.upper()}({slow_p})"], "missing": [], "levels": {"fast_ma": f1, "slow_ma": s1, "entry_ref": c}, "invalidation": s1 - atr, "support": ["Bullish moving average crossover"], "contra": []}
    if f0 >= s0 and f1 < s1:
        return {"state": "CONFIRMED", "dir": "short", "observed": [f"{ma_type.upper()}({fast_p}) crossed below {ma_type.upper()}({slow_p})"], "missing": [], "levels": {"fast_ma": f1, "slow_ma": s1, "entry_ref": c}, "invalidation": s1 + atr, "support": ["Bearish moving average crossover"], "contra": []}
    bias = "long" if f1 > s1 else "short"
    return {"state": "DEVELOPING", "dir": bias, "observed": [f"Fast={f1:.4f}, Slow={s1:.4f} (no fresh crossover)"], "missing": ["Fresh crossover event"], "levels": {"fast_ma": f1, "slow_ma": s1}, "invalidation": None, "support": [], "contra": []}


def _eval_c02(bars: BarSeries, idx: int, ind: dict[str, np.ndarray], params: dict[str, Any]) -> dict[str, Any]:
    ema_p = int(params.get("ema_period", 20))
    adx_min = float(params.get("adx_min", 22.0))
    if idx < max(ema_p, 15):
        return {"state": "INSUFFICIENT_DATA", "dir": "neutral", "observed": [], "missing": ["Warmup bars"], "levels": {}, "invalidation": None, "support": [], "contra": []}
    ema = ema_series(bars.closes[: idx + 1], ema_p)
    adx = float(ind["adx_wilder"][idx]) if math.isfinite(ind["adx_wilder"][idx]) else 0.0
    slope = float(ema[idx] - ema[idx - 1]) if math.isfinite(ema[idx]) and math.isfinite(ema[idx - 1]) else 0.0
    c = float(bars.closes[idx])
    atr = _atr(ind, bars, idx)
    # Causal +DI / -DI check
    up = np.diff(bars.highs[: idx + 1])
    dn = -np.diff(bars.lows[: idx + 1])
    u14 = up[-min(14, len(up)):]
    d14 = dn[-min(14, len(dn)):]
    pdm = float(np.mean(np.where((u14 > d14) & (u14 > 0), u14, 0.0)))
    mdm = float(np.mean(np.where((d14 > u14) & (d14 > 0), d14, 0.0)))
    if adx >= adx_min and c > float(ema[idx]) and slope > 0 and pdm > mdm:
        return {"state": "CONFIRMED", "dir": "long", "observed": [f"Uptrend: close > EMA({ema_p}), positive slope, ADX={adx:.1f} >= {adx_min}, +DI>-DI"], "missing": [], "levels": {"ema": float(ema[idx]), "entry_ref": c, "trailing_stop": c - 2.0 * atr}, "invalidation": float(ema[idx]) - atr, "support": [f"ADX={adx:.1f}"], "contra": []}
    if adx >= adx_min and c < float(ema[idx]) and slope < 0 and mdm > pdm:
        return {"state": "CONFIRMED", "dir": "short", "observed": [f"Downtrend: close < EMA({ema_p}), negative slope, ADX={adx:.1f} >= {adx_min}, -DI>+DI"], "missing": [], "levels": {"ema": float(ema[idx]), "entry_ref": c, "trailing_stop": c + 2.0 * atr}, "invalidation": float(ema[idx]) + atr, "support": [f"ADX={adx:.1f}"], "contra": []}
    return {"state": "NO_SETUP", "dir": "neutral", "observed": [f"ADX={adx:.1f}, EMA slope={slope:.5f}"], "missing": [f"ADX >= {adx_min} with aligned EMA slope and DMI"], "levels": {"ema": float(ema[idx])}, "invalidation": None, "support": [], "contra": []}


def _eval_c03(bars: BarSeries, idx: int, ind: dict[str, np.ndarray], params: dict[str, Any]) -> dict[str, Any]:
    ob = float(params.get("ob", 70.0))
    os_lv = float(params.get("os", 30.0))
    rsi = ind["rsi_wilder"]
    if idx < 16 or not math.isfinite(rsi[idx]) or not math.isfinite(rsi[idx - 1]):
        return {"state": "INSUFFICIENT_DATA", "dir": "neutral", "observed": [], "missing": ["RSI warmup"], "levels": {}, "invalidation": None, "support": [], "contra": []}
    r0, r1 = float(rsi[idx - 1]), float(rsi[idx])
    c = float(bars.closes[idx])
    atr = _atr(ind, bars, idx)
    # Check regular divergence across confirmed swings
    sw = causal_swings(bars.highs[: idx + 1], bars.lows[: idx + 1], left=2, right=2)
    sls = [s for s in sw["lows"] if s["confirmed_at"] <= idx and math.isfinite(rsi[s["index"]])]
    shs = [s for s in sw["highs"] if s["confirmed_at"] <= idx and math.isfinite(rsi[s["index"]])]
    bull_div = len(sls) >= 2 and sls[-1]["price"] < sls[-2]["price"] and rsi[sls[-1]["index"]] > rsi[sls[-2]["index"]]
    bear_div = len(shs) >= 2 and shs[-1]["price"] > shs[-2]["price"] and rsi[shs[-1]["index"]] < rsi[shs[-2]["index"]]
    hid_bull = len(sls) >= 2 and sls[-1]["price"] > sls[-2]["price"] and rsi[sls[-1]["index"]] < rsi[sls[-2]["index"]]
    hid_bear = len(shs) >= 2 and shs[-1]["price"] < shs[-2]["price"] and rsi[shs[-1]["index"]] > rsi[shs[-2]["index"]]

    if (r0 <= os_lv and r1 > os_lv) or (bull_div and r1 < 50.0) or (hid_bull and r1 > 40.0 and c > float(bars.opens[idx])):
        kind = "regular_bullish_divergence" if bull_div else "hidden_bullish_divergence" if hid_bull else "oversold_recovery"
        return {"state": "CONFIRMED", "dir": "long", "observed": [f"RSI={r1:.1f} ({kind})"], "missing": [], "levels": {"rsi": r1, "entry_ref": c}, "invalidation": float(bars.lows[idx]) - atr, "support": [kind], "contra": []}
    if (r0 >= ob and r1 < ob) or (bear_div and r1 > 50.0) or (hid_bear and r1 < 60.0 and c < float(bars.opens[idx])):
        kind = "regular_bearish_divergence" if bear_div else "hidden_bearish_divergence" if hid_bear else "overbought_rejection"
        return {"state": "CONFIRMED", "dir": "short", "observed": [f"RSI={r1:.1f} ({kind})"], "missing": [], "levels": {"rsi": r1, "entry_ref": c}, "invalidation": float(bars.highs[idx]) + atr, "support": [kind], "contra": []}
    return {"state": "NO_SETUP", "dir": "neutral", "observed": [f"RSI={r1:.1f}"], "missing": ["OB/OS cross or confirmed RSI divergence"], "levels": {"rsi": r1}, "invalidation": None, "support": [], "contra": []}


def _eval_c04(bars: BarSeries, idx: int, ind: dict[str, np.ndarray], params: dict[str, Any]) -> dict[str, Any]:
    macd = ind["macd_12_26"]
    sig = ind["macd_signal_9"]
    hist = ind["macd_histogram"]
    if idx < 35 or not math.isfinite(sig[idx]) or not math.isfinite(sig[idx - 1]):
        return {"state": "INSUFFICIENT_DATA", "dir": "neutral", "observed": [], "missing": ["MACD 35-bar warmup"], "levels": {}, "invalidation": None, "support": [], "contra": []}
    m0, m1 = float(macd[idx - 1]), float(macd[idx])
    s0, s1 = float(sig[idx - 1]), float(sig[idx])
    h0, h1 = float(hist[idx - 1]), float(hist[idx])
    c = float(bars.closes[idx])
    atr = _atr(ind, bars, idx)
    mode = str(params.get("mode", "signal_cross"))
    if mode == "zero_cross":
        if m0 <= 0 < m1:
            return {"state": "CONFIRMED", "dir": "long", "observed": [f"MACD zero-line bullish cross ({m1:.4f})"], "missing": [], "levels": {"macd": m1, "entry_ref": c}, "invalidation": c - 1.5 * atr, "support": ["Positive histogram"], "contra": []}
        if m0 >= 0 > m1:
            return {"state": "CONFIRMED", "dir": "short", "observed": [f"MACD zero-line bearish cross ({m1:.4f})"], "missing": [], "levels": {"macd": m1, "entry_ref": c}, "invalidation": c + 1.5 * atr, "support": ["Negative histogram"], "contra": []}
    else:
        if m0 <= s0 and m1 > s1:
            return {"state": "CONFIRMED", "dir": "long", "observed": [f"MACD bullish signal cross (hist={h1:.4f}, expanding={h1 > h0})"], "missing": [], "levels": {"macd": m1, "signal": s1, "entry_ref": c}, "invalidation": c - 1.5 * atr, "support": ["Signal-line cross"], "contra": []}
        if m0 >= s0 and m1 < s1:
            return {"state": "CONFIRMED", "dir": "short", "observed": [f"MACD bearish signal cross (hist={h1:.4f}, expanding={h1 < h0})"], "missing": [], "levels": {"macd": m1, "signal": s1, "entry_ref": c}, "invalidation": c + 1.5 * atr, "support": ["Signal-line cross"], "contra": []}
    return {"state": "DEVELOPING", "dir": "long" if m1 > s1 else "short", "observed": [f"MACD={m1:.4f}, Signal={s1:.4f}, Hist={h1:.4f}"], "missing": ["Fresh MACD crossover"], "levels": {"macd": m1, "signal": s1}, "invalidation": None, "support": [], "contra": []}


def _eval_c05(bars: BarSeries, idx: int, ind: dict[str, np.ndarray], params: dict[str, Any]) -> dict[str, Any]:
    mult = float(params.get("multiplier", 1.5))
    if idx < 15:
        return {"state": "INSUFFICIENT_DATA", "dir": "neutral", "observed": [], "missing": ["ATR warmup"], "levels": {}, "invalidation": None, "support": [], "contra": []}
    atr = _atr(ind, bars, idx)
    prev_c = float(bars.closes[idx - 1])
    c = float(bars.closes[idx])
    up_lvl = prev_c + mult * atr
    dn_lvl = prev_c - mult * atr
    if c > up_lvl:
        return {"state": "CONFIRMED", "dir": "long", "observed": [f"ATR volatility breakout above {up_lvl:.4f} ({mult}*ATR)"], "missing": [], "levels": {"upper_threshold": up_lvl, "lower_threshold": dn_lvl, "entry_ref": c}, "invalidation": prev_c, "support": [f"Move={(c-prev_c)/atr:.2f} ATR"], "contra": []}
    if c < dn_lvl:
        return {"state": "CONFIRMED", "dir": "short", "observed": [f"ATR volatility breakdown below {dn_lvl:.4f} ({mult}*ATR)"], "missing": [], "levels": {"upper_threshold": up_lvl, "lower_threshold": dn_lvl, "entry_ref": c}, "invalidation": prev_c, "support": [f"Move={(prev_c-c)/atr:.2f} ATR"], "contra": []}
    return {"state": "NO_SETUP", "dir": "neutral", "observed": [f"Price within +/-{mult} ATR band [{dn_lvl:.4f}, {up_lvl:.4f}]"], "missing": ["Close beyond ATR breakout threshold"], "levels": {"upper_threshold": up_lvl, "lower_threshold": dn_lvl}, "invalidation": None, "support": [], "contra": []}


def _eval_c06(bars: BarSeries, idx: int, ind: dict[str, np.ndarray], params: dict[str, Any]) -> dict[str, Any]:
    bu, bl, sma = ind["bollinger_upper"], ind["bollinger_lower"], ind["sma"]
    if idx < 15 or not math.isfinite(bu[idx]) or not math.isfinite(bl[idx]):
        return {"state": "INSUFFICIENT_DATA", "dir": "neutral", "observed": [], "missing": ["Bollinger warmup"], "levels": {}, "invalidation": None, "support": [], "contra": []}
    adx = float(ind["adx_wilder"][idx]) if math.isfinite(ind["adx_wilder"][idx]) else 20.0
    max_adx = float(params.get("max_adx", 26.0))
    c, o = float(bars.closes[idx]), float(bars.opens[idx])
    atr = _atr(ind, bars, idx)
    if adx > max_adx:
        return {"state": "INVALIDATED", "dir": "neutral", "observed": [f"ADX={adx:.1f} > {max_adx:.1f} (trending regime unsuitable for BB mean reversion)"], "missing": [], "levels": {}, "invalidation": None, "support": [], "contra": ["Strong trend breaks band mean reversion"]}
    if float(bars.lows[idx]) <= float(bl[idx]) and c > o:
        return {"state": "CONFIRMED", "dir": "long", "observed": [f"Lower Bollinger Band ({bl[idx]:.4f}) rejection toward SMA ({sma[idx]:.4f})"], "missing": [], "levels": {"bb_lower": float(bl[idx]), "sma": float(sma[idx]), "bb_upper": float(bu[idx]), "entry_ref": c}, "invalidation": float(bars.lows[idx]) - 0.5 * atr, "support": [f"ADX={adx:.1f} non-trending"], "contra": []}
    if float(bars.highs[idx]) >= float(bu[idx]) and c < o:
        return {"state": "CONFIRMED", "dir": "short", "observed": [f"Upper Bollinger Band ({bu[idx]:.4f}) rejection toward SMA ({sma[idx]:.4f})"], "missing": [], "levels": {"bb_lower": float(bl[idx]), "sma": float(sma[idx]), "bb_upper": float(bu[idx]), "entry_ref": c}, "invalidation": float(bars.highs[idx]) + 0.5 * atr, "support": [f"ADX={adx:.1f} non-trending"], "contra": []}
    return {"state": "NO_SETUP", "dir": "neutral", "observed": [f"Inside Bollinger bands [{bl[idx]:.4f}, {bu[idx]:.4f}]"], "missing": ["Outer band test + rejection candle"], "levels": {"bb_lower": float(bl[idx]), "bb_upper": float(bu[idx])}, "invalidation": None, "support": [], "contra": []}


def _eval_c07(bars: BarSeries, idx: int, ind: dict[str, np.ndarray], params: dict[str, Any]) -> dict[str, Any]:
    bu, bl = ind["bollinger_upper"], ind["bollinger_lower"]
    ku, kl = ind["keltner_upper"], ind["keltner_lower"]
    if idx < 16 or not math.isfinite(bu[idx - 1]) or not math.isfinite(ku[idx - 1]):
        return {"state": "INSUFFICIENT_DATA", "dir": "neutral", "observed": [], "missing": ["Squeeze warmup"], "levels": {}, "invalidation": None, "support": [], "contra": []}
    was_sq = bu[idx - 1] < ku[idx - 1] and bl[idx - 1] > kl[idx - 1]
    is_sq = bu[idx] < ku[idx] and bl[idx] > kl[idx]
    mom = float(ind["macd_histogram"][idx]) if math.isfinite(ind["macd_histogram"][idx]) else float(bars.closes[idx] - bars.closes[idx - 1])
    c = float(bars.closes[idx])
    atr = _atr(ind, bars, idx)
    if was_sq and not is_sq:
        d = "long" if mom >= 0 else "short"
        inv = c - 1.5 * atr if d == "long" else c + 1.5 * atr
        return {"state": "CONFIRMED", "dir": d, "observed": [f"Squeeze fired (BB expanded outside KC, momentum={mom:.4f})"], "missing": [], "levels": {"bb_upper": float(bu[idx]), "bb_lower": float(bl[idx]), "entry_ref": c}, "invalidation": inv, "support": ["Volatility compression release"], "contra": []}
    if is_sq:
        return {"state": "DEVELOPING", "dir": "long" if mom > 0 else "short", "observed": ["Bollinger Bands inside Keltner Channels (compression active)"], "missing": ["Squeeze release expansion bar"], "levels": {"kc_upper": float(ku[idx]), "kc_lower": float(kl[idx])}, "invalidation": None, "support": [], "contra": []}
    return {"state": "NO_SETUP", "dir": "neutral", "observed": ["No Bollinger-Keltner squeeze"], "missing": ["BB compression inside KC"], "levels": {}, "invalidation": None, "support": [], "contra": []}


def _eval_c08_c09(bars: BarSeries, idx: int, ind: dict[str, np.ndarray], params: dict[str, Any], reversion: bool) -> dict[str, Any]:
    vwap = ind["rolling_vwap_proxy"]
    if idx < 15 or not math.isfinite(vwap[idx]) or not math.isfinite(vwap[idx - 1]):
        return {"state": "INSUFFICIENT_DATA", "dir": "neutral", "observed": [], "missing": ["VWAP warmup"], "levels": {}, "invalidation": None, "support": [], "contra": []}
    v = float(vwap[idx])
    v_prev = float(vwap[idx - 1])
    c = float(bars.closes[idx])
    atr = _atr(ind, bars, idx)
    z_th = float(params.get("z_threshold", 2.0))
    dist = c - v
    z_dist = dist / atr
    rv = float(ind["relative_volume"][idx]) if math.isfinite(ind["relative_volume"][idx]) else 1.0
    if reversion:
        if z_dist <= -z_th and c > float(bars.opens[idx]):
            return {"state": "CONFIRMED", "dir": "long", "observed": [f"Price extended {z_dist:.2f} ATR below VWAP proxy ({v:.4f}) with bounce"], "missing": [], "levels": {"vwap": v, "entry_ref": c}, "invalidation": float(bars.lows[idx]) - 0.5 * atr, "support": ["Standardized VWAP deviation extreme"], "contra": ["Uses OHLCV bar-price VWAP proxy"]}
        if z_dist >= z_th and c < float(bars.opens[idx]):
            return {"state": "CONFIRMED", "dir": "short", "observed": [f"Price extended +{z_dist:.2f} ATR above VWAP proxy ({v:.4f}) with rejection"], "missing": [], "levels": {"vwap": v, "entry_ref": c}, "invalidation": float(bars.highs[idx]) + 0.5 * atr, "support": ["Standardized VWAP deviation extreme"], "contra": ["Uses OHLCV bar-price VWAP proxy"]}
        return {"state": "NO_SETUP", "dir": "neutral", "observed": [f"VWAP distance={z_dist:.2f} ATR"], "missing": [f"|distance| >= {z_th} ATR + counter-move"], "levels": {"vwap": v}, "invalidation": None, "support": [], "contra": []}
    # Continuation
    min_rv = float(params.get("min_rel_vol", 1.0))
    slope = v - v_prev
    if c > v and slope > 0 and float(bars.lows[idx]) <= v * 1.003 and rv >= min_rv:
        return {"state": "CONFIRMED", "dir": "long", "observed": [f"Bullish VWAP continuation (slope>0, pullback held {v:.4f})"], "missing": [], "levels": {"vwap": v, "entry_ref": c}, "invalidation": v - 0.5 * atr, "support": [f"RelVol={rv:.2f}"], "contra": []}
    if c < v and slope < 0 and float(bars.highs[idx]) >= v * 0.997 and rv >= min_rv:
        return {"state": "CONFIRMED", "dir": "short", "observed": [f"Bearish VWAP continuation (slope<0, pullback rejected {v:.4f})"], "missing": [], "levels": {"vwap": v, "entry_ref": c}, "invalidation": v + 0.5 * atr, "support": [f"RelVol={rv:.2f}"], "contra": []}
    return {"state": "DEVELOPING" if abs(z_dist) < 1.0 else "NO_SETUP", "dir": "long" if c > v else "short", "observed": [f"Close={c:.4f}, VWAP={v:.4f}, slope={slope:.5f}"], "missing": ["Pullback hold at VWAP + volume"], "levels": {"vwap": v}, "invalidation": None, "support": [], "contra": []}


def _eval_c10(bars: BarSeries, idx: int, ind: dict[str, np.ndarray], params: dict[str, Any]) -> dict[str, Any]:
    mult = float(params.get("multiplier", 3.0))
    if idx < 15:
        return {"state": "INSUFFICIENT_DATA", "dir": "neutral", "observed": [], "missing": ["ATR warmup"], "levels": {}, "invalidation": None, "support": [], "contra": []}
    atr_arr = ind["atr_wilder"]
    n = idx + 1
    hl2 = 0.5 * (bars.highs[:n] + bars.lows[:n])
    final_up = np.zeros(n)
    final_dn = np.zeros(n)
    trend = np.ones(n, dtype=int)
    for i in range(n):
        a = float(atr_arr[i]) if math.isfinite(atr_arr[i]) else float(bars.highs[i] - bars.lows[i])
        up_b = float(hl2[i] + mult * a)
        dn_b = float(hl2[i] - mult * a)
        if i == 0:
            final_up[i], final_dn[i] = up_b, dn_b
            continue
        final_up[i] = up_b if (up_b < final_up[i - 1] or bars.closes[i - 1] > final_up[i - 1]) else final_up[i - 1]
        final_dn[i] = dn_b if (dn_b > final_dn[i - 1] or bars.closes[i - 1] < final_dn[i - 1]) else final_dn[i - 1]
        if trend[i - 1] == -1 and bars.closes[i] > final_up[i - 1]:
            trend[i] = 1
        elif trend[i - 1] == 1 and bars.closes[i] < final_dn[i - 1]:
            trend[i] = -1
        else:
            trend[i] = trend[i - 1]

    c = float(bars.closes[idx])
    st_line = float(final_dn[idx] if trend[idx] == 1 else final_up[idx])
    if trend[idx] == 1 and trend[idx - 1] == -1:
        return {"state": "CONFIRMED", "dir": "long", "observed": [f"Supertrend flipped bullish above {st_line:.4f}"], "missing": [], "levels": {"supertrend": st_line, "entry_ref": c}, "invalidation": st_line, "support": ["ATR trailing band flip"], "contra": []}
    if trend[idx] == -1 and trend[idx - 1] == 1:
        return {"state": "CONFIRMED", "dir": "short", "observed": [f"Supertrend flipped bearish below {st_line:.4f}"], "missing": [], "levels": {"supertrend": st_line, "entry_ref": c}, "invalidation": st_line, "support": ["ATR trailing band flip"], "contra": []}
    return {"state": "DEVELOPING", "dir": "long" if trend[idx] == 1 else "short", "observed": [f"Supertrend active {'bullish' if trend[idx]==1 else 'bearish'} at {st_line:.4f}"], "missing": ["Fresh Supertrend flip"], "levels": {"supertrend": st_line}, "invalidation": st_line, "support": [], "contra": []}


def _eval_c11(bars: BarSeries, idx: int, ind: dict[str, np.ndarray], params: dict[str, Any]) -> dict[str, Any]:
    t_p = int(params.get("tenkan", 9))
    k_p = int(params.get("kijun", 26))
    b_p = int(params.get("senkou_b", 52))
    # Strictly causal: to have cloud at bar idx shifted forward by k_p, we need bar idx - k_p >= b_p - 1
    if idx < b_p + k_p:
        return {"state": "INSUFFICIENT_DATA", "dir": "neutral", "observed": [], "missing": [f"{b_p + k_p + 1} bars for causal Ichimoku cloud"], "levels": {}, "invalidation": None, "support": [], "contra": []}

    def _mid(end_i: int, w: int) -> float:
        return 0.5 * (float(np.max(bars.highs[end_i - w + 1 : end_i + 1])) + float(np.min(bars.lows[end_i - w + 1 : end_i + 1])))

    tenkan = _mid(idx, t_p)
    kijun = _mid(idx, k_p)
    # Cloud active at idx was computed at idx - k_p (zero future leakage!)
    cloud_src = idx - k_p
    senkou_a = 0.5 * (_mid(cloud_src, t_p) + _mid(cloud_src, k_p))
    senkou_b = _mid(cloud_src, b_p)
    cloud_hi, cloud_lo = max(senkou_a, senkou_b), min(senkou_a, senkou_b)
    # Causal Chikou span check: current close vs close k_p bars ago
    chikou_bull = float(bars.closes[idx]) > float(bars.closes[idx - k_p])
    chikou_bear = float(bars.closes[idx]) < float(bars.closes[idx - k_p])
    c = float(bars.closes[idx])
    atr = _atr(ind, bars, idx)
    if c > cloud_hi and tenkan > kijun and chikou_bull:
        return {"state": "CONFIRMED", "dir": "long", "observed": [f"Price ({c:.4f}) above causal Kumo [{cloud_lo:.4f}, {cloud_hi:.4f}], Tenkan>Kijun, Chikou>price[t-{k_p}]"], "missing": [], "levels": {"tenkan": tenkan, "kijun": kijun, "cloud_hi": cloud_hi, "cloud_lo": cloud_lo, "entry_ref": c}, "invalidation": min(kijun, cloud_lo) - 0.2 * atr, "support": ["Full causal Ichimoku alignment"], "contra": []}
    if c < cloud_lo and tenkan < kijun and chikou_bear:
        return {"state": "CONFIRMED", "dir": "short", "observed": [f"Price ({c:.4f}) below causal Kumo [{cloud_lo:.4f}, {cloud_hi:.4f}], Tenkan<Kijun, Chikou<price[t-{k_p}]"], "missing": [], "levels": {"tenkan": tenkan, "kijun": kijun, "cloud_hi": cloud_hi, "cloud_lo": cloud_lo, "entry_ref": c}, "invalidation": max(kijun, cloud_hi) + 0.2 * atr, "support": ["Full causal Ichimoku alignment"], "contra": []}
    return {"state": "DEVELOPING", "dir": "neutral", "observed": [f"Causal cloud [{cloud_lo:.4f}, {cloud_hi:.4f}], Tenkan={tenkan:.4f}, Kijun={kijun:.4f}"], "missing": ["Price outside Kumo + TK + Chikou alignment"], "levels": {"cloud_hi": cloud_hi, "cloud_lo": cloud_lo}, "invalidation": None, "support": [], "contra": []}


def _eval_c12_c13(bars: BarSeries, idx: int, ind: dict[str, np.ndarray], params: dict[str, Any], turtle: bool) -> dict[str, Any]:
    ent_p = int(params.get("entry_period", 20))
    ext_p = int(params.get("exit_period", 10))
    if idx < ent_p + 1:
        return {"state": "INSUFFICIENT_DATA", "dir": "neutral", "observed": [], "missing": [f"{ent_p + 2} bars"], "levels": {}, "invalidation": None, "support": [], "contra": []}
    up_ch = float(np.max(bars.highs[idx - ent_p : idx]))
    dn_ch = float(np.min(bars.lows[idx - ent_p : idx]))
    exit_lo = float(np.min(bars.lows[idx - ext_p : idx]))
    exit_hi = float(np.max(bars.highs[idx - ext_p : idx]))
    c = float(bars.closes[idx])
    atr = _atr(ind, bars, idx)
    extra_note = f" (ATR N={atr:.4f}, 2N stop)" if turtle else ""
    if c > up_ch:
        return {"state": "CONFIRMED", "dir": "long", "observed": [f"{ent_p}-bar upper Donchian breakout above {up_ch:.4f}{extra_note}"], "missing": [], "levels": {"donchian_high": up_ch, "exit_low": exit_lo, "entry_ref": c}, "invalidation": c - 2.0 * atr if turtle else exit_lo, "support": ["Channel expansion"], "contra": []}
    if c < dn_ch:
        return {"state": "CONFIRMED", "dir": "short", "observed": [f"{ent_p}-bar lower Donchian breakdown below {dn_ch:.4f}{extra_note}"], "missing": [], "levels": {"donchian_low": dn_ch, "exit_high": exit_hi, "entry_ref": c}, "invalidation": c + 2.0 * atr if turtle else exit_hi, "support": ["Channel expansion"], "contra": []}
    return {"state": "NO_SETUP", "dir": "neutral", "observed": [f"Inside {ent_p}-bar channel [{dn_ch:.4f}, {up_ch:.4f}]"], "missing": ["Channel breakout close"], "levels": {"donchian_high": up_ch, "donchian_low": dn_ch}, "invalidation": None, "support": [], "contra": []}


def _eval_c14(bars: BarSeries, idx: int, ind: dict[str, np.ndarray], params: dict[str, Any]) -> dict[str, Any]:
    if idx < 30:
        return {"state": "INSUFFICIENT_DATA", "dir": "neutral", "observed": [], "missing": ["At least 31 bars for multi-indicator correlation check"], "levels": {}, "invalidation": None, "support": [], "contra": []}
    weights = params.get("weights") or {"trend": 0.4, "momentum": 0.3, "volume": 0.3}
    # Sub-signals in [-1, +1]
    sma = ind["sma"]
    rsi = ind["rsi_wilder"]
    macd_h = ind["macd_histogram"]
    vwap = ind["rolling_vwap_proxy"]
    win = slice(max(15, idx - 25), idx + 1)
    s_trend = np.where(bars.closes[win] > sma[win], 1.0, -1.0)
    s_mom = np.where(rsi[win] > 55.0, 1.0, np.where(rsi[win] < 45.0, -1.0, 0.0))
    s_macd = np.where(macd_h[win] > 0, 1.0, -1.0)
    s_vol = np.where(bars.closes[win] > vwap[win], 1.0, -1.0)
    # Check pairwise correlation redundancy
    mat = np.vstack([s_trend, s_mom, s_macd, s_vol])
    redundant = []
    names = ["trend_sma", "momentum_rsi", "macd_hist", "vwap_bias"]
    max_corr = float(params.get("max_redundancy_corr", 0.85))
    for i in range(4):
        for j in range(i + 1, 4):
            sd_i, sd_j = float(np.std(mat[i])), float(np.std(mat[j]))
            if sd_i > 1e-9 and sd_j > 1e-9:
                corr = float(np.corrcoef(mat[i], mat[j])[0, 1])
                if abs(corr) >= max_corr:
                    redundant.append(f"{names[i]}~{names[j]} (r={corr:.2f})")

    score = float(weights.get("trend", 0.4)) * float(s_trend[-1]) + float(weights.get("momentum", 0.3)) * float(s_mom[-1]) + float(weights.get("volume", 0.3)) * float(s_vol[-1])
    c = float(bars.closes[idx])
    atr = _atr(ind, bars, idx)
    contra = [f"Redundant indicators detected: {', '.join(redundant)}"] if redundant else []
    if score >= 0.6:
        return {"state": "CONFIRMED", "dir": "long", "observed": [f"Weighted multi-indicator consensus score={score:.2f}"], "missing": [], "levels": {"consensus_score": score, "entry_ref": c}, "invalidation": c - 1.5 * atr, "support": ["Aligned trend/momentum/VWAP components"], "contra": contra}
    if score <= -0.6:
        return {"state": "CONFIRMED", "dir": "short", "observed": [f"Weighted multi-indicator consensus score={score:.2f}"], "missing": [], "levels": {"consensus_score": score, "entry_ref": c}, "invalidation": c + 1.5 * atr, "support": ["Aligned bearish components"], "contra": contra}
    return {"state": "DEVELOPING", "dir": "neutral", "observed": [f"Mixed indicator consensus score={score:.2f}"], "missing": ["Consensus |score| >= 0.60"], "levels": {"consensus_score": score}, "invalidation": None, "support": [], "contra": contra}


_HANDLERS = {
    "C01": _eval_c01,
    "C02": _eval_c02,
    "C03": _eval_c03,
    "C04": _eval_c04,
    "C05": _eval_c05,
    "C06": _eval_c06,
    "C07": _eval_c07,
    "C08": lambda b, i, d, p: _eval_c08_c09(b, i, d, p, True),
    "C09": lambda b, i, d, p: _eval_c08_c09(b, i, d, p, False),
    "C10": _eval_c10,
    "C11": _eval_c11,
    "C12": lambda b, i, d, p: _eval_c12_c13(b, i, d, p, False),
    "C13": lambda b, i, d, p: _eval_c12_c13(b, i, d, p, True),
    "C14": _eval_c14,
}


def evaluate(strategy_id: str, data: dict[str, Any], params: dict[str, Any] | None = None, context: dict[str, Any] | None = None) -> dict[str, Any]:
    """Evaluate Category C technical indicator strategy (C01–C14)."""
    sid = strategy_id.strip().upper()
    if sid not in _HANDLERS:
        raise ValueError(f"Unknown Category C strategy ID: {strategy_id}")
    bars = parse_bars(data.get("bars"))
    p = params or {}
    ind = compute_indicators(bars, lookback=int(p.get("lookback", p.get("period", 14))))
    raw = _HANDLERS[sid](bars, len(bars) - 1, ind, p)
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
        known_limitations=["Causal indicator evaluation without future displacement leakage; out-of-sample profitability unvalidated."],
    )


def generate_signals(strategy_id: str, data: dict[str, Any], params: dict[str, Any] | None = None) -> list[int]:
    """Generate causal bar-by-bar signals (+1, -1, 0) for Category C."""
    sid = strategy_id.strip().upper()
    bars = parse_bars(data.get("bars"))
    p = params or {}
    ind = compute_indicators(bars, lookback=int(p.get("lookback", p.get("period", 14))))
    n = len(bars)
    signals = [0] * n
    fn = _HANDLERS[sid]
    warmup = min(max(16, int(p.get("warmup", 28))), max(2, n - 2))
    for idx in range(warmup, n):
        res = fn(bars, idx, ind, p)
        if res["state"] == "CONFIRMED":
            signals[idx] = 1 if res["dir"] == "long" else -1 if res["dir"] == "short" else 0
    return signals
