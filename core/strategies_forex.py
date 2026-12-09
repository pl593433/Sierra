"""Category E: Global Forex Strategies (E01–E19) with session, pip, swap, and spread logic."""

from __future__ import annotations

from datetime import datetime, timezone
import math
from typing import Any

import numpy as np

from core.financial_econometrics import cointegration
from core.quant_strategies_hft import momentum_carry_rank
from core.strategy_engine import (
    BarSeries,
    build_signal,
    compute_indicators,
    ctx_meta,
    data_required_signal,
    detect_breakout_retest,
    detect_liquidity_sweep,
    detect_market_regime,
    ema_series,
    hypothetical_risk,
    parse_bars,
    session_mask,
)


def pip_size(pair: str = "EURUSD") -> float:
    return 0.01 if "JPY" in pair.upper() else 0.0001


def fx_carry_swap_estimate(
    base_rate: float,
    quote_rate: float,
    notional_units: float = 100_000.0,
    days: float = 1.0,
    financing_spread: float = 0.0025,
) -> dict[str, float]:
    """Estimate daily FX carry / swap differential net of broker financing spread."""
    diff = float(base_rate) - float(quote_rate)
    net_long = diff - abs(float(financing_spread))
    net_short = -diff - abs(float(financing_spread))
    return {
        "rate_differential": diff,
        "long_annual_carry_rate": net_long,
        "short_annual_carry_rate": net_short,
        "long_period_carry_units": float(notional_units) * net_long * (float(days) / 365.0),
        "short_period_carry_units": float(notional_units) * net_short * (float(days) / 365.0),
    }


def _atr(ind: dict[str, np.ndarray], bars: BarSeries, idx: int) -> float:
    v = float(ind["atr_wilder"][idx]) if math.isfinite(ind["atr_wilder"][idx]) else float(np.mean(bars.highs[: idx + 1] - bars.lows[: idx + 1]))
    return max(v, 1e-9)


def _session_range_breakout(
    bars: BarSeries, idx: int, ind: dict[str, np.ndarray], params: dict[str, Any],
    range_session: str, trade_session: str, pair: str = "EURUSD",
) -> dict[str, Any]:
    r_mask, dates = session_mask(bars.stamps[: idx + 1], session_name=range_session)
    t_mask, _ = session_mask(bars.stamps[: idx + 1], session_name=trade_session)
    if not t_mask[idx]:
        return {"state": "NO_SETUP", "dir": "neutral", "observed": [f"Outside {trade_session} window"], "missing": [f"Active {trade_session} session"], "levels": {}, "invalidation": None, "support": [], "contra": []}
    today = dates[idx]
    r_idxs = [i for i in range(idx) if dates[i] == today and r_mask[i]]
    if not r_idxs:
        # fallback to trailing 6 bars before today's trade session
        r_idxs = list(range(max(0, idx - 6), idx))
    hi = float(np.max(bars.highs[r_idxs]))
    lo = float(np.min(bars.lows[r_idxs]))
    atr = _atr(ind, bars, idx)
    spread_pips = float(params.get("spread_pips", 1.0))
    max_spread = float(params.get("max_spread_pips", 3.0))
    if spread_pips > max_spread:
        return {"state": "INVALIDATED", "dir": "neutral", "observed": [f"Spread {spread_pips:.1f} pips exceeds max {max_spread:.1f}"], "missing": [], "levels": {"range_high": hi, "range_low": lo}, "invalidation": None, "support": [], "contra": ["Spread filter failed"]}
    res = detect_breakout_retest(bars, hi, lo, idx, breakout_lookback=3)
    c = float(bars.closes[idx])
    if res["event"] in ("breakout", "retest_confirmed"):
        d = res["direction"]
        inv = lo - 0.1 * atr if d == "long" else hi + 0.1 * atr
        return {"state": "CONFIRMED", "dir": d, "observed": [f"{trade_session} {res['event']} of {range_session} range [{lo:.5f}, {hi:.5f}]"], "missing": [], "levels": {"range_high": hi, "range_low": lo, "pip_size": pip_size(pair), "entry_ref": c}, "invalidation": inv, "support": [f"Spread={spread_pips:.1f} pips <= {max_spread:.1f}"], "contra": []}
    if res["event"] == "false_breakout":
        return {"state": "INVALIDATED", "dir": "neutral", "observed": [f"False breakout at {res['level']:.5f}"], "missing": [], "levels": {"range_high": hi, "range_low": lo}, "invalidation": res["level"], "support": [], "contra": ["Price re-entered pre-session range"]}
    return {"state": "DEVELOPING", "dir": "neutral", "observed": [f"Monitoring {range_session} range [{lo:.5f}, {hi:.5f}] in {trade_session}"], "missing": ["Close beyond session range"], "levels": {"range_high": hi, "range_low": lo}, "invalidation": None, "support": [], "contra": []}


def _eval_e03(bars: BarSeries, idx: int, ind: dict[str, np.ndarray], params: dict[str, Any]) -> dict[str, Any]:
    l_mask, dates = session_mask(bars.stamps[: idx + 1], session_name="london")
    ny_mask, _ = session_mask(bars.stamps[: idx + 1], session_name="new_york")
    if not ny_mask[idx]:
        return {"state": "NO_SETUP", "dir": "neutral", "observed": ["Outside New York session"], "missing": ["Active NY session bar"], "levels": {}, "invalidation": None, "support": [], "contra": []}
    today = dates[idx]
    lon_idxs = [i for i in range(idx) if dates[i] == today and l_mask[i]]
    if len(lon_idxs) < 2:
        return {"state": "NO_SETUP", "dir": "neutral", "observed": ["No prior London session bars"], "missing": ["Prior London directional move"], "levels": {}, "invalidation": None, "support": [], "contra": []}
    lon_move = float(bars.closes[lon_idxs[-1]] - bars.opens[lon_idxs[0]])
    c, o = float(bars.closes[idx]), float(bars.opens[idx])
    atr = _atr(ind, bars, idx)
    if lon_move > 0.5 * atr and c < o and c < float(bars.lows[idx - 1]):
        return {"state": "CONFIRMED", "dir": "short", "observed": ["NY bearish reversal against prior London rally"], "missing": [], "levels": {"london_high": float(np.max(bars.highs[lon_idxs])), "entry_ref": c}, "invalidation": float(np.max(bars.highs[lon_idxs])) + 0.2 * atr, "support": ["Structural break below prior bar low"], "contra": []}
    if lon_move < -0.5 * atr and c > o and c > float(bars.highs[idx - 1]):
        return {"state": "CONFIRMED", "dir": "long", "observed": ["NY bullish reversal against prior London selloff"], "missing": [], "levels": {"london_low": float(np.min(bars.lows[lon_idxs])), "entry_ref": c}, "invalidation": float(np.min(bars.lows[lon_idxs])) - 0.2 * atr, "support": ["Structural break above prior bar high"], "contra": []}
    return {"state": "DEVELOPING", "dir": "neutral", "observed": [f"London move={lon_move:.5f}"], "missing": ["NY counter-direction structural bar"], "levels": {}, "invalidation": None, "support": [], "contra": []}


def _eval_e04(bars: BarSeries, idx: int, ind: dict[str, np.ndarray], params: dict[str, Any]) -> dict[str, Any]:
    ov_mask, _ = session_mask(bars.stamps[: idx + 1], session_name="london_ny_overlap")
    if not ov_mask[idx]:
        return {"state": "NO_SETUP", "dir": "neutral", "observed": ["Outside London-NY overlap (12:00-16:00 UTC)"], "missing": ["Active overlap window"], "levels": {}, "invalidation": None, "support": [], "contra": []}
    atr = _atr(ind, bars, idx)
    ema = ind["ema"]
    c = float(bars.closes[idx])
    rng = float(bars.highs[idx] - bars.lows[idx])
    if rng >= 1.1 * atr and math.isfinite(ema[idx]):
        d = "long" if c > float(ema[idx]) and c > float(bars.opens[idx]) else "short" if c < float(ema[idx]) and c < float(bars.opens[idx]) else "neutral"
        if d != "neutral":
            inv = float(bars.lows[idx]) - 0.2 * atr if d == "long" else float(bars.highs[idx]) + 0.2 * atr
            return {"state": "CONFIRMED", "dir": d, "observed": [f"London-NY overlap expansion ({rng/atr:.2f} ATR) aligned with EMA"], "missing": [], "levels": {"ema": float(ema[idx]), "entry_ref": c}, "invalidation": inv, "support": ["Peak liquidity overlap window"], "contra": []}
    return {"state": "DEVELOPING", "dir": "neutral", "observed": ["Inside London-NY overlap window"], "missing": ["Volatility expansion >= 1.1 ATR aligned with trend"], "levels": {}, "invalidation": None, "support": [], "contra": []}


def _eval_e05(bars: BarSeries, idx: int, ind: dict[str, np.ndarray], params: dict[str, Any]) -> dict[str, Any]:
    sess = str(params.get("session", "asian"))
    s_mask, dates = session_mask(bars.stamps[: idx + 1], session_name=sess)
    today = dates[idx]
    s_idxs = [i for i in range(idx) if dates[i] == today and s_mask[i]]
    if not s_idxs:
        s_idxs = list(range(max(0, idx - 8), idx))
    levels = [float(np.max(bars.highs[s_idxs])), float(np.min(bars.lows[s_idxs]))]
    sweep = detect_liquidity_sweep(bars, levels, idx, min_wick_ratio=float(params.get("min_wick_ratio", 0.3)))
    atr = _atr(ind, bars, idx)
    c = float(bars.closes[idx])
    if sweep["detected"]:
        d = sweep["direction"]
        inv = sweep["sweep_extreme"] + 0.2 * atr if d == "short" else sweep["sweep_extreme"] - 0.2 * atr
        return {"state": "CONFIRMED", "dir": d, "observed": [f"Session sweep ({sess}) of {sweep['swept_level']:.5f}"], "missing": [], "levels": {"swept_level": sweep["swept_level"], "entry_ref": c}, "invalidation": inv, "support": ["Shared A11 liquidity sweep detector"], "contra": []}
    return {"state": "NO_SETUP", "dir": "neutral", "observed": [f"Monitoring {sess} extremes {levels[1]:.5f}–{levels[0]:.5f}"], "missing": ["Extreme violation and close rejection"], "levels": {"session_high": levels[0], "session_low": levels[1]}, "invalidation": None, "support": [], "contra": []}


def _eval_e14(bars: BarSeries, idx: int, ind: dict[str, np.ndarray], params: dict[str, Any]) -> dict[str, Any]:
    if idx < 1:
        return {"state": "INSUFFICIENT_DATA", "dir": "neutral", "observed": [], "missing": ["Prior bar"], "levels": {}, "invalidation": None, "support": [], "contra": []}
    dt_prev = datetime.fromtimestamp(int(bars.stamps[idx - 1]), tz=timezone.utc)
    dt_now = datetime.fromtimestamp(int(bars.stamps[idx]), tz=timezone.utc)
    gap_hours = (bars.stamps[idx] - bars.stamps[idx - 1]) / 3600.0
    is_weekend_gap = gap_hours >= 24.0 or (dt_prev.weekday() == 4 and dt_now.weekday() in (6, 0))
    atr = _atr(ind, bars, idx)
    gap = float(bars.opens[idx] - bars.closes[idx - 1])
    gap_atr = abs(gap) / atr
    min_gap = float(params.get("min_gap_atr", 0.4))
    c = float(bars.closes[idx])
    if is_weekend_gap and gap_atr >= min_gap:
        d = "short" if gap > 0 else "long"
        inv = float(bars.highs[idx]) + 0.3 * atr if d == "short" else float(bars.lows[idx]) - 0.3 * atr
        return {"state": "CONFIRMED", "dir": d, "observed": [f"Weekend FX gap of {gap_atr:.2f} ATR toward Friday close {bars.closes[idx-1]:.5f}"], "missing": [], "levels": {"friday_close": float(bars.closes[idx - 1]), "open": float(bars.opens[idx]), "entry_ref": c}, "invalidation": inv, "support": ["Weekend liquidity gap mean-reversion hypothesis"], "contra": ["Weekend spread widening & structural macro gap risk"]}
    return {"state": "NO_SETUP", "dir": "neutral", "observed": [f"gap_hours={gap_hours:.1f}, gap_atr={gap_atr:.2f}"], "missing": ["Weekend session break + gap >= min_gap_atr"], "levels": {}, "invalidation": None, "support": [], "contra": []}


def _eval_e15_e16(bars: BarSeries, idx: int, ind: dict[str, np.ndarray], params: dict[str, Any], trend_mode: bool) -> dict[str, Any]:
    c = float(bars.closes[idx])
    atr = _atr(ind, bars, idx)
    adx = float(ind["adx_wilder"][idx]) if math.isfinite(ind["adx_wilder"][idx]) else 20.0
    if not trend_mode:
        lb = min(int(params.get("lookback", 20)), idx + 1)
        win = bars.closes[idx - lb + 1 : idx + 1]
        sd = float(np.std(win, ddof=1)) if len(win) > 1 else 0.0
        z = (c - float(np.mean(win))) / sd if sd > 1e-12 else 0.0
        z_th = float(params.get("z_entry", 2.0))
        max_adx = float(params.get("max_adx", 25.0))
        if adx > max_adx:
            return {"state": "INVALIDATED", "dir": "neutral", "observed": [f"ADX={adx:.1f} > {max_adx:.1f}"], "missing": [], "levels": {"z_score": z}, "invalidation": None, "support": [], "contra": ["Trending market unsuitable for FX mean reversion"]}
        if z <= -z_th:
            return {"state": "CONFIRMED", "dir": "long", "observed": [f"FX Z-score={z:.2f} <= -{z_th} (ADX={adx:.1f})"], "missing": [], "levels": {"z_score": z, "mean": float(np.mean(win)), "entry_ref": c}, "invalidation": c - 1.5 * atr, "support": ["Low-ADX equilibrium reversion"], "contra": []}
        if z >= z_th:
            return {"state": "CONFIRMED", "dir": "short", "observed": [f"FX Z-score={z:.2f} >= +{z_th} (ADX={adx:.1f})"], "missing": [], "levels": {"z_score": z, "mean": float(np.mean(win)), "entry_ref": c}, "invalidation": c + 1.5 * atr, "support": ["Low-ADX equilibrium reversion"], "contra": []}
        return {"state": "NO_SETUP", "dir": "neutral", "observed": [f"FX Z-score={z:.2f}"], "missing": [f"|Z| >= {z_th}"], "levels": {"z_score": z}, "invalidation": None, "support": [], "contra": []}

    # E16 Trend Following
    fast_p, slow_p = int(params.get("fast_ema", 20)), int(params.get("slow_ema", 50))
    if idx < slow_p:
        return {"state": "INSUFFICIENT_DATA", "dir": "neutral", "observed": [], "missing": [f"{slow_p+1} bars"], "levels": {}, "invalidation": None, "support": [], "contra": []}
    ef = ema_series(bars.closes[: idx + 1], fast_p)
    es = ema_series(bars.closes[: idx + 1], slow_p)
    if ef[idx] > es[idx] and c > ef[idx] and adx >= 20.0:
        return {"state": "CONFIRMED", "dir": "long", "observed": [f"FX trend up: EMA({fast_p})>EMA({slow_p}), ADX={adx:.1f}"], "missing": [], "levels": {"fast_ema": float(ef[idx]), "slow_ema": float(es[idx]), "entry_ref": c}, "invalidation": float(es[idx]) - atr, "support": ["Multi-horizon FX trend alignment"], "contra": []}
    if ef[idx] < es[idx] and c < ef[idx] and adx >= 20.0:
        return {"state": "CONFIRMED", "dir": "short", "observed": [f"FX trend down: EMA({fast_p})<EMA({slow_p}), ADX={adx:.1f}"], "missing": [], "levels": {"fast_ema": float(ef[idx]), "slow_ema": float(es[idx]), "entry_ref": c}, "invalidation": float(es[idx]) + atr, "support": ["Multi-horizon FX trend alignment"], "contra": []}
    return {"state": "DEVELOPING", "dir": "neutral", "observed": [f"ADX={adx:.1f}"], "missing": ["EMA alignment + ADX >= 20"], "levels": {}, "invalidation": None, "support": [], "contra": []}


def evaluate(strategy_id: str, data: dict[str, Any], params: dict[str, Any] | None = None, context: dict[str, Any] | None = None) -> dict[str, Any]:
    """Evaluate Category E Global Forex strategy (E01–E19)."""
    sid = strategy_id.strip().upper()
    p = params or {}
    ctx = context or {}
    pair = str(ctx.get("instrument", p.get("pair", "EURUSD")))
    fx_limit = "Single-broker FX observations do not represent the complete global decentralized FX market."

    # Multi-pair / Macro / Specialized feeds
    if sid == "E06":
        pair_rets = data.get("pair_returns")
        if not isinstance(pair_rets, dict) or len(pair_rets) < 3:
            return data_required_signal(strategy_id="E06", missing_data=["pair_returns ({'EURUSD': [...], ...} >= 3 pairs)"], reason="Currency Strength requires multi-pair return series.", context=ctx)
        scores: dict[str, list[float]] = {}
        lb = int(p.get("lookback", 14))
        for sym, arr in pair_rets.items():
            if len(sym) >= 6 and len(arr) >= 2:
                r = float(np.sum(arr[-min(lb, len(arr)):]))
                base, quote = sym[:3].upper(), sym[3:6].upper()
                scores.setdefault(base, []).append(r)
                scores.setdefault(quote, []).append(-r)
        ranked = sorted(((ccy, float(np.mean(vals))) for ccy, vals in scores.items()), key=lambda x: -x[1])
        return build_signal(
            strategy_id="E06", **ctx_meta(ctx), setup_state="CONFIRMED",
            observed_conditions=[f"Strongest={ranked[0][0]} ({ranked[0][1]:+.3%}), Weakest={ranked[-1][0]} ({ranked[-1][1]:+.3%})"],
            confirmation_status="confirmed", missing_conditions=[], directional_hypothesis="long",
            relevant_price_levels={"currency_ranking": [{"currency": c, "strength": v} for c, v in ranked]},
            hypothetical_invalidation_level=None, hypothetical_risk_info={"currencies_scored": len(ranked)},
            market_regime="fx_cross_sectional", supporting_evidence=["Multi-pair return decomposition"], contradictory_evidence=[],
            known_limitations=[fx_limit],
        )

    if sid == "E07":
        mat = data.get("fx_returns_matrix")
        if isinstance(mat, list) and len(mat) >= 5:
            res = momentum_carry_rank(mat, lookback=min(int(p.get("lookback", 12)), len(mat)))
            return build_signal(
                strategy_id="E07", **ctx_meta(ctx), setup_state="CONFIRMED",
                observed_conditions=[f"Cross-sectional FX momentum ranks={res['ranks']}"],
                confirmation_status="confirmed", missing_conditions=[], directional_hypothesis="long",
                relevant_price_levels=res, hypothetical_invalidation_level=None, hypothetical_risk_info={"lookback": res["lookback"]},
                market_regime="fx_momentum", supporting_evidence=["Reuses momentum_carry_rank"], contradictory_evidence=[], known_limitations=[fx_limit],
            )
        if data.get("bars"):
            bars = parse_bars(data["bars"])
            c = bars.closes
            lb = min(int(p.get("lookback", 20)), len(c) - 1)
            ret = float(c[-1] / c[-1 - lb] - 1.0)
            d = "long" if ret > 0 else "short" if ret < 0 else "neutral"
            return build_signal(
                strategy_id="E07", **ctx_meta(ctx, bars), setup_state="CONFIRMED" if d != "neutral" else "NO_SETUP",
                observed_conditions=[f"Time-series FX {lb}-bar momentum={ret:+.3%}"], confirmation_status="confirmed", missing_conditions=[],
                directional_hypothesis=d, relevant_price_levels={"momentum_return": ret, "close": float(c[-1])},
                hypothetical_invalidation_level=None, hypothetical_risk_info={"horizon_bars": lb},
                market_regime=detect_market_regime(bars), supporting_evidence=["Time-series momentum"], contradictory_evidence=[], known_limitations=[fx_limit],
            )
        return data_required_signal(strategy_id="E07", missing_data=["bars or fx_returns_matrix"], reason="Currency Momentum requires FX bars or multi-pair matrix.", context=ctx)

    if sid == "E08":
        if "base_rate" not in data or "quote_rate" not in data:
            return data_required_signal(strategy_id="E08", missing_data=["base_rate", "quote_rate"], reason="Carry Trade requires base and quote interest rates.", context=ctx)
        swap = fx_carry_swap_estimate(float(data["base_rate"]), float(data["quote_rate"]), float(p.get("notional", 100_000.0)), float(p.get("days", 30.0)), float(p.get("financing_spread", 0.0025)))
        vol = float(data.get("annual_volatility", 0.08))
        cv_ratio = abs(swap["rate_differential"]) / max(vol, 1e-6)
        d = "long" if swap["long_annual_carry_rate"] > 0 else "short" if swap["short_annual_carry_rate"] > 0 else "neutral"
        return build_signal(
            strategy_id="E08", **ctx_meta(ctx), setup_state="CONFIRMED" if d != "neutral" and cv_ratio >= float(p.get("min_carry_vol_ratio", 0.2)) else "DEVELOPING",
            observed_conditions=[f"Rate diff={swap['rate_differential']:+.2%}, carry/vol={cv_ratio:.2f}"],
            confirmation_status="confirmed" if d != "neutral" else "low_carry", missing_conditions=[],
            directional_hypothesis=d, relevant_price_levels=swap, hypothetical_invalidation_level=None,
            hypothetical_risk_info={"carry_to_vol": cv_ratio, "unwind_warning": "Carry trades suffer sharp drawdowns during risk-off unwinds"},
            market_regime="fx_carry", supporting_evidence=["Net financing-adjusted differential"], contradictory_evidence=["Spot depreciation can erase months of carry"], known_limitations=[fx_limit],
        )

    if sid in ("E09", "E10"):
        r1, r2 = data.get("base_rate_series") or data.get("base_rate"), data.get("quote_rate_series") or data.get("quote_rate")
        if r1 is None or r2 is None:
            return data_required_signal(strategy_id=sid, missing_data=["base_rate(s)", "quote_rate(s)"], reason=f"{sid} requires policy/yield rate inputs for both currencies.", context=ctx)
        diff = (float(r1[-1]) - float(r2[-1])) if isinstance(r1, list) and isinstance(r2, list) else (float(r1) - float(r2))
        d = "long" if diff > 0 else "short" if diff < 0 else "neutral"
        return build_signal(
            strategy_id=sid, **ctx_meta(ctx), setup_state="CONFIRMED" if abs(diff) >= 0.0025 else "DEVELOPING",
            observed_conditions=[f"Policy/yield differential={diff:+.2%}"], confirmation_status="confirmed" if abs(diff) >= 0.0025 else "narrow_spread",
            missing_conditions=[], directional_hypothesis=d, relevant_price_levels={"rate_differential": diff},
            hypothetical_invalidation_level=None, hypothetical_risk_info={"differential_bps": diff * 10_000},
            market_regime="macro_rate_divergence", supporting_evidence=["Relative rate advantage"], contradictory_evidence=["Expectations may already be priced into spot"], known_limitations=[fx_limit],
        )

    if sid == "E11":
        actual, consensus, hist_std = data.get("actual"), data.get("consensus"), data.get("historical_surprise_std")
        if actual is None or consensus is None or not hist_std:
            return data_required_signal(strategy_id="E11", missing_data=["actual", "consensus", "historical_surprise_std"], reason="Economic Surprise requires release actual, consensus, and historical surprise std.", context=ctx)
        z = (float(actual) - float(consensus)) / max(float(hist_std), 1e-9)
        th = float(p.get("min_surprise_z", 1.0))
        d = "long" if z >= th else "short" if z <= -th else "neutral"
        return build_signal(
            strategy_id="E11", **ctx_meta(ctx), setup_state="CONFIRMED" if d != "neutral" else "NO_SETUP",
            observed_conditions=[f"Standardized economic surprise Z={z:+.2f}"], confirmation_status="confirmed" if d != "neutral" else "within_consensus",
            missing_conditions=[], directional_hypothesis=d, relevant_price_levels={"surprise_z": z, "actual": float(actual), "consensus": float(consensus)},
            hypothetical_invalidation_level=None, hypothetical_risk_info={"event_spread_warning": "Release windows experience spread widening & slippage"},
            market_regime="macro_event", supporting_evidence=["Standardized surprise deviation"], contradictory_evidence=[], known_limitations=[fx_limit],
        )

    if sid == "E12":
        net_nc = data.get("non_commercial_net")
        if not isinstance(net_nc, list) or len(net_nc) < 10:
            return data_required_signal(strategy_id="E12", missing_data=["non_commercial_net (dated CFTC COT series >= 10)"], reason="COT Positioning requires dated CFTC Commitment of Traders net positioning.", context=ctx)
        lag = max(1, int(p.get("reporting_lag_periods", 1)))
        usable = np.asarray(net_nc[:-lag], dtype=float)
        if len(usable) < 5:
            return data_required_signal(strategy_id="E12", missing_data=["non_commercial_net after reporting lag"], reason="Insufficient lagged COT records.", context=ctx)
        pct = float(np.mean(usable <= usable[-1]))
        ext = float(p.get("extreme_pct", 0.9))
        d = "short" if pct >= ext else "long" if pct <= (1.0 - ext) else "neutral"
        return build_signal(
            strategy_id="E12", **ctx_meta(ctx), setup_state="CONFIRMED" if d != "neutral" else "DEVELOPING",
            observed_conditions=[f"Lagged COT non-commercial percentile={pct:.1%}"], confirmation_status="confirmed" if d != "neutral" else "mid_range_positioning",
            missing_conditions=[], directional_hypothesis=d, relevant_price_levels={"cot_percentile": pct, "latest_lagged_net": float(usable[-1])},
            hypothetical_invalidation_level=None, hypothetical_risk_info={"reporting_lag_periods": lag},
            market_regime="positioning_extreme", supporting_evidence=["Respects weekly CFTC reporting delay"], contradictory_evidence=["Crowded positions can become more crowded"], known_limitations=[fx_limit],
        )

    if sid == "E13":
        if not data.get("bars") or not data.get("secondary_bars"):
            return data_required_signal(strategy_id="E13", missing_data=["bars", "secondary_bars"], reason="Cross-Currency Divergence requires synchronized bars for 2 FX pairs.", context=ctx)
        b1, b2 = parse_bars(data["bars"]), parse_bars(data["secondary_bars"])
        n = min(len(b1), len(b2), 200)
        y, x = b1.closes[-n:].tolist(), b2.closes[-n:].tolist()
        coint = cointegration(y, x)
        beta = float(coint["explanatory_coefficient"])
        spread = np.asarray(y) - (coint["intercept"] + beta * np.asarray(x))
        sd = float(np.std(spread, ddof=1)) if len(spread) > 1 else 1.0
        z = float((spread[-1] - np.mean(spread)) / max(sd, 1e-12))
        z_th = float(p.get("entry_z", 2.0))
        d = "short" if z >= z_th else "long" if z <= -z_th else "neutral"
        is_coint = bool(coint["reject_no_cointegration_5pct"])
        return build_signal(
            strategy_id="E13", **ctx_meta(ctx, b1), setup_state="CONFIRMED" if d != "neutral" and is_coint else "DEVELOPING",
            observed_conditions=[f"Spread Z={z:.2f}, EG stat={coint['statistic']:.2f}, cointegrated_5pct={is_coint}"],
            confirmation_status="confirmed" if d != "neutral" and is_coint else "pending",
            missing_conditions=[] if is_coint else ["Statistically stationary cointegrated spread"],
            directional_hypothesis=d, relevant_price_levels={"spread_z": z, "hedge_ratio": beta},
            hypothetical_invalidation_level=None, hypothetical_risk_info={"cointegration": coint},
            market_regime=detect_market_regime(b1), supporting_evidence=["Reuses financial_econometrics.cointegration"], contradictory_evidence=[], known_limitations=[fx_limit],
        )

    if sid == "E17":
        if not data.get("event_returns") or not data.get("spread_bps_post"):
            return data_required_signal(strategy_id="E17", missing_data=["event_returns", "spread_bps_post"], reason="News Event Research requires aligned pre/post-event returns and spread observations.", context=ctx)
        rets = np.asarray([float(x) for x in data["event_returns"]], dtype=float)
        spreads = np.asarray([float(x) for x in data["spread_bps_post"]], dtype=float)
        return build_signal(
            strategy_id="E17", **ctx_meta(ctx), setup_state="CONFIRMED",
            observed_conditions=[f"Event sample={len(rets)}: mean_ret={float(np.mean(rets)):+.4%}, mean_post_spread={float(np.mean(spreads)):.2f} bps"],
            confirmation_status="confirmed", missing_conditions=[], directional_hypothesis="long" if np.mean(rets) > 0 else "short" if np.mean(rets) < 0 else "neutral",
            relevant_price_levels={"mean_event_return": float(np.mean(rets)), "std_event_return": float(np.std(rets, ddof=1)) if len(rets) > 1 else 0.0, "max_spread_bps": float(np.max(spreads))},
            hypothetical_invalidation_level=None, hypothetical_risk_info={"slippage_warning": "News releases entail severe spread widening and gapping"},
            market_regime="news_event", supporting_evidence=["Conditional event distribution"], contradictory_evidence=[], known_limitations=[fx_limit],
        )

    if sid == "E18":
        q_ab, q_bc, q_ac = data.get("quote_ab"), data.get("quote_bc"), data.get("quote_ac")
        if not all(isinstance(q, dict) and "bid" in q and "ask" in q for q in (q_ab, q_bc, q_ac)):
            return data_required_signal(strategy_id="E18", missing_data=["quote_ab {bid,ask}", "quote_bc {bid,ask}", "quote_ac {bid,ask}"], reason="Triangular Arbitrage Research requires synchronized bid/ask quotes for all 3 legs.", context=ctx)
        fee = float(p.get("fee_bps", 0.2)) / 10_000.0
        # Path 1: buy A/B at ask, buy B/C at ask, sell A/C at bid => bid_ac / (ask_ab * ask_bc)
        p1 = (float(q_ac["bid"]) / (float(q_ab["ask"]) * float(q_bc["ask"]))) * ((1.0 - fee) ** 3) - 1.0
        # Path 2: sell A/B at bid, sell B/C at bid, buy A/C at ask => (bid_ab * bid_bc) / ask_ac
        p2 = ((float(q_ab["bid"]) * float(q_bc["bid"])) / float(q_ac["ask"])) * ((1.0 - fee) ** 3) - 1.0
        best = max(p1, p2)
        return build_signal(
            strategy_id="E18", **ctx_meta(ctx), setup_state="CONFIRMED" if best > 0 else "NO_SETUP",
            observed_conditions=[f"Triangular parity net edge: path1={p1*10000:+.2f} bps, path2={p2*10000:+.2f} bps"],
            confirmation_status="confirmed" if best > 0 else "no_arbitrage_after_spread_fees",
            missing_conditions=[] if best > 0 else ["Positive discrepancy exceeding bid-ask spreads and fees"],
            directional_hypothesis="neutral", relevant_price_levels={"path1_bps": p1 * 10_000, "path2_bps": p2 * 10_000},
            hypothetical_invalidation_level=None, hypothetical_risk_info={"latency_caveat": "Research/simulation only; non-synchronized quotes create phantom arbitrage"},
            market_regime="cross_rate_parity", supporting_evidence=["Bid-ask and fee-adjusted parity check"], contradictory_evidence=["Latency and quote fade make retail triangular arbitrage infeasible"], known_limitations=[fx_limit],
        )

    if sid == "E19":
        return data_required_signal(strategy_id="E19", missing_data=["multi_pair_fx_panel", "macro_rate_panel"], reason="Currency Relative Value requires synchronized multi-pair FX and macro/rate valuation inputs.", context=ctx) if not data.get("basket_scores") else build_signal(
            strategy_id="E19", **ctx_meta(ctx), setup_state="CONFIRMED",
            observed_conditions=[f"Currency RV basket scores evaluated for {len(data['basket_scores'])} pairs"],
            confirmation_status="confirmed", missing_conditions=[], directional_hypothesis="neutral",
            relevant_price_levels={"basket_scores": data["basket_scores"]}, hypothetical_invalidation_level=None,
            hypothetical_risk_info={"neutralization": "Basket exposure balanced"}, market_regime="fx_relative_value",
            supporting_evidence=["Multi-factor valuation residual"], contradictory_evidence=[], known_limitations=[fx_limit],
        )

    # OHLCV single-pair FX strategies: E01, E02, E03, E04, E05, E14, E15, E16
    bars = parse_bars(data.get("bars"))
    ind = compute_indicators(bars)
    idx = len(bars) - 1
    if sid == "E01":
        raw = _session_range_breakout(bars, idx, ind, p, str(p.get("pre_session", "pre_london")), str(p.get("trade_session", "london")), pair)
    elif sid == "E02":
        raw = _session_range_breakout(bars, idx, ind, p, str(p.get("range_session", "asian")), str(p.get("trade_session", "london")), pair)
    elif sid == "E03":
        raw = _eval_e03(bars, idx, ind, p)
    elif sid == "E04":
        raw = _eval_e04(bars, idx, ind, p)
    elif sid == "E05":
        raw = _eval_e05(bars, idx, ind, p)
    elif sid == "E14":
        raw = _eval_e14(bars, idx, ind, p)
    elif sid == "E15":
        raw = _eval_e15_e16(bars, idx, ind, p, False)
    elif sid == "E16":
        raw = _eval_e15_e16(bars, idx, ind, p, True)
    else:
        raise ValueError(f"Unknown Category E strategy ID: {strategy_id}")

    entry_ref = raw["levels"].get("entry_ref", float(bars.closes[idx]))
    risk = hypothetical_risk(entry_ref, raw["invalidation"], raw["dir"]) if raw["state"] == "CONFIRMED" else hypothetical_risk(None, None, "long")
    return build_signal(
        strategy_id=sid, **ctx_meta(ctx, bars), setup_state=raw["state"],
        observed_conditions=raw["observed"], confirmation_status="confirmed" if raw["state"] == "CONFIRMED" else raw["state"].lower(),
        missing_conditions=raw["missing"], directional_hypothesis=raw["dir"], relevant_price_levels=raw["levels"],
        hypothetical_invalidation_level=raw["invalidation"], hypothetical_risk_info=risk,
        market_regime=detect_market_regime(bars), supporting_evidence=raw["support"], contradictory_evidence=raw["contra"],
        validation_status="UNVALIDATED", known_limitations=[fx_limit],
    )


def generate_signals(strategy_id: str, data: dict[str, Any], params: dict[str, Any] | None = None) -> list[int]:
    """Generate causal bar-by-bar signals for OHLCV FX strategies (E01–E05, E14–E16)."""
    sid = strategy_id.strip().upper()
    if sid not in {"E01", "E02", "E03", "E04", "E05", "E14", "E15", "E16"}:
        raise ValueError(f"Strategy {sid} requires macro/multi-pair panel data; evaluate() supported.")
    bars = parse_bars(data.get("bars"))
    p = params or {}
    ind = compute_indicators(bars)
    n = len(bars)
    signals = [0] * n
    warmup = min(max(12, int(p.get("warmup", 20))), max(2, n - 2))
    for idx in range(warmup, n):
        if sid == "E01":
            res = _session_range_breakout(bars, idx, ind, p, "pre_london", "london")
        elif sid == "E02":
            res = _session_range_breakout(bars, idx, ind, p, "asian", "london")
        elif sid == "E03":
            res = _eval_e03(bars, idx, ind, p)
        elif sid == "E04":
            res = _eval_e04(bars, idx, ind, p)
        elif sid == "E05":
            res = _eval_e05(bars, idx, ind, p)
        elif sid == "E14":
            res = _eval_e14(bars, idx, ind, p)
        elif sid == "E15":
            res = _eval_e15_e16(bars, idx, ind, p, False)
        else:
            res = _eval_e15_e16(bars, idx, ind, p, True)
        if res["state"] == "CONFIRMED":
            signals[idx] = 1 if res["dir"] == "long" else -1 if res["dir"] == "short" else 0
    return signals
