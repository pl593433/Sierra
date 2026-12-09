"""Category D: Indian F&O Strategies (D01–D13) reusing derivatives, price-action, and indicator engines."""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from core import strategies_indicators as cat_c
from core import strategies_price_action as cat_a
from core.financial_derivatives import futures_basis, option_payoff
from core.quant_derivatives_ext import bsm_full_greeks, iv_rank_percentile, portfolio_greeks
from core.quant_strategies_hft import momentum_carry_rank
from core.strategy_engine import (
    build_signal,
    ctx_meta,
    data_required_signal,
    detect_market_regime,
    hypothetical_risk,
    parse_bars,
)

# Representative NSE/BSE specification defaults (caller can override with date-valid contract specs)
INDIAN_CONTRACT_DEFAULTS: dict[str, dict[str, Any]] = {
    "NIFTY": {"exchange": "NSE", "lot_size": 75, "tick_size": 0.05},
    "BANKNIFTY": {"exchange": "NSE", "lot_size": 30, "tick_size": 0.05},
    "FINNIFTY": {"exchange": "NSE", "lot_size": 65, "tick_size": 0.05},
    "MIDCPNIFTY": {"exchange": "NSE", "lot_size": 120, "tick_size": 0.05},
    "SENSEX": {"exchange": "BSE", "lot_size": 20, "tick_size": 0.05},
}


def indian_fno_transaction_costs(
    notional: float,
    instrument_type: str = "options_sell",
    *,
    brokerage_flat: float = 20.0,
) -> dict[str, float]:
    """Estimate statutory Indian F&O research transaction costs (STT, exchange, SEBI, stamp, GST)."""
    val = abs(float(notional))
    itype = instrument_type.lower()
    if itype == "options_sell":
        stt = val * 0.001  # 0.1% on option sell premium
        exch = val * 0.0003503
        stamp = 0.0
    elif itype == "options_buy":
        stt = 0.0
        exch = val * 0.0003503
        stamp = val * 0.00003
    elif itype == "futures_sell":
        stt = val * 0.0002
        exch = val * 0.0000188
        stamp = 0.0
    else:  # futures_buy
        stt = 0.0
        exch = val * 0.0000188
        stamp = val * 0.00002
    sebi = val * 1e-6
    gst = 0.18 * (brokerage_flat + exch + sebi)
    total = brokerage_flat + stt + exch + sebi + stamp + gst
    return {
        "notional": val,
        "brokerage": brokerage_flat,
        "stt": stt,
        "exchange_charge": exch,
        "sebi_fee": sebi,
        "stamp_duty": stamp,
        "gst": gst,
        "total_cost": total,
        "cost_bps": (total / val * 10_000.0) if val > 0 else 0.0,
    }


def _eval_d01(data: dict[str, Any], params: dict[str, Any], context: dict[str, Any] | None) -> dict[str, Any]:
    sub = str(params.get("sub_strategy", "orb")).lower()
    p = {"session": "nse_ist", **params}
    if sub in ("orb", "a12"):
        sig = cat_a.evaluate("A12", data, p, context)
    elif sub in ("vwap_reversion", "c08"):
        sig = cat_c.evaluate("C08", data, p, context)
    elif sub in ("vwap_continuation", "c09"):
        sig = cat_c.evaluate("C09", data, p, context)
    elif sub in ("gap_fill", "a13"):
        sig = cat_a.evaluate("A13", data, p, context)
    elif sub in ("gap_go", "a14"):
        sig = cat_a.evaluate("A14", data, p, context)
    else:
        sig = cat_a.evaluate("A15", data, {"tz": "Asia/Kolkata", **p}, context)
    sig["strategy_id"] = "D01"
    sig["market"] = str((context or {}).get("market", "NSE_INDIA"))
    sig["details"] = {"delegated_strategy": sub, "session": "09:15-15:30 IST"}
    return sig


def _eval_d02(data: dict[str, Any], params: dict[str, Any], context: dict[str, Any] | None) -> dict[str, Any]:
    oi = data.get("open_interest")
    bars_raw = data.get("bars")
    if not bars_raw or not isinstance(oi, list) or len(oi) < 2:
        return data_required_signal(
            strategy_id="D02",
            missing_data=["bars", "open_interest (matched length >= 2)"],
            reason="Open Interest strategies require chronological OHLCV bars and matched open_interest series.",
            context=context,
        )
    bars = parse_bars(bars_raw)
    if len(oi) != len(bars):
        raise ValueError("open_interest length must match bars length.")
    oi_arr = np.asarray([float(x) for x in oi], dtype=float)
    dp = float(bars.closes[-1] - bars.closes[-2])
    doi = float(oi_arr[-1] - oi_arr[-2])
    oi_pct = doi / max(oi_arr[-2], 1.0)
    min_oi_pct = float(params.get("oi_change_min_pct", 0.01))

    if dp > 0 and doi > 0:
        quadrant, direction = "long_buildup", "long"
    elif dp < 0 and doi > 0:
        quadrant, direction = "short_buildup", "short"
    elif dp < 0 and doi < 0:
        quadrant, direction = "long_unwinding", "short"
    elif dp > 0 and doi < 0:
        quadrant, direction = "short_covering", "long"
    else:
        quadrant, direction = "neutral", "neutral"

    oi_accel = float((oi_arr[-1] - oi_arr[-2]) - (oi_arr[-2] - oi_arr[-3])) if len(oi_arr) >= 3 else 0.0
    state = "CONFIRMED" if abs(oi_pct) >= min_oi_pct and quadrant != "neutral" else "DEVELOPING"
    pcr = None
    chain = data.get("option_chain")
    if isinstance(chain, list) and chain:
        put_oi = sum(float(r.get("oi", 0.0)) for r in chain if str(r.get("kind", "")).lower() == "put")
        call_oi = sum(float(r.get("oi", 0.0)) for r in chain if str(r.get("kind", "")).lower() == "call")
        pcr = put_oi / call_oi if call_oi > 0 else None

    c = float(bars.closes[-1])
    inv = float(bars.lows[-1]) if direction == "long" else float(bars.highs[-1]) if direction == "short" else None
    regime = detect_market_regime(bars)
    meta = ctx_meta(context, bars)
    return build_signal(
        strategy_id="D02",
        **meta,
        setup_state=state,
        observed_conditions=[f"OI quadrant={quadrant} (dPrice={dp:+.2f}, dOI={doi:+.0f} [{oi_pct:+.2%}], accel={oi_accel:+.0f})"],
        confirmation_status="confirmed" if state == "CONFIRMED" else "developing",
        missing_conditions=[] if state == "CONFIRMED" else [f"|OI change| >= {min_oi_pct:.2%}"],
        directional_hypothesis=direction,
        relevant_price_levels={"close": c, "oi_latest": float(oi_arr[-1]), "pcr": pcr},
        hypothetical_invalidation_level=inv,
        hypothetical_risk_info=hypothetical_risk(c, inv, direction) if state == "CONFIRMED" else hypothetical_risk(None, None, "long"),
        market_regime=regime,
        supporting_evidence=[f"Heuristic quadrant: {quadrant}"],
        contradictory_evidence=["Price-OI classification is a heuristic interpretation, not guaranteed institutional directional proof."],
        known_limitations=["Heuristic OI interpretation cannot distinguish hedged spreads from directional bets."],
    )


def _eval_d03_d04_d05(sid: str, data: dict[str, Any], params: dict[str, Any], context: dict[str, Any] | None) -> dict[str, Any]:
    spot = data.get("spot")
    strike = data.get("strike")
    iv = data.get("iv")
    dte_days = data.get("dte_days", params.get("dte_days"))
    if spot is None or strike is None or iv is None or dte_days is None:
        return data_required_signal(
            strategy_id=sid,
            missing_data=["spot", "strike", "iv", "dte_days"],
            reason=f"{sid} requires underlying spot, strike, implied volatility (iv), and dte_days.",
            context=context,
        )
    s = float(spot)
    k = float(strike)
    sigma = float(iv)
    years = max(float(dte_days) / 365.0, 1e-5)
    rate = float(data.get("rate", params.get("rate", 0.065)))
    kind = str(data.get("kind", params.get("kind", "call"))).lower()
    greeks = bsm_full_greeks(spot=s, strike=k, years=years, rate=rate, volatility=sigma, kind=kind)

    iv_hist = data.get("iv_history")
    ivr = iv_rank_percentile(sigma, [float(x) for x in iv_hist]) if isinstance(iv_hist, list) and len(iv_hist) >= 5 else None
    rv = data.get("realized_volatility")
    bid = data.get("bid")
    ask = data.get("ask")
    spread_pct = (200.0 * (float(ask) - float(bid)) / (float(ask) + float(bid))) if bid and ask and float(ask) >= float(bid) > 0 else None

    if sid == "D03":
        min_delta = float(params.get("min_delta", 0.30))
        max_ivr = float(params.get("max_iv_rank", 75.0))
        ok_delta = abs(greeks["delta"]) >= min_delta
        ok_iv = ivr is None or ivr["iv_rank"] <= max_ivr
        ok_liq = spread_pct is None or spread_pct <= float(params.get("max_spread_pct", 2.5))
        confirmed = ok_delta and ok_iv and ok_liq
        direction = "long" if kind == "call" else "short"
        return build_signal(
            strategy_id="D03",
            **ctx_meta(context),
            setup_state="CONFIRMED" if confirmed else "DEVELOPING",
            observed_conditions=[f"Option buy screen: delta={greeks['delta']:.3f}, gamma={greeks['gamma']:.5f}, theta/day={greeks['theta_per_year']/365:.3f}, vega={greeks['vega_per_unit_volatility']:.3f}"],
            confirmation_status="confirmed" if confirmed else "filter_pending",
            missing_conditions=[] if confirmed else ["Delta/IV-rank/spread filter satisfaction"],
            directional_hypothesis=direction,
            relevant_price_levels={"spot": s, "strike": k, "bsm_price": greeks["price"], "iv": sigma, "iv_rank": ivr["iv_rank"] if ivr else None, "spread_pct": spread_pct},
            hypothetical_invalidation_level=None,
            hypothetical_risk_info={"max_premium_risk_per_unit": greeks["price"], "theta_daily_decay": greeks["theta_per_year"] / 365.0},
            market_regime="volatility_expansion_candidate",
            supporting_evidence=["Defined maximum loss limited to option premium paid"],
            contradictory_evidence=["Theta decay erodes value if underlying stalls"],
            known_limitations=["Requires real-time option chain bid-ask verification before research comparison."],
        )

    if sid == "D04":
        vrp = (sigma - float(rv)) if rv is not None else None
        gap_shock = float(params.get("gap_shock_pct", 0.05))
        shocked_s = s * (1.0 + gap_shock if kind == "call" else 1.0 - gap_shock)
        shock_intrinsic = max(0.0, (shocked_s - k) if kind == "call" else (k - shocked_s))
        tail_loss = max(0.0, shock_intrinsic - greeks["price"])
        confirmed = (vrp is None or vrp >= float(params.get("min_iv_rv_spread", 0.02))) and abs(greeks["delta"]) <= 0.45
        return build_signal(
            strategy_id="D04",
            **ctx_meta(context),
            setup_state="CONFIRMED" if confirmed else "DEVELOPING",
            observed_conditions=[f"Option sell screen: IV={sigma:.2%}, VRP={vrp:.2%}" if vrp is not None else f"Option sell screen: IV={sigma:.2%}, theta/day={-greeks['theta_per_year']/365:.3f}"],
            confirmation_status="confirmed" if confirmed else "filter_pending",
            missing_conditions=[] if confirmed else ["Positive IV-RV volatility risk premium"],
            directional_hypothesis="neutral",
            relevant_price_levels={"spot": s, "strike": k, "bsm_premium": greeks["price"], "vrp": vrp, "gap_shock_loss_per_unit": tail_loss},
            hypothetical_invalidation_level=k,
            hypothetical_risk_info={"tail_warning": "POTENTIALLY UNLIMITED LOSS ON NAKED SHORT CALLS / SEVERE GAP RISK ON SHORT PUTS", "simulated_gap_loss": tail_loss},
            market_regime="range_or_iv_contraction",
            supporting_evidence=["Positive daily theta carry"],
            contradictory_evidence=["POTENTIALLY UNLIMITED LOSS on uncovered calls; tail-gap risk"],
            known_limitations=["Uncovered option writing has asymmetric tail risk; margin & hedge caps are critical."],
        )

    # D05 Expiry Strategy
    chain = data.get("option_chain")
    max_pain_strike = None
    if isinstance(chain, list) and chain:
        strikes = sorted({float(r["strike"]) for r in chain if "strike" in r})
        if strikes:
            def _pain(test_s: float) -> float:
                tot = 0.0
                for row in chain:
                    rk = float(row["strike"])
                    roi = float(row.get("oi", 0.0))
                    rkind = str(row.get("kind", "call")).lower()
                    tot += roi * max(0.0, (test_s - rk) if rkind == "call" else (rk - test_s))
                return tot
            max_pain_strike = min(strikes, key=_pain)
    near_expiry = float(dte_days) <= float(params.get("max_dte_days", 2.0))
    return build_signal(
        strategy_id="D05",
        **ctx_meta(context),
        setup_state="CONFIRMED" if near_expiry else "DEVELOPING",
        observed_conditions=[f"Expiry analysis DTE={dte_days}d: gamma={greeks['gamma']:.5f}, theta/day={greeks['theta_per_year']/365:.3f}, max_pain={max_pain_strike}"],
        confirmation_status="confirmed" if near_expiry else "pre_expiry",
        missing_conditions=[] if near_expiry else ["Near-expiry window (DTE <= max_dte_days)"],
        directional_hypothesis="neutral",
        relevant_price_levels={"spot": s, "strike": k, "gamma": greeks["gamma"], "max_pain_hypothesis": max_pain_strike},
        hypothetical_invalidation_level=None,
        hypothetical_risk_info={"gamma_acceleration": greeks["gamma"], "theta_daily": greeks["theta_per_year"] / 365.0},
        market_regime="expiry_gamma_regime",
        supporting_evidence=["Explicit BSM short-DTE gamma/theta convexity measurement"],
        contradictory_evidence=["Max-pain pinning is a weak heuristic and breaks easily on directional expiry flows"],
        known_limitations=["Expiry-day liquidity and bid-ask spreads can deteriorate rapidly near close."],
    )


def _eval_d06_d07_d08(sid: str, data: dict[str, Any], params: dict[str, Any], context: dict[str, Any] | None) -> dict[str, Any]:
    legs = data.get("legs")
    spot = data.get("spot")
    if not isinstance(legs, list) or not legs or spot is None:
        return data_required_signal(
            strategy_id=sid,
            missing_data=["spot", "legs ([{kind, strike, premium, quantity, ...}])"],
            reason=f"{sid} requires underlying spot and multi-leg option specifications.",
            context=context,
        )
    s = float(spot)
    years = float(data.get("years", params.get("years", 14.0 / 365.0)))
    rate = float(data.get("rate", params.get("rate", 0.065)))
    iv = float(data.get("iv", params.get("iv", 0.16)))
    payoff_legs = [{"kind": l["kind"], "strike": float(l["strike"]), "premium": float(l["premium"]), "quantity": float(l["quantity"])} for l in legs]
    grid = np.linspace(max(1.0, s * 0.85), s * 1.15, 31).tolist()
    payoff = option_payoff(payoff_legs, grid)["terminal_pnl"]
    pnls = [row["pnl"] for row in payoff]
    greek_legs = [
        {"strike": float(l["strike"]), "years": float(l.get("years", years)), "volatility": float(l.get("iv", iv)), "kind": l["kind"], "quantity": float(l["quantity"])}
        for l in legs
    ]
    pg = portfolio_greeks(greek_legs, spot=s, rate=rate)["portfolio_greeks"]
    net_delta = pg["delta"]
    direction = "long" if net_delta > 0.1 else "short" if net_delta < -0.1 else "neutral"
    return build_signal(
        strategy_id=sid,
        **ctx_meta(context),
        setup_state="CONFIRMED",
        observed_conditions=[f"Evaluated {len(legs)}-leg option structure: max_sim_pnl={max(pnls):.2f}, min_sim_pnl={min(pnls):.2f}, net_delta={net_delta:.3f}, net_vega={pg['vega_per_unit_volatility']:.3f}"],
        confirmation_status="confirmed",
        missing_conditions=[],
        directional_hypothesis=direction,
        relevant_price_levels={"spot": s, "max_simulated_pnl": max(pnls), "min_simulated_pnl": min(pnls)},
        hypothetical_invalidation_level=None,
        hypothetical_risk_info={"portfolio_greeks": pg, "sample_payoff_points": payoff[::5]},
        market_regime="defined_or_vol_structure",
        supporting_evidence=["Reuses Sierra option_payoff and portfolio_greeks engines"],
        contradictory_evidence=["Expiry payoff ignores early assignment, margin calls, and intraday vol skew shifts"],
        known_limitations=["Simulated payoff over +/-15% grid; check wings for unlimited tail risk if short options are unhedged."],
    )


def _eval_d09(data: dict[str, Any], params: dict[str, Any], context: dict[str, Any] | None) -> dict[str, Any]:
    port_val = data.get("portfolio_value")
    beta = float(data.get("portfolio_beta", params.get("portfolio_beta", 1.0)))
    fut_price = data.get("futures_price", data.get("spot"))
    lot_size = float(data.get("lot_size", params.get("lot_size", INDIAN_CONTRACT_DEFAULTS["NIFTY"]["lot_size"])))
    if port_val is None or fut_price is None:
        return data_required_signal(
            strategy_id="D09",
            missing_data=["portfolio_value", "futures_price (or spot)"],
            reason="Hedging sizing requires portfolio_value and hedge instrument price.",
            context=context,
        )
    pv = float(port_val)
    fp = float(fut_price)
    hedge_notional = pv * beta
    lots_exact = hedge_notional / max(fp * lot_size, 1e-9)
    return build_signal(
        strategy_id="D09",
        **ctx_meta(context),
        setup_state="CONFIRMED",
        observed_conditions=[f"Beta hedge sizing: portfolio={pv:.2f}, beta={beta:.2f}, futures_lots={lots_exact:.2f} (lot={lot_size:.0f})"],
        confirmation_status="confirmed",
        missing_conditions=[],
        directional_hypothesis="neutral",
        relevant_price_levels={"hedge_notional": hedge_notional, "recommended_lots_rounded": round(lots_exact), "exact_lots": lots_exact},
        hypothetical_invalidation_level=None,
        hypothetical_risk_info={"residual_tracking_risk": "Basis and beta instability remain"},
        market_regime="risk_hedging",
        supporting_evidence=["Standard beta-adjusted notional hedge ratio"],
        contradictory_evidence=["Historical equity beta can shift sharply during stress regimes"],
        known_limitations=["Rounded integer lots create residual over/under-hedge."],
    )


def _eval_d10(data: dict[str, Any], params: dict[str, Any], context: dict[str, Any] | None) -> dict[str, Any]:
    spot = data.get("spot")
    fut = data.get("futures_price")
    years = data.get("years")
    if spot is None or fut is None or years is None:
        return data_required_signal(
            strategy_id="D10",
            missing_data=["spot", "futures_price", "years"],
            reason="Relative Value cash-futures / parity check requires spot, futures_price, and years to expiry.",
            context=context,
        )
    s, f, t = float(spot), float(fut), float(years)
    rate = float(data.get("rate", params.get("rate", 0.065)))
    q = float(data.get("dividend_yield", params.get("dividend_yield", 0.012)))
    basis = futures_basis(s, f, t, rate, q)
    mispricing = f - basis["theoretical_forward"]
    costs = indian_fno_transaction_costs(s + f, "futures_sell")
    net_edge = abs(mispricing) - costs["total_cost"] / max(float(data.get("lot_size", 1.0)), 1.0)
    parity_diff = None
    if all(k in data for k in ("call_price", "put_price", "strike")):
        k = float(data["strike"])
        parity_diff = float(data["call_price"]) - float(data["put_price"]) - (s * math.exp(-q * t) - k * math.exp(-rate * t))
    direction = "short" if mispricing > 0 else "long" if mispricing < 0 else "neutral"
    confirmed = net_edge > 0
    return build_signal(
        strategy_id="D10",
        **ctx_meta(context),
        setup_state="CONFIRMED" if confirmed else "NO_SETUP",
        observed_conditions=[f"Basis={basis['basis_futures_minus_spot']:.2f}, fair_forward={basis['theoretical_forward']:.2f}, mispricing={mispricing:+.2f}, put_call_parity_diff={parity_diff}"],
        confirmation_status="confirmed" if confirmed else "below_cost_threshold",
        missing_conditions=[] if confirmed else ["Mispricing exceeding statutory Indian F&O transaction costs"],
        directional_hypothesis=direction,
        relevant_price_levels={"spot": s, "futures": f, "theoretical_forward": basis["theoretical_forward"], "mispricing": mispricing, "parity_diff": parity_diff},
        hypothetical_invalidation_level=None,
        hypothetical_risk_info={"estimated_cost_bps": costs["cost_bps"], "net_edge_per_unit": net_edge},
        market_regime="derivatives_relative_value",
        supporting_evidence=["Reuses futures_basis and Indian STT/exchange cost model"],
        contradictory_evidence=["Requires simultaneous cash/futures execution and margin funding"],
        known_limitations=["Research basis check only; ignores borrow cost and margin funding rates."],
    )


def _eval_d11(data: dict[str, Any], params: dict[str, Any], context: dict[str, Any] | None) -> dict[str, Any]:
    flows = data.get("institutional_flows")
    bars_raw = data.get("bars")
    if not isinstance(flows, list) or len(flows) < 5 or not bars_raw:
        return data_required_signal(
            strategy_id="D11",
            missing_data=["bars", "institutional_flows (dated FII/DII/participant OI with known_at/publication_lag)"],
            reason="Institutional Positioning requires dated FII/DII or participant-wise OI data respecting publication delays.",
            context=context,
        )
    bars = parse_bars(bars_raw)
    lag = max(1, int(params.get("lag_sessions", 1)))
    if len(flows) <= lag:
        return data_required_signal(strategy_id="D11", missing_data=["institutional_flows exceeding publication lag"], reason="Insufficient lagged institutional flow records.", context=context)
    # Use only flows available after publication lag
    usable = flows[:-lag]
    fii_net = np.array([float(r.get("fii_net", 0.0)) for r in usable], dtype=float)
    sd = float(np.std(fii_net, ddof=1)) if len(fii_net) > 1 else 0.0
    z = float((fii_net[-1] - np.mean(fii_net)) / sd) if sd > 1e-9 else 0.0
    direction = "long" if z >= 1.5 else "short" if z <= -1.5 else "neutral"
    state = "CONFIRMED" if abs(z) >= 1.5 else "DEVELOPING"
    return build_signal(
        strategy_id="D11",
        **ctx_meta(context, bars),
        setup_state=state,
        observed_conditions=[f"Lagged (t-{lag}) FII net flow z-score={z:.2f}"],
        confirmation_status="confirmed" if state == "CONFIRMED" else "developing",
        missing_conditions=[] if state == "CONFIRMED" else ["|FII flow z| >= 1.5"],
        directional_hypothesis=direction,
        relevant_price_levels={"latest_lagged_fii_net": float(fii_net[-1]), "z_score": z},
        hypothetical_invalidation_level=None,
        hypothetical_risk_info={"publication_lag_sessions": lag},
        market_regime=detect_market_regime(bars),
        supporting_evidence=["Strictly enforces post-settlement publication lag"],
        contradictory_evidence=["EOD institutional flow data is delayed by at least one session"],
        known_limitations=["Lagged participant data cannot capture intraday flow reversals."],
    )


def _eval_d12(data: dict[str, Any], params: dict[str, Any], context: dict[str, Any] | None) -> dict[str, Any]:
    sectors = data.get("sector_returns_matrix")
    names = data.get("sector_names")
    if not isinstance(sectors, list) or len(sectors) < 2:
        return data_required_signal(
            strategy_id="D12",
            missing_data=["sector_returns_matrix (T x N sectors)"],
            reason="Sector Rotation requires an aligned multi-sector return matrix (T x N).",
            context=context,
        )
    lb = min(int(params.get("lookback", 12)), len(sectors))
    res = momentum_carry_rank(sectors, lookback=lb)
    n_sec = len(res["ranks"])
    labels = names if isinstance(names, list) and len(names) == n_sec else [f"sector_{i}" for i in range(n_sec)]
    ranked = sorted(zip(labels, res["ranks"], res["momentum_returns"], res["long_short_weights"]), key=lambda x: x[1])
    leader = ranked[0][0]
    laggard = ranked[-1][0]
    return build_signal(
        strategy_id="D12",
        **ctx_meta(context),
        setup_state="CONFIRMED",
        observed_conditions=[f"Sector rotation ranked {n_sec} sectors over {lb} periods: leader={leader}, laggard={laggard}"],
        confirmation_status="confirmed",
        missing_conditions=[],
        directional_hypothesis="long",
        relevant_price_levels={"leader": leader, "laggard": laggard, "ranking": [{"sector": s, "rank": r, "return": m, "weight": w} for s, r, m, w in ranked]},
        hypothetical_invalidation_level=None,
        hypothetical_risk_info={"cross_sectional_dispersion": float(np.std(res["momentum_returns"]))},
        market_regime="sector_rotation",
        supporting_evidence=["Reuses quant_strategies_hft.momentum_carry_rank"],
        contradictory_evidence=["Rotation signals suffer during sudden macro correlation spikes"],
        known_limitations=["Cross-sectional relative rank can select negative-return leaders during broad market selloffs."],
    )


def _eval_d13(data: dict[str, Any], params: dict[str, Any], context: dict[str, Any] | None) -> dict[str, Any]:
    contrib = data.get("constituent_returns")
    weights = data.get("constituent_weights")
    if not isinstance(contrib, list) or not isinstance(weights, list) or len(contrib) != len(weights) or len(contrib) < 3:
        return data_required_signal(
            strategy_id="D13",
            missing_data=["constituent_returns", "constituent_weights"],
            reason="Index Intelligence requires constituent returns and index weights.",
            context=context,
        )
    r = np.asarray([float(x) for x in contrib], dtype=float)
    w = np.asarray([float(x) for x in weights], dtype=float)
    w = w / max(float(np.sum(w)), 1e-12)
    cap_ret = float(np.sum(w * r))
    eq_ret = float(np.mean(r))
    breadth_adv = float(np.mean(r > 0.0))
    spread = cap_ret - eq_ret
    divergent = abs(spread) >= 0.005 or (cap_ret > 0 and breadth_adv < 0.45) or (cap_ret < 0 and breadth_adv > 0.55)
    direction = "short" if (cap_ret > 0 and breadth_adv < 0.45) else "long" if (cap_ret < 0 and breadth_adv > 0.55) else "neutral"
    return build_signal(
        strategy_id="D13",
        **ctx_meta(context),
        setup_state="CONFIRMED" if divergent else "DEVELOPING",
        observed_conditions=[f"Cap-weighted={cap_ret:+.2%}, Equal-weight={eq_ret:+.2%}, Breadth adv={breadth_adv:.1%}, Divergence={spread:+.2%}"],
        confirmation_status="confirmed" if divergent else "aligned_breadth",
        missing_conditions=[] if divergent else ["Heavyweight vs breadth divergence"],
        directional_hypothesis=direction,
        relevant_price_levels={"cap_weighted_return": cap_ret, "equal_weight_return": eq_ret, "breadth_advancers_frac": breadth_adv},
        hypothetical_invalidation_level=None,
        hypothetical_risk_info={"breadth_spread": spread},
        market_regime="index_internals",
        supporting_evidence=["Measures heavyweight leadership concentration vs broad index participation"],
        contradictory_evidence=["Narrow heavyweight rallies can persist longer than mean-reversion expectations"],
        known_limitations=["Requires complete constituent snapshot without survivorship omission."],
    )


def evaluate(strategy_id: str, data: dict[str, Any], params: dict[str, Any] | None = None, context: dict[str, Any] | None = None) -> dict[str, Any]:
    """Evaluate Category D Indian F&O strategy (D01–D13)."""
    sid = strategy_id.strip().upper()
    p = params or {}
    if sid == "D01":
        return _eval_d01(data, p, context)
    if sid == "D02":
        return _eval_d02(data, p, context)
    if sid in ("D03", "D04", "D05"):
        return _eval_d03_d04_d05(sid, data, p, context)
    if sid in ("D06", "D07", "D08"):
        return _eval_d06_d07_d08(sid, data, p, context)
    if sid == "D09":
        return _eval_d09(data, p, context)
    if sid == "D10":
        return _eval_d10(data, p, context)
    if sid == "D11":
        return _eval_d11(data, p, context)
    if sid == "D12":
        return _eval_d12(data, p, context)
    if sid == "D13":
        return _eval_d13(data, p, context)
    raise ValueError(f"Unknown Category D strategy ID: {strategy_id}")


def generate_signals(strategy_id: str, data: dict[str, Any], params: dict[str, Any] | None = None) -> list[int]:
    """Generate causal bar-by-bar signals for OHLCV-backtestable Category D strategies (D01, D02)."""
    sid = strategy_id.strip().upper()
    p = params or {}
    if sid == "D01":
        sub = str(p.get("sub_strategy", "orb")).lower()
        merged = {"session": "nse_ist", **p}
        if sub in ("orb", "a12"):
            return cat_a.generate_signals("A12", data, merged)
        if sub in ("vwap_reversion", "c08"):
            return cat_c.generate_signals("C08", data, merged)
        if sub in ("vwap_continuation", "c09"):
            return cat_c.generate_signals("C09", data, merged)
        if sub in ("gap_fill", "a13"):
            return cat_a.generate_signals("A13", data, merged)
        if sub in ("gap_go", "a14"):
            return cat_a.generate_signals("A14", data, merged)
        return cat_a.generate_signals("A15", data, {"tz": "Asia/Kolkata", **merged})
    if sid == "D02":
        bars = parse_bars(data.get("bars"))
        oi = data.get("open_interest")
        if not isinstance(oi, list) or len(oi) != len(bars):
            raise ValueError("DATA_REQUIRED: open_interest matched to bars required for D02 backtest.")
        min_oi_pct = float(p.get("oi_change_min_pct", 0.01))
        signals = [0] * len(bars)
        for i in range(1, len(bars)):
            dp = float(bars.closes[i] - bars.closes[i - 1])
            doi = float(oi[i] - oi[i - 1])
            oi_pct = doi / max(float(oi[i - 1]), 1.0)
            if abs(oi_pct) >= min_oi_pct:
                if dp > 0 and doi > 0 or dp > 0 and doi < 0:
                    signals[i] = 1
                elif dp < 0:
                    signals[i] = -1
        return signals
    raise ValueError(f"Strategy {sid} requires specialized derivatives/chain/panel simulation; use evaluate() or options payoff.")
