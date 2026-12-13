"""Shared deterministic strategy primitives, causal signal schema, and indicator reuse."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timezone
import math
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np

from core.financial_analysis import number
from core.financial_strategy import _bars, technical_profile
from core.financial_timeseries import descriptive_regime

SETUP_STATES = frozenset({
    "NO_SETUP",
    "DEVELOPING",
    "CONFIRMED",
    "INVALIDATED",
    "EXPIRED",
    "INSUFFICIENT_DATA",
})

_SESSION_PRESETS: dict[str, tuple[str, str, str]] = {
    "asian": ("UTC", "00:00", "08:00"),
    "pre_london": ("UTC", "04:00", "07:00"),
    "london": ("UTC", "07:00", "16:00"),
    "new_york": ("UTC", "12:00", "21:00"),
    "london_ny_overlap": ("UTC", "12:00", "16:00"),
    "nse_ist": ("Asia/Kolkata", "09:15", "15:30"),
    "mcx_ist": ("Asia/Kolkata", "09:00", "23:30"),
    "comex_ny": ("America/New_York", "08:20", "13:30"),
    "killzone_asia": ("America/New_York", "20:00", "00:00"),
    "killzone_london": ("America/New_York", "02:00", "05:00"),
    "killzone_ny_am": ("America/New_York", "08:30", "11:00"),
    "killzone_ny_pm": ("America/New_York", "13:30", "16:00"),
    "silver_bullet_london": ("America/New_York", "03:00", "04:00"),
    "silver_bullet_ny_am": ("America/New_York", "10:00", "11:00"),
    "silver_bullet_ny_pm": ("America/New_York", "14:00", "15:00"),
}


@dataclass(frozen=True)
class BarSeries:
    """Validated chronological OHLCV arrays (completed bars only unless noted)."""

    stamps: np.ndarray
    opens: np.ndarray
    highs: np.ndarray
    lows: np.ndarray
    closes: np.ndarray
    volumes: np.ndarray
    raw_rows: list[list[float]]
    forming_excluded: bool = False

    def __len__(self) -> int:
        return int(len(self.closes))


def parse_bars(bars: Any, *, exclude_forming: bool = True, allow_forming_flag: bool = False) -> BarSeries:
    """Validate OHLCV bars from [epoch, o, h, l, c, v] lists or dicts; prevent forming-bar repainting."""
    if not isinstance(bars, list) or len(bars) < 2:
        raise ValueError("Supply at least 2 chronological OHLCV bars.")

    normalized: list[list[float]] = []
    forming_excluded = False
    last_idx = len(bars) - 1
    for idx, row in enumerate(bars):
        if isinstance(row, dict):
            is_forming = bool(row.get("forming", False))
            if is_forming and idx == last_idx and exclude_forming and not allow_forming_flag:
                forming_excluded = True
                continue
            ts = row.get("timestamp", row.get("ts", row.get("epoch")))
            o, h, l, c = row.get("open"), row.get("high"), row.get("low"), row.get("close")
            v = row.get("volume", 0.0)
            normalized.append([ts, o, h, l, c, v])
        elif isinstance(row, (list, tuple)) and len(row) in (6, 7):
            is_forming = bool(row[6]) if len(row) == 7 else False
            if is_forming and idx == last_idx and exclude_forming and not allow_forming_flag:
                forming_excluded = True
                continue
            normalized.append(list(row[:6]))
        else:
            raise ValueError("Each bar must be [UTC epoch, open, high, low, close, volume] or an OHLCV dict.")

    if len(normalized) < 2:
        raise ValueError("At least 2 completed OHLCV bars are required after excluding forming bars.")
    stamps, opens, highs, lows, closes, volumes = _bars(normalized)
    return BarSeries(
        stamps=np.asarray(stamps, dtype=np.int64),
        opens=np.asarray(opens, dtype=float),
        highs=np.asarray(highs, dtype=float),
        lows=np.asarray(lows, dtype=float),
        closes=np.asarray(closes, dtype=float),
        volumes=np.asarray(volumes, dtype=float),
        raw_rows=normalized,
        forming_excluded=forming_excluded,
    )


def compute_indicators(bars: BarSeries, lookback: int = 14) -> dict[str, np.ndarray]:
    """Reuse core.financial_strategy.technical_profile to compute full causal indicator arrays."""
    n = len(bars)
    lb = max(2, min(int(lookback), max(2, n - 1)))
    profile = technical_profile(bars.raw_rows, lookback=lb, recent=min(n, 100))
    # technical_profile caps 'recent' at 100; when bars > 100 we compute full aligned arrays
    # directly via sliding chunks or re-use the exact technical_profile helper for <=100, and
    # for >100 compute matching causal arrays cleanly using the exact same formulas.
    if n <= 100:
        obs = profile["observations"]
        keys = [k for k in obs[0] if k != "timestamp_utc_epoch"]
        out: dict[str, np.ndarray] = {}
        for k in keys:
            arr = np.array([np.nan if row[k] is None else (1.0 if row[k] == "inside_bar" else -1.0 if row[k] == "outside_bar" else float(row[k])) for row in obs], dtype=float)
            out[k] = arr
        out["price_pattern_raw"] = np.array([row["price_pattern"] for row in obs], dtype=object)
        return out

    # For >100 bars, compute matching causal indicators using exact technical_profile definitions
    from statistics import fmean, pstdev
    from math import fsum
    from core.financial_strategy import _rolling, _smooth, _divide

    closes = bars.closes.tolist()
    highs = bars.highs.tolist()
    lows = bars.lows.tolist()
    opens = bars.opens.tolist()
    volumes = bars.volumes.tolist()

    typical = [(h + l + c) / 3.0 for h, l, c in zip(highs, lows, closes)]
    prior = [None, *closes[:-1]]
    delta = [None, *(b - a for a, b in zip(closes, closes[1:]))]
    tr = [h - l if old is None else max(h - l, abs(h - old), abs(l - old)) for h, l, old in zip(highs, lows, prior)]
    up = [None, *(b - a for a, b in zip(highs, highs[1:]))]
    down = [None, *(a - b for a, b in zip(lows, lows[1:]))]
    plus_dm = [None if a is None else a if a > max(b, 0.0) else 0.0 for a, b in zip(up, down)]
    minus_dm = [None if b is None else b if b > max(a, 0.0) else 0.0 for a, b in zip(up, down)]
    gains = [None if c is None else max(c, 0.0) for c in delta]
    losses = [None if c is None else max(-c, 0.0) for c in delta]

    sma = _rolling(closes, lb, fmean)
    ema = _smooth(closes, lb, 2.0 / (lb + 1.0))
    dev = _rolling(closes, lb, pstdev)
    atr = _smooth(tr, lb, 1.0 / lb)
    pos = _smooth(gains, lb, 1.0 / lb)
    neg = _smooth(losses, lb, 1.0 / lb)
    rsi = [None if a is None else 50.0 if a + b == 0 else 100.0 * a / (a + b) for a, b in zip(pos, neg)]
    dm_p = _smooth(plus_dm, lb, 1.0 / lb)
    dm_m = _smooth(minus_dm, lb, 1.0 / lb)
    dx = [None if a is None else 0.0 if a + b == 0 else 100.0 * abs(a - b) / (a + b) for a, b in zip(dm_p, dm_m)]
    adx = _smooth(dx, lb, 1.0 / lb)
    upper = _rolling(highs, lb, max)
    lower = _rolling(lows, lb, min)
    macd = [None if s is None else f - s for f, s in zip(_smooth(closes, 12, 2.0 / 13.0), _smooth(closes, 26, 2.0 / 27.0))]
    macd_sig = _smooth(macd, 9, 2.0 / 10.0)
    weighted = [p * v for p, v in zip(typical, volumes)]
    pw = pv = 0.0
    anchored = []
    for m, v in zip(weighted, volumes):
        pw += m
        pv += v
        anchored.append(_divide(pw, pv))
    mean_vol = _rolling(volumes, lb, fmean)
    patterns = [None]
    for i in range(1, n):
        if highs[i] < highs[i - 1] and lows[i] > lows[i - 1]:
            patterns.append("inside_bar")
        elif highs[i] > highs[i - 1] and lows[i] < lows[i - 1]:
            patterns.append("outside_bar")
        else:
            patterns.append(None)

    def _to_arr(seq):
        return np.array([np.nan if v is None else float(v) for v in seq], dtype=float)

    return {
        "sma": _to_arr(sma),
        "ema": _to_arr(ema),
        "rsi_wilder": _to_arr(rsi),
        "atr_wilder": _to_arr(atr),
        "adx_wilder": _to_arr(adx),
        "macd_12_26": _to_arr(macd),
        "macd_signal_9": _to_arr(macd_sig),
        "macd_histogram": _to_arr([None if b is None else a - b for a, b in zip(macd, macd_sig)]),
        "bollinger_upper": _to_arr([None if m is None else m + 2 * s for m, s in zip(sma, dev)]),
        "bollinger_lower": _to_arr([None if m is None else m - 2 * s for m, s in zip(sma, dev)]),
        "keltner_upper": _to_arr([None if m is None else m + 2 * a for m, a in zip(ema, atr)]),
        "keltner_lower": _to_arr([None if m is None else m - 2 * a for m, a in zip(ema, atr)]),
        "donchian_high": _to_arr(upper),
        "donchian_low": _to_arr(lower),
        "rolling_vwap_proxy": _to_arr([_divide(m, v) for m, v in zip(_rolling(weighted, lb, fsum), _rolling(volumes, lb, fsum))]),
        "anchored_vwap_proxy": _to_arr(anchored),
        "relative_volume": _to_arr([None, *(_divide(v, base) for v, base in zip(volumes[1:], mean_vol))]),
        "opening_gap_return": _to_arr([None if p is None else o / p - 1.0 for o, p in zip(opens, prior)]),
        "body": bars.closes - bars.opens,
        "upper_wick": bars.highs - np.maximum(bars.opens, bars.closes),
        "lower_wick": np.minimum(bars.opens, bars.closes) - bars.lows,
        "price_pattern_raw": np.array(patterns, dtype=object),
    }


def ema_series(values: np.ndarray, period: int) -> np.ndarray:
    """Causal EMA seeded by arithmetic mean of first `period` finite elements."""
    from core.financial_strategy import _smooth
    vals = [None if not math.isfinite(float(x)) else float(x) for x in values]
    out = _smooth(vals, int(period), 2.0 / (int(period) + 1.0))
    return np.array([np.nan if v is None else float(v) for v in out], dtype=float)


def sma_series(values: np.ndarray, period: int) -> np.ndarray:
    """Causal rolling SMA."""
    n = len(values)
    p = int(period)
    out = np.full(n, np.nan, dtype=float)
    if p < 1 or n < p:
        return out
    cs = np.cumsum(np.insert(values, 0, 0.0))
    out[p - 1:] = (cs[p:] - cs[:-p]) / p
    return out


def causal_swings(highs: np.ndarray, lows: np.ndarray, left: int = 2, right: int = 2) -> dict[str, list[dict]]:
    """Detect swing highs/lows strictly causally: a pivot at index i is only confirmed at bar i + right."""
    n = len(highs)
    swing_highs: list[dict] = []
    swing_lows: list[dict] = []
    for i in range(left, n - right):
        win_h = highs[i - left : i + right + 1]
        win_l = lows[i - left : i + right + 1]
        if highs[i] == np.max(win_h) and np.sum(win_h == highs[i]) == 1:
            swing_highs.append({"index": i, "confirmed_at": i + right, "price": float(highs[i])})
        elif highs[i] >= np.max(win_h):
            # Tie break: earliest peak in flat top only on left side strictly below
            if np.all(highs[i - left : i] < highs[i]):
                swing_highs.append({"index": i, "confirmed_at": i + right, "price": float(highs[i])})
        if lows[i] == np.min(win_l) and np.sum(win_l == lows[i]) == 1:
            swing_lows.append({"index": i, "confirmed_at": i + right, "price": float(lows[i])})
        elif lows[i] <= np.min(win_l):
            if np.all(lows[i - left : i] > lows[i]):
                swing_lows.append({"index": i, "confirmed_at": i + right, "price": float(lows[i])})
    return {"highs": swing_highs, "lows": swing_lows}


def cluster_sr_levels(
    bars: BarSeries,
    as_of_idx: int,
    left: int = 2,
    right: int = 2,
    tolerance_pct: float = 0.004,
    min_touches: int = 2,
) -> list[dict]:
    """Cluster causal swing points up to as_of_idx into horizontal S/R levels with role-reversal tracking."""
    swings = causal_swings(bars.highs[: as_of_idx + 1], bars.lows[: as_of_idx + 1], left=left, right=right)
    points: list[tuple[int, float, str]] = []
    for s in swings["highs"]:
        if s["confirmed_at"] <= as_of_idx:
            points.append((s["index"], s["price"], "resistance"))
    for s in swings["lows"]:
        if s["confirmed_at"] <= as_of_idx:
            points.append((s["index"], s["price"], "support"))
    points.sort(key=lambda item: item[1])

    clusters: list[dict] = []
    for idx, price, kind in points:
        matched = None
        for cl in clusters:
            if abs(price - cl["level"]) <= cl["level"] * tolerance_pct:
                matched = cl
                break
        if matched is None:
            clusters.append({
                "level": price,
                "prices": [price],
                "indices": [idx],
                "kinds": [kind],
            })
        else:
            matched["prices"].append(price)
            matched["indices"].append(idx)
            matched["kinds"].append(kind)
            matched["level"] = float(np.mean(matched["prices"]))

    last_close = float(bars.closes[as_of_idx])
    out: list[dict] = []
    for cl in clusters:
        touches = len(cl["prices"])
        if touches < min_touches:
            continue
        lvl = cl["level"]
        has_sup = "support" in cl["kinds"]
        has_res = "resistance" in cl["kinds"]
        role = "support" if last_close >= lvl else "resistance"
        if has_sup and has_res:
            role_flip = "support_to_resistance" if last_close < lvl else "resistance_to_support"
        else:
            role_flip = None
        out.append({
            "level": lvl,
            "touches": touches,
            "role": role,
            "role_flip": role_flip,
            "last_touch_index": max(cl["indices"]),
            "strength_score": touches + (1 if role_flip else 0),
        })
    out.sort(key=lambda item: (-item["strength_score"], abs(item["level"] - last_close)))
    return out


def detect_market_regime(bars: BarSeries, lookback: int = 14, *, indicators=None) -> dict[str, Any]:
    """Classify current market regime causally using descriptive_regime + ADX/squeeze."""
    n = len(bars)
    ind = compute_indicators(bars, lookback=lookback) if indicators is None else indicators
    atr = float(ind["atr_wilder"][-1]) if math.isfinite(ind["atr_wilder"][-1]) else float(np.mean(bars.highs - bars.lows))
    adx = float(ind["adx_wilder"][-1]) if math.isfinite(ind["adx_wilder"][-1]) else None
    bb_u, bb_l = ind["bollinger_upper"][-1], ind["bollinger_lower"][-1]
    kc_u, kc_l = ind["keltner_upper"][-1], ind["keltner_lower"][-1]
    squeeze = bool(
        math.isfinite(bb_u) and math.isfinite(bb_l) and math.isfinite(kc_u) and math.isfinite(kc_l)
        and bb_u < kc_u and bb_l > kc_l
    )
    atr_pct = atr / float(bars.closes[-1]) if bars.closes[-1] > 0 else 0.0

    rets = np.diff(bars.closes) / bars.closes[:-1]
    trend = "sideways"
    vol = "middle"
    if len(rets) >= 12:
        w = min(20, max(3, len(rets) // 3))
        cal = min(60, max(3, len(rets) - w))
        try:
            reg = descriptive_regime(rets.tolist(), window=w, calibration=cal, trend_threshold=1.2)
            trend = reg["latest_trend"]
            vol = reg["latest_volatility"]
        except ValueError:
            pass
    if adx is not None and adx < 18.0 and trend != "sideways":
        trend = "sideways"
    return {
        "trend": trend,
        "volatility": vol,
        "adx": adx,
        "atr": atr,
        "atr_pct": atr_pct,
        "squeeze": squeeze,
        "label": f"{trend}_{vol}_vol" + ("_squeeze" if squeeze else ""),
    }


def detect_liquidity_sweep(
    bars: BarSeries,
    levels: list[float],
    as_of_idx: int,
    *,
    min_wick_ratio: float = 0.35,
    confirm_bars: int = 2,
) -> dict[str, Any]:
    """Shared liquidity sweep detector used by A11, B06, B07, B18, E05."""
    if as_of_idx < 2 or not levels:
        return {"detected": False, "direction": None, "swept_level": None}

    start = max(1, as_of_idx - confirm_bars + 1)
    close_now = float(bars.closes[as_of_idx])
    for lvl in levels:
        # Check bearish sweep above resistance/BSL (high > lvl, close back below lvl)
        for j in range(start, as_of_idx + 1):
            h, l, o, c = float(bars.highs[j]), float(bars.lows[j]), float(bars.opens[j]), float(bars.closes[j])
            rng = max(h - l, 1e-12)
            upper_wick = h - max(o, c)
            if h > lvl and close_now < lvl and (upper_wick / rng >= min_wick_ratio or c < lvl):
                return {
                    "detected": True,
                    "direction": "short",
                    "sweep_type": "buy_side_sweep",
                    "swept_level": float(lvl),
                    "sweep_bar_index": j,
                    "sweep_extreme": h,
                    "wick_ratio": upper_wick / rng,
                }
        # Check bullish sweep below support/SSL (low < lvl, close back above lvl)
        for j in range(start, as_of_idx + 1):
            h, l, o, c = float(bars.highs[j]), float(bars.lows[j]), float(bars.opens[j]), float(bars.closes[j])
            rng = max(h - l, 1e-12)
            lower_wick = min(o, c) - l
            if l < lvl and close_now > lvl and (lower_wick / rng >= min_wick_ratio or c > lvl):
                return {
                    "detected": True,
                    "direction": "long",
                    "sweep_type": "sell_side_sweep",
                    "swept_level": float(lvl),
                    "sweep_bar_index": j,
                    "sweep_extreme": l,
                    "wick_ratio": lower_wick / rng,
                }
    return {"detected": False, "direction": None, "swept_level": None}


def detect_breakout_retest(
    bars: BarSeries,
    upper_level: float,
    lower_level: float,
    as_of_idx: int,
    *,
    breakout_lookback: int = 8,
    retest_tol: float = 0.002,
) -> dict[str, Any]:
    """Shared breakout, retest, rejection, and false-breakout detector (A02, A03, A12, A15, E01, E02, F04)."""
    if as_of_idx < 2:
        return {"event": "none"}
    start = max(1, as_of_idx - breakout_lookback)
    c_now = float(bars.closes[as_of_idx])
    h_now = float(bars.highs[as_of_idx])
    l_now = float(bars.lows[as_of_idx])
    o_now = float(bars.opens[as_of_idx])

    # Search most recent breakout bar before as_of_idx
    bull_break_idx = None
    bear_break_idx = None
    for j in range(as_of_idx, start - 1, -1):
        if bull_break_idx is None and bars.closes[j] > upper_level and bars.closes[j - 1] <= upper_level:
            bull_break_idx = j
        if bear_break_idx is None and bars.closes[j] < lower_level and bars.closes[j - 1] >= lower_level:
            bear_break_idx = j

    if bull_break_idx is not None:
        if bull_break_idx == as_of_idx:
            return {"event": "breakout", "direction": "long", "level": float(upper_level), "break_idx": bull_break_idx}
        if c_now < upper_level:
            return {"event": "false_breakout", "direction": "short", "level": float(upper_level), "break_idx": bull_break_idx}
        touched = any(bars.lows[k] <= upper_level * (1.0 + retest_tol) for k in range(bull_break_idx + 1, as_of_idx + 1))
        if touched and c_now > upper_level and c_now > o_now:
            return {"event": "retest_confirmed", "direction": "long", "level": float(upper_level), "break_idx": bull_break_idx}
        return {"event": "post_breakout_hold", "direction": "long", "level": float(upper_level), "break_idx": bull_break_idx}

    if bear_break_idx is not None:
        if bear_break_idx == as_of_idx:
            return {"event": "breakout", "direction": "short", "level": float(lower_level), "break_idx": bear_break_idx}
        if c_now > lower_level:
            return {"event": "false_breakout", "direction": "long", "level": float(lower_level), "break_idx": bear_break_idx}
        touched = any(bars.highs[k] >= lower_level * (1.0 - retest_tol) for k in range(bear_break_idx + 1, as_of_idx + 1))
        if touched and c_now < lower_level and c_now < o_now:
            return {"event": "retest_confirmed", "direction": "short", "level": float(lower_level), "break_idx": bear_break_idx}
        return {"event": "post_breakout_hold", "direction": "short", "level": float(lower_level), "break_idx": bear_break_idx}

    # Immediate wick violation and close back inside (single-bar fakeout)
    if h_now > upper_level and c_now < upper_level:
        return {"event": "false_breakout", "direction": "short", "level": float(upper_level), "break_idx": as_of_idx}
    if l_now < lower_level and c_now > lower_level:
        return {"event": "false_breakout", "direction": "long", "level": float(lower_level), "break_idx": as_of_idx}
    return {"event": "none"}


def session_mask(
    stamps: np.ndarray,
    session_name: str = "london",
    *,
    tz_name: str | None = None,
    start_hhmm: str | None = None,
    end_hhmm: str | None = None,
) -> tuple[np.ndarray, list[str]]:
    """Compute boolean mask of bars inside a DST-aware trading session and local date keys."""
    if start_hhmm and end_hhmm:
        tz = ZoneInfo(tz_name or "UTC")
        s_t = time.fromisoformat(start_hhmm)
        e_t = time.fromisoformat(end_hhmm)
    elif session_name in _SESSION_PRESETS:
        preset_tz, s_str, e_str = _SESSION_PRESETS[session_name]
        tz = ZoneInfo(tz_name or preset_tz)
        s_t = time.fromisoformat(s_str)
        e_t = time.fromisoformat(e_str)
    else:
        raise ValueError(f"Unknown session '{session_name}'.")

    mask = np.zeros(len(stamps), dtype=bool)
    dates: list[str] = []
    overnight = s_t > e_t
    for i, ts in enumerate(stamps):
        dt = datetime.fromtimestamp(int(ts), tz=timezone.utc).astimezone(tz)
        t_val = dt.time()
        dates.append(dt.date().isoformat())
        if not overnight:
            mask[i] = s_t <= t_val < e_t
        else:
            mask[i] = t_val >= s_t or t_val < e_t
    return mask, dates


def hypothetical_risk(entry: float | None, invalidation: float | None, direction: str) -> dict[str, Any]:
    """Compute deterministic stop distance and hypothetical R-multiple levels."""
    if entry is None or invalidation is None or direction not in ("long", "short"):
        return {"entry_reference": entry, "stop_distance": None, "stop_pct": None, "targets_r": {}}
    dist = (entry - invalidation) if direction == "long" else (invalidation - entry)
    if dist <= 0:
        return {"entry_reference": entry, "stop_distance": None, "stop_pct": None, "targets_r": {}, "note": "Invalidation is not protective of entry."}
    sign = 1.0 if direction == "long" else -1.0
    return {
        "entry_reference": float(entry),
        "stop_distance": float(dist),
        "stop_pct": float(dist / entry) if entry > 0 else None,
        "targets_r": {
            "1R": float(entry + sign * dist),
            "2R": float(entry + sign * 2.0 * dist),
            "3R": float(entry + sign * 3.0 * dist),
        },
    }


def build_signal(
    *,
    strategy_id: str,
    strategy_version: str = "1.0.0",
    instrument: str = "UNSPECIFIED",
    market: str = "UNSPECIFIED",
    timeframe: str = "UNSPECIFIED",
    timestamp: int | str | None = None,
    data_source: str = "caller-supplied; verify provenance",
    data_freshness: str = "historical_or_caller_supplied",
    setup_state: str,
    observed_conditions: list[str],
    confirmation_status: str,
    missing_conditions: list[str],
    directional_hypothesis: str,
    relevant_price_levels: dict[str, Any],
    hypothetical_invalidation_level: float | None,
    hypothetical_risk_info: dict[str, Any],
    market_regime: dict[str, Any] | str,
    supporting_evidence: list[str],
    contradictory_evidence: list[str],
    validation_status: str = "UNVALIDATED",
    known_limitations: list[str] | str,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build the standardized Section 13 research signal payload."""
    if setup_state not in SETUP_STATES:
        raise ValueError(f"Invalid setup_state '{setup_state}'.")
    limits = [known_limitations] if isinstance(known_limitations, str) else list(known_limitations)
    payload: dict[str, Any] = {
        "strategy_id": strategy_id,
        "strategy_version": strategy_version,
        "instrument": instrument,
        "market": market,
        "timeframe": timeframe,
        "timestamp": timestamp,
        "data_source": data_source,
        "data_freshness": data_freshness,
        "setup_state": setup_state,
        "observed_conditions": list(observed_conditions),
        "confirmation_status": confirmation_status,
        "missing_conditions": list(missing_conditions),
        "directional_hypothesis": directional_hypothesis,
        "relevant_price_levels": relevant_price_levels,
        "hypothetical_invalidation_level": hypothetical_invalidation_level,
        "hypothetical_risk": hypothetical_risk_info,
        "market_regime": market_regime,
        "supporting_evidence": list(supporting_evidence),
        "contradictory_evidence": list(contradictory_evidence),
        "validation_status": validation_status,
        "known_limitations": limits,
        "research_disclaimer": "Research signal only. Confirmed rules do not guarantee profitability and never authorize live execution.",
    }
    if extra:
        payload["details"] = extra
    return payload


def data_required_signal(
    *,
    strategy_id: str,
    missing_data: list[str],
    reason: str,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Fail-closed signal when required data feeds (tick, L2, OI, macro, COT, etc.) are unavailable."""
    ctx = context or {}
    return {
        "status": "DATA_REQUIRED",
        "reason": reason,
        **build_signal(
            strategy_id=strategy_id,
            instrument=str(ctx.get("instrument", "UNSPECIFIED")),
            market=str(ctx.get("market", "UNSPECIFIED")),
            timeframe=str(ctx.get("timeframe", "UNSPECIFIED")),
            timestamp=ctx.get("timestamp"),
            data_source=str(ctx.get("data_source", "unavailable")),
            data_freshness="unavailable",
            setup_state="INSUFFICIENT_DATA",
            observed_conditions=[],
            confirmation_status="blocked_missing_data",
            missing_conditions=missing_data,
            directional_hypothesis="neutral",
            relevant_price_levels={},
            hypothetical_invalidation_level=None,
            hypothetical_risk_info=hypothetical_risk(None, None, "long"),
            market_regime=ctx.get("market_regime", "unknown"),
            supporting_evidence=[],
            contradictory_evidence=[reason],
            validation_status="UNVALIDATED",
            known_limitations=[reason, "Required external/specialized market feed is not supplied."],
        ),
    }


def ctx_meta(context: dict[str, Any] | None, bars: BarSeries | None = None) -> dict[str, Any]:
    """Extract normalized metadata fields from optional caller context."""
    c = context or {}
    ts = int(bars.stamps[-1]) if bars is not None else c.get("timestamp")
    return {
        "instrument": str(c.get("instrument", "UNSPECIFIED")),
        "market": str(c.get("market", "UNSPECIFIED")),
        "timeframe": str(c.get("timeframe", "UNSPECIFIED")),
        "timestamp": ts,
        "data_source": str(c.get("data_source", "caller-supplied; verify provenance")),
        "data_freshness": str(c.get("data_freshness", "completed_bars_only" if bars is not None else "caller-supplied")),
    }
