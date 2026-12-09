"""Category F: Gold and Commodity Strategies (F01–F12)."""

from __future__ import annotations

from datetime import datetime, timezone
import math
from typing import Any

import numpy as np

from core import strategies_forex as cat_e
from core.financial_derivatives import futures_basis
from core.financial_econometrics import cointegration
from core.financial_timeseries import range_volatility
from core.strategy_engine import (
    BarSeries,
    build_signal,
    compute_indicators,
    ctx_meta,
    data_required_signal,
    detect_market_regime,
    hypothetical_risk,
    parse_bars,
    session_mask,
)


def _eval_pair_divergence(
    sid: str, b1: BarSeries, b2: BarSeries, params: dict[str, Any], ctx: dict[str, Any] | None,
    *, expected_sign: int, label: str,
) -> dict[str, Any]:
    n = min(len(b1), len(b2))
    if n < 15:
        return data_required_signal(strategy_id=sid, missing_data=["At least 15 aligned bars"], reason=f"{label} requires >= 15 bars.", context=ctx)
    w = min(int(params.get("window", 20)), n - 1)
    r1 = np.diff(b1.closes[-w - 1 :]) / b1.closes[-w - 1 : -1]
    r2 = np.diff(b2.closes[-w - 1 :]) / b2.closes[-w - 1 : -1]
    sd1, sd2 = float(np.std(r1, ddof=1)), float(np.std(r2, ddof=1))
    corr = float(np.corrcoef(r1, r2)[0, 1]) if sd1 > 1e-12 and sd2 > 1e-12 else 0.0
    # Residual divergence using rolling regression
    x = np.column_stack((np.ones(len(r2)), r2))
    coef, _, _, _ = np.linalg.lstsq(x, r1, rcond=None)
    resid = r1 - x @ coef
    rsd = float(np.std(resid, ddof=1)) if len(resid) > 1 else 1.0
    z = float((resid[-1] - np.mean(resid)) / max(rsd, 1e-12))
    th = float(params.get("z_entry", 1.8))
    d = "short" if z >= th else "long" if z <= -th else "neutral"
    regime_ok = (corr < 0) if expected_sign < 0 else (corr > 0)
    state = "CONFIRMED" if d != "neutral" and regime_ok else "DEVELOPING"
    return build_signal(
        strategy_id=sid, **ctx_meta(ctx, b1), setup_state=state,
        observed_conditions=[f"{label}: rolling_corr={corr:+.2f}, residual_z={z:+.2f}"],
        confirmation_status="confirmed" if state == "CONFIRMED" else "developing",
        missing_conditions=[] if state == "CONFIRMED" else ["Residual |z| >= threshold in expected correlation regime"],
        directional_hypothesis=d, relevant_price_levels={"rolling_corr": corr, "residual_z": z, "close": float(b1.closes[-1])},
        hypothetical_invalidation_level=None, hypothetical_risk_info={"window": w},
        market_regime=detect_market_regime(b1),
        supporting_evidence=[f"Empirical correlation sign matches={regime_ok}"],
        contradictory_evidence=["Macro correlations are time-varying and can break permanently."],
        known_limitations=["Do not assume gold/USD/yield correlations are permanent."],
    )


def evaluate(strategy_id: str, data: dict[str, Any], params: dict[str, Any] | None = None, context: dict[str, Any] | None = None) -> dict[str, Any]:
    """Evaluate Category F Gold & Commodity strategy (F01–F12)."""
    sid = strategy_id.strip().upper()
    p = params or {}
    ctx = context or {}

    if sid == "F01":
        if not data.get("bars") or not data.get("dxy_bars"):
            return data_required_signal(strategy_id="F01", missing_data=["bars (Gold)", "dxy_bars (DXY)"], reason="Gold-Dollar Divergence requires Gold and DXY OHLCV bars.", context=ctx)
        return _eval_pair_divergence("F01", parse_bars(data["bars"]), parse_bars(data["dxy_bars"]), p, ctx, expected_sign=-1, label="Gold vs DXY")

    if sid == "F02":
        if not data.get("bars") or not data.get("real_yields"):
            return data_required_signal(strategy_id="F02", missing_data=["bars (Gold)", "real_yields (matched series)"], reason="Gold-Real Yield Divergence requires Gold bars and TIPS/real-yield observations.", context=ctx)
        b1 = parse_bars(data["bars"])
        ry = np.asarray([float(x) for x in data["real_yields"]], dtype=float)
        if len(ry) != len(b1) or len(ry) < 15:
            return data_required_signal(strategy_id="F02", missing_data=["real_yields matched to bars (>=15)"], reason="Matched real-yield series required.", context=ctx)
        w = min(int(p.get("window", 20)), len(b1) - 1)
        r_g = np.diff(b1.closes[-w - 1 :]) / b1.closes[-w - 1 : -1]
        d_ry = np.diff(ry[-w - 1 :])
        x = np.column_stack((np.ones(len(d_ry)), d_ry))
        coef, _, _, _ = np.linalg.lstsq(x, r_g, rcond=None)
        resid = r_g - x @ coef
        z = float((resid[-1] - np.mean(resid)) / max(float(np.std(resid, ddof=1)), 1e-12))
        th = float(p.get("z_entry", 1.8))
        d = "short" if z >= th else "long" if z <= -th else "neutral"
        return build_signal(
            strategy_id="F02", **ctx_meta(ctx, b1), setup_state="CONFIRMED" if d != "neutral" else "DEVELOPING",
            observed_conditions=[f"Gold sensitivity beta_real_yield={coef[1]:+.4f}, residual_z={z:+.2f}"],
            confirmation_status="confirmed" if d != "neutral" else "developing", missing_conditions=[],
            directional_hypothesis=d, relevant_price_levels={"beta_real_yield": float(coef[1]), "residual_z": z},
            hypothetical_invalidation_level=None, hypothetical_risk_info={"window": w},
            market_regime=detect_market_regime(b1), supporting_evidence=["Rolling regression residual"],
            contradictory_evidence=["Central-bank reserve demand or geopolitical stress can decouple gold from real yields."],
            known_limitations=["Macro correlations are regime-dependent."],
        )

    if sid == "F03":
        if not data.get("bars") or not data.get("silver_bars"):
            return data_required_signal(strategy_id="F03", missing_data=["bars (Gold)", "silver_bars (Silver)"], reason="Gold-Silver Ratio requires synchronized Gold and Silver OHLCV bars.", context=ctx)
        b_au, b_ag = parse_bars(data["bars"]), parse_bars(data["silver_bars"])
        n = min(len(b_au), len(b_ag))
        ratio = b_au.closes[-n:] / b_ag.closes[-n:]
        w = min(int(p.get("window", 40)), len(ratio))
        sub = ratio[-w:]
        z = float((sub[-1] - np.mean(sub)) / max(float(np.std(sub, ddof=1)), 1e-12))
        coint = cointegration(b_au.closes[-n:].tolist(), b_ag.closes[-n:].tolist()) if n >= 20 else {"reject_no_cointegration_5pct": False}
        is_coint = bool(coint.get("reject_no_cointegration_5pct", False))
        th = float(p.get("z_entry", 2.0))
        d = "short" if z >= th else "long" if z <= -th else "neutral"
        return build_signal(
            strategy_id="F03", **ctx_meta(ctx, b_au), setup_state="CONFIRMED" if d != "neutral" else "DEVELOPING",
            observed_conditions=[f"XAU/XAG ratio={ratio[-1]:.2f}, Z={z:+.2f}, coint_5pct={is_coint}"],
            confirmation_status="confirmed" if d != "neutral" else "developing", missing_conditions=[],
            directional_hypothesis=d, relevant_price_levels={"gold_silver_ratio": float(ratio[-1]), "ratio_z": z},
            hypothetical_invalidation_level=None, hypothetical_risk_info={"cointegrated": is_coint},
            market_regime=detect_market_regime(b_au), supporting_evidence=["Ratio mean reversion"],
            contradictory_evidence=["Industrial demand shifts can alter historical ratio equilibrium"],
            known_limitations=["Ratio Z-score assumes structural stationarity."],
        )

    if sid == "F04":
        sig = cat_e.evaluate("E01", data, {"pre_session": "asian", "trade_session": "london", **p}, ctx)
        sig["strategy_id"] = "F04"
        sig["details"] = {"delegated": "E01 London Breakout", "asset": "Gold/Commodity"}
        return sig

    if sid == "F05":
        bars = parse_bars(data.get("bars"))
        ind = compute_indicators(bars)
        idx = len(bars) - 1
        mask, _ = session_mask(bars.stamps, session_name="new_york")
        if not mask[idx]:
            return build_signal(
                strategy_id="F05", **ctx_meta(ctx, bars), setup_state="NO_SETUP",
                observed_conditions=["Outside New York session"], confirmation_status="outside_session",
                missing_conditions=["Active NY session bar"], directional_hypothesis="neutral",
                relevant_price_levels={}, hypothetical_invalidation_level=None,
                hypothetical_risk_info=hypothetical_risk(None, None, "long"),
                market_regime=detect_market_regime(bars), supporting_evidence=[], contradictory_evidence=[],
                known_limitations=["NY momentum evaluates inside NY hours only."],
            )
        atr = float(ind["atr_wilder"][idx]) if math.isfinite(ind["atr_wilder"][idx]) else float(np.mean(bars.highs - bars.lows))
        c, o = float(bars.closes[idx]), float(bars.opens[idx])
        rv = float(ind["relative_volume"][idx]) if math.isfinite(ind["relative_volume"][idx]) else 1.0
        if abs(c - o) >= 0.8 * atr and rv >= 1.0:
            d = "long" if c > o else "short"
            inv = float(bars.lows[idx]) - 0.2 * atr if d == "long" else float(bars.highs[idx]) + 0.2 * atr
            return build_signal(
                strategy_id="F05", **ctx_meta(ctx, bars), setup_state="CONFIRMED",
                observed_conditions=[f"NY Gold momentum bar ({abs(c-o)/atr:.2f} ATR, rel_vol={rv:.2f})"],
                confirmation_status="confirmed", missing_conditions=[], directional_hypothesis=d,
                relevant_price_levels={"entry_ref": c}, hypothetical_invalidation_level=inv,
                hypothetical_risk_info=hypothetical_risk(c, inv, d),
                market_regime=detect_market_regime(bars), supporting_evidence=["NY open momentum + volume proxy"],
                contradictory_evidence=[], known_limitations=["Futures/FX volume proxies may differ from COMEX exchange tape."],
            )
        return build_signal(
            strategy_id="F05", **ctx_meta(ctx, bars), setup_state="DEVELOPING",
            observed_conditions=["Inside NY session, momentum filter unmet"], confirmation_status="developing",
            missing_conditions=["Directional impulse >= 0.8 ATR"], directional_hypothesis="neutral",
            relevant_price_levels={}, hypothetical_invalidation_level=None,
            hypothetical_risk_info=hypothetical_risk(None, None, "long"),
            market_regime=detect_market_regime(bars), supporting_evidence=[], contradictory_evidence=[],
            known_limitations=["NY momentum requires range expansion."],
        )

    if sid == "F06":
        if not data.get("bars") or not data.get("open_interest"):
            return data_required_signal(strategy_id="F06", missing_data=["bars (COMEX futures)", "open_interest"], reason="COMEX Session Analysis requires futures OHLCV and open interest.", context=ctx)
        bars = parse_bars(data["bars"])
        oi = data["open_interest"]
        doi = float(oi[-1]) - float(oi[-2])
        dp = float(bars.closes[-1] - bars.closes[-2])
        d = "long" if dp > 0 and doi > 0 else "short" if dp < 0 and doi > 0 else "neutral"
        return build_signal(
            strategy_id="F06", **ctx_meta(ctx, bars), setup_state="CONFIRMED" if d != "neutral" else "DEVELOPING",
            observed_conditions=[f"COMEX session dPrice={dp:+.2f}, dOI={doi:+.0f}"], confirmation_status="confirmed" if d != "neutral" else "developing",
            missing_conditions=[], directional_hypothesis=d, relevant_price_levels={"close": float(bars.closes[-1]), "oi": float(oi[-1])},
            hypothetical_invalidation_level=None, hypothetical_risk_info={"oi_change": doi},
            market_regime=detect_market_regime(bars), supporting_evidence=["Futures volume + OI buildup"], contradictory_evidence=[],
            known_limitations=["OI changes reflect net clearinghouse contracts, not direct directional intent."],
        )

    if sid == "F07":
        bars = parse_bars(data.get("bars"))
        ind = compute_indicators(bars)
        idx = len(bars) - 1
        atr = float(ind["atr_wilder"][idx]) if math.isfinite(ind["atr_wilder"][idx]) else float(np.mean(bars.highs - bars.lows))
        ohlc4 = [[float(o), float(h), float(l), float(c)] for o, h, l, c in zip(bars.opens, bars.highs, bars.lows, bars.closes)]
        rv_est = range_volatility(ohlc4[-min(20, len(ohlc4)):])
        prev_c = float(bars.closes[idx - 1])
        c = float(bars.closes[idx])
        mult = float(p.get("vol_ratio_thresh", 1.3))
        if abs(c - prev_c) >= mult * atr:
            d = "long" if c > prev_c else "short"
            inv = prev_c
            return build_signal(
                strategy_id="F07", **ctx_meta(ctx, bars), setup_state="CONFIRMED",
                observed_conditions=[f"Gold volatility breakout ({abs(c-prev_c)/atr:.2f} ATR), GK vol={rv_est['garman_klass_volatility']:.2%}"],
                confirmation_status="confirmed", missing_conditions=[], directional_hypothesis=d,
                relevant_price_levels={"entry_ref": c, "garman_klass_vol": rv_est["garman_klass_volatility"]},
                hypothetical_invalidation_level=inv, hypothetical_risk_info=hypothetical_risk(c, inv, d),
                market_regime=detect_market_regime(bars), supporting_evidence=["Reuses range_volatility"], contradictory_evidence=[],
                known_limitations=["Volatility spikes around macro prints can reverse rapidly."],
            )
        return build_signal(
            strategy_id="F07", **ctx_meta(ctx, bars), setup_state="NO_SETUP",
            observed_conditions=[f"GK vol={rv_est['garman_klass_volatility']:.2%}"], confirmation_status="no_setup",
            missing_conditions=[f"|Close change| >= {mult} ATR"], directional_hypothesis="neutral",
            relevant_price_levels={"garman_klass_vol": rv_est["garman_klass_volatility"]},
            hypothetical_invalidation_level=None, hypothetical_risk_info=hypothetical_risk(None, None, "long"),
            market_regime=detect_market_regime(bars), supporting_evidence=[], contradictory_evidence=[],
            known_limitations=["Requires volatility expansion confirmation."],
        )

    if sid in ("F08", "F11"):
        actual, expected, hist_std = data.get("actual"), data.get("consensus", data.get("expected")), data.get("historical_std")
        if actual is None or expected is None or not hist_std:
            req = ["actual", "consensus", "historical_std"] if sid == "F08" else ["actual (inventory)", "expected (inventory)", "historical_std"]
            return data_required_signal(strategy_id=sid, missing_data=req, reason=f"{sid} requires actual vs expected release and historical surprise dispersion.", context=ctx)
        z = (float(actual) - float(expected)) / max(float(hist_std), 1e-9)
        # For inventory surprise (F11), higher-than-expected inventory is typically bearish for commodity price
        sign = -1.0 if sid == "F11" else 1.0
        eff = sign * z
        d = "long" if eff >= 1.0 else "short" if eff <= -1.0 else "neutral"
        return build_signal(
            strategy_id=sid, **ctx_meta(ctx), setup_state="CONFIRMED" if d != "neutral" else "NO_SETUP",
            observed_conditions=[f"{sid} surprise Z={z:+.2f}"], confirmation_status="confirmed" if d != "neutral" else "within_expectations",
            missing_conditions=[], directional_hypothesis=d, relevant_price_levels={"surprise_z": z},
            hypothetical_invalidation_level=None, hypothetical_risk_info={"event_risk": "High slippage during release"},
            market_regime="event_reaction", supporting_evidence=["Standardized macro/inventory shock"], contradictory_evidence=[],
            known_limitations=["Event direction depends on prevailing macro/supply regime."],
        )

    if sid == "F09":
        bars = parse_bars(data.get("bars"))
        rets = np.diff(bars.closes) / bars.closes[:-1]
        buckets: dict[int, list[float]] = {}
        for ts, r in zip(bars.stamps[1:], rets):
            m = datetime.fromtimestamp(int(ts), tz=timezone.utc).month
            buckets.setdefault(m, []).append(float(r))
        cur_m = datetime.fromtimestamp(int(bars.stamps[-1]), tz=timezone.utc).month
        m_rets = buckets.get(cur_m, [])
        if len(m_rets) < 2:
            return build_signal(
                strategy_id="F09", **ctx_meta(ctx, bars), setup_state="INSUFFICIENT_DATA",
                observed_conditions=[f"Only {len(m_rets)} observation(s) for month {cur_m}"],
                confirmation_status="insufficient_history", missing_conditions=["Multi-year seasonal observations"],
                directional_hypothesis="neutral", relevant_price_levels={"month": cur_m},
                hypothetical_invalidation_level=None, hypothetical_risk_info=hypothetical_risk(None, None, "long"),
                market_regime=detect_market_regime(bars), supporting_evidence=[], contradictory_evidence=[],
                known_limitations=["Seasonality requires multi-year independent periods."],
            )
        mu = float(np.mean(m_rets))
        sd = float(np.std(m_rets, ddof=1))
        t_stat = mu / (sd / math.sqrt(len(m_rets))) if sd > 1e-12 else 0.0
        d = "long" if t_stat >= 1.5 else "short" if t_stat <= -1.5 else "neutral"
        return build_signal(
            strategy_id="F09", **ctx_meta(ctx, bars), setup_state="CONFIRMED" if d != "neutral" else "NO_SETUP",
            observed_conditions=[f"Month {cur_m} seasonal mean={mu:+.3%}, t={t_stat:+.2f} (n={len(m_rets)})"],
            confirmation_status="confirmed" if d != "neutral" else "statistically_weak", missing_conditions=[],
            directional_hypothesis=d, relevant_price_levels={"month": cur_m, "mean_return": mu, "t_stat": t_stat},
            hypothetical_invalidation_level=None, hypothetical_risk_info={"observations": len(m_rets)},
            market_regime=detect_market_regime(bars), supporting_evidence=["Historical monthly return bucket"],
            contradictory_evidence=["Macro shocks frequently override seasonal averages"],
            known_limitations=["Spurious seasonality risk when sample years are few."],
        )

    if sid == "F10":
        front, back, dt_years = data.get("front_price"), data.get("back_price"), data.get("spread_years")
        if front is None or back is None or not dt_years:
            return data_required_signal(strategy_id="F10", missing_data=["front_price", "back_price", "spread_years"], reason="Commodity Term Structure requires front & deferred futures prices and maturity gap.", context=ctx)
        f1, f2, dt = float(front), float(back), float(dt_years)
        roll_yield = (f1 / f2 - 1.0) / dt
        structure = "backwardation" if f1 > f2 else "contango" if f2 > f1 else "flat"
        d = "long" if structure == "backwardation" else "short" if structure == "contango" else "neutral"
        return build_signal(
            strategy_id="F10", **ctx_meta(ctx), setup_state="CONFIRMED" if d != "neutral" else "NO_SETUP",
            observed_conditions=[f"Curve in {structure}: front={f1:.2f}, back={f2:.2f}, annualized_roll_yield={roll_yield:+.2%}"],
            confirmation_status="confirmed" if d != "neutral" else "flat", missing_conditions=[],
            directional_hypothesis=d, relevant_price_levels={"front": f1, "back": f2, "annualized_roll_yield": roll_yield, "structure": structure},
            hypothetical_invalidation_level=None, hypothetical_risk_info={"calendar_spread": f1 - f2},
            market_regime=f"term_structure_{structure}", supporting_evidence=["Positive roll carry in backwardation"],
            contradictory_evidence=["Curve can flip quickly on supply/demand shocks"], known_limitations=["Ignores contract rollover transaction costs."],
        )

    if sid == "F12":
        spot, fut, years = data.get("spot"), data.get("futures_price"), data.get("years")
        if spot is None or fut is None or not years:
            return data_required_signal(strategy_id="F12", missing_data=["spot", "futures_price", "years"], reason="Spot-Futures Relative Value requires spot, futures_price, and maturity years.", context=ctx)
        s, f, t = float(spot), float(fut), float(years)
        rate = float(data.get("rate", p.get("rate", 0.05)))
        storage = float(data.get("storage_rate", p.get("storage_rate", 0.005)))
        conv = float(data.get("convenience_yield", p.get("convenience_yield", 0.0)))
        fx_mult = float(data.get("fx_rate", 1.0))
        s_adj = s * fx_mult
        basis = futures_basis(s_adj, f, t, rate + storage, conv)
        mispricing = f - basis["theoretical_forward"]
        d = "short" if mispricing > 0 else "long" if mispricing < 0 else "neutral"
        return build_signal(
            strategy_id="F12", **ctx_meta(ctx), setup_state="CONFIRMED" if abs(mispricing) / s_adj > 0.002 else "NO_SETUP",
            observed_conditions=[f"Spot(adj)={s_adj:.2f}, Fut={f:.2f}, fair={basis['theoretical_forward']:.2f}, mispricing={mispricing:+.2f}"],
            confirmation_status="confirmed" if abs(mispricing) / s_adj > 0.002 else "within_carry_band", missing_conditions=[],
            directional_hypothesis=d, relevant_price_levels={**basis, "mispricing": mispricing},
            hypothetical_invalidation_level=None, hypothetical_risk_info={"net_carry_rate": rate + storage - conv},
            market_regime="commodity_basis", supporting_evidence=["Reuses futures_basis with storage & FX adjustment"],
            contradictory_evidence=["Physical delivery & lease-rate friction limit cash-and-carry arbitrage"], known_limitations=["Theoretical parity omits warehouse, insurance, and margin funding costs."],
        )

    raise ValueError(f"Unknown Category F strategy ID: {strategy_id}")


def generate_signals(strategy_id: str, data: dict[str, Any], params: dict[str, Any] | None = None) -> list[int]:
    """Generate causal bar-by-bar signals for OHLCV commodity strategies (F04, F05, F07)."""
    sid = strategy_id.strip().upper()
    if sid == "F04":
        return cat_e.generate_signals("E01", data, {"pre_session": "asian", "trade_session": "london", **(params or {})})
    if sid in ("F05", "F07"):
        bars = parse_bars(data.get("bars"))
        p = params or {}
        ind = compute_indicators(bars)
        n = len(bars)
        signals = [0] * n
        warmup = min(15, max(2, n - 2))
        mask, _ = session_mask(bars.stamps, session_name="new_york") if sid == "F05" else (np.ones(n, dtype=bool), [])
        mult = float(p.get("vol_ratio_thresh", 1.3))
        for idx in range(warmup, n):
            atr = float(ind["atr_wilder"][idx]) if math.isfinite(ind["atr_wilder"][idx]) else 1e-6
            if sid == "F05" and mask[idx]:
                diff = float(bars.closes[idx] - bars.opens[idx])
                if abs(diff) >= 0.8 * atr:
                    signals[idx] = 1 if diff > 0 else -1
            elif sid == "F07":
                diff = float(bars.closes[idx] - bars.closes[idx - 1])
                if abs(diff) >= mult * atr:
                    signals[idx] = 1 if diff > 0 else -1
        return signals
    raise ValueError(f"Strategy {sid} requires macro/multi-asset/term-structure inputs; evaluate() supported.")
