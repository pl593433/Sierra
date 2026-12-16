"""Cross-Chart Intelligence across independently identified trading instruments.

Analyses alignment, divergence, relative strength, option premium expansion/contraction,
and derivatives sensitivity across index, call option, put option, futures, sector,
and multi-timeframe charts without ever confusing their identities.
"""

from __future__ import annotations

from typing import Any

from core.financial_analysis import european_option
from core.financial_derivatives import futures_basis
from core.trading_intelligence import number


def _instrument_return_pct(analysis: dict[str, Any], quote: dict[str, Any] | None = None) -> tuple[float | None, str]:
    """Return latest observed percentage move and its provenance."""
    forming = analysis.get("forming_candle") or {}
    ohlc = forming.get("observed_ohlc") or {}
    o_f, c_f = number(ohlc.get("open")), number(ohlc.get("close"))
    if o_f and c_f and o_f > 0:
        return ((c_f / o_f) - 1.0) * 100.0, "forming_candle"

    mom = (analysis.get("momentum") or {}).get("roc_3_bars_pct")
    if number(mom) is not None:
        return float(mom), "closed_3_bar_roc"

    closed = (analysis.get("closed_candle") or {}).get("ohlcv") or {}
    o_c, c_c = number(closed.get("open")), number(closed.get("close"))
    if o_c and c_c and o_c > 0:
        return ((c_c / o_c) - 1.0) * 100.0, "latest_closed_bar"

    if quote and number(quote.get("change_pct")) is not None:
        return float(quote["change_pct"]), "quote_snapshot"
    return None, "unavailable"


def _direction_label(ret: float | None, eps: float = 0.03) -> str:
    if ret is None:
        return "unknown"
    if ret > eps:
        return "up"
    if ret < -eps:
        return "down"
    return "flat"


def _structure_summary(analysis: dict[str, Any]) -> str:
    bs = analysis.get("breakout_status") or {}
    if bs.get("confirmed_breakout"):
        return str(bs["confirmed_breakout"]).replace("_", " ")
    if bs.get("intrabar_breakout"):
        return str(bs["intrabar_breakout"]).replace("_", " ")
    ms = analysis.get("market_structure") or {}
    bias = ms.get("bias")
    if bias and bias != "insufficient_swings":
        return bias
    hist = analysis.get("historical_context") or {}
    trend = (hist.get("regime") or {}).get("trend")
    return f"trend {trend}" if trend and trend != "unknown" else "observing"


def analyze_cross_charts(
    *,
    charts: list[dict[str, Any]],
    analyses: dict[str, dict[str, Any]],
    quotes: dict[str, dict[str, Any]] | None = None,
    option_chains: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Compare independently identified charts and surface grounded cross-market observations."""
    quotes = quotes or {}
    option_chains = option_chains or {}

    identified = [
        c for c in charts
        if c.get("identity_status") not in {"unknown", "ambiguous"} and c.get("instrument")
    ]
    if len(identified) < 2 and len(analyses) < 2:
        return {
            "available": False,
            "reason": "Need at least two independently identified charts/instruments for cross-chart analysis.",
            "pairs": [],
            "observations": [],
        }

    # Build normalized profiles keyed by instrument
    profiles: dict[str, dict[str, Any]] = {}
    for ch in identified:
        inst = ch["instrument"]
        sym = ch.get("symbol") or inst
        ana = analyses.get(inst) or analyses.get(sym) or {}
        q = quotes.get(sym) or quotes.get(inst)
        ret, ret_src = _instrument_return_pct(ana, q)
        profiles[inst] = {
            "instrument": inst,
            "chart_id": ch.get("chart_id"),
            "spatial_location": ch.get("spatial_location"),
            "instrument_type": ch.get("instrument_type", "unknown"),
            "underlying": ch.get("underlying"),
            "option_type": ch.get("option_type"),
            "strike_price": ch.get("strike_price"),
            "timeframe": ch.get("timeframe") or ana.get("timeframe"),
            "return_pct": round(ret, 4) if ret is not None else None,
            "return_source": ret_src,
            "direction": _direction_label(ret),
            "price": number((q or {}).get("price")) or number(ch.get("last_observed_price")) or number(
                ((ana.get("closed_candle") or {}).get("ohlcv") or {}).get("close")
            ),
            "spread_pct": number((q or {}).get("spread_pct")),
            "structure": _structure_summary(ana),
            "analysis": ana,
            "quote": q,
        }

    # Include analyzed instruments even if no screen chart is currently attached (e.g., screen OFF)
    for inst, ana in analyses.items():
        if inst in profiles:
            continue
        q = quotes.get(inst)
        ret, ret_src = _instrument_return_pct(ana, q)
        itype = (
            "call_option" if inst.endswith("CE") or " CE" in inst
            else "put_option" if inst.endswith("PE") or " PE" in inst
            else "index" if "INDEX" in inst or inst in {"NIFTY", "BANKNIFTY", "FINNIFTY", "SENSEX"}
            else "futures" if inst.endswith("FUT") or " FUT" in inst
            else "equity"
        )
        profiles[inst] = {
            "instrument": inst,
            "chart_id": None,
            "spatial_location": None,
            "instrument_type": itype,
            "underlying": ana.get("underlying"),
            "option_type": "CE" if itype == "call_option" else "PE" if itype == "put_option" else None,
            "strike_price": None,
            "timeframe": ana.get("timeframe"),
            "return_pct": round(ret, 4) if ret is not None else None,
            "return_source": ret_src,
            "direction": _direction_label(ret),
            "price": number((q or {}).get("price")) or number(((ana.get("closed_candle") or {}).get("ohlcv") or {}).get("close")),
            "spread_pct": number((q or {}).get("spread_pct")),
            "structure": _structure_summary(ana),
            "analysis": ana,
            "quote": q,
        }

    items = list(profiles.values())
    pairs: list[dict[str, Any]] = []
    observations: list[str] = []

    indices = [p for p in items if p["instrument_type"] == "index"]
    calls = [p for p in items if p["instrument_type"] == "call_option"]
    puts = [p for p in items if p["instrument_type"] == "put_option"]
    futures = [p for p in items if p["instrument_type"] == "futures"]

    def _loc_prefix(p: dict[str, Any]) -> str:
        loc = p.get("spatial_location")
        return f"{loc} {p['instrument']}" if loc and loc != "main" else p["instrument"]

    # 1. Index vs Call / Put option comparisons
    for idx in indices:
        for opt in calls + puts:
            if opt.get("underlying") and idx.get("underlying") and opt["underlying"] != idx["underlying"]:
                continue
            r_idx, r_opt = idx["return_pct"], opt["return_pct"]
            d_idx, d_opt = idx["direction"], opt["direction"]
            is_call = opt["instrument_type"] == "call_option"
            alignment = "insufficient_price_change_data"
            premium_behavior = "unknown"
            divergence = False
            if r_idx is not None and r_opt is not None:
                if is_call:
                    if d_idx == d_opt and d_idx in {"up", "down"}:
                        alignment = "aligned"
                        premium_behavior = "expanding" if d_opt == "up" else "contracting"
                    elif d_idx == "up" and d_opt in {"flat", "down"}:
                        alignment = "diverging_call_lagging"
                        premium_behavior = "contracting_or_lagging"
                        divergence = True
                    elif d_idx == "down" and d_opt == "up":
                        alignment = "diverging_call_resilient"
                        premium_behavior = "expanding_against_spot"
                        divergence = True
                    else:
                        alignment = "neutral_or_flat"
                else:  # Put option moves inversely to index in standard directional parity
                    if (d_idx == "up" and d_opt == "down") or (d_idx == "down" and d_opt == "up"):
                        alignment = "inverse_aligned"
                        premium_behavior = "expanding" if d_opt == "up" else "contracting"
                    elif d_idx == "down" and d_opt in {"flat", "down"}:
                        alignment = "diverging_put_lagging"
                        premium_behavior = "contracting_or_iv_crush"
                        divergence = True
                    elif d_idx == "up" and d_opt == "up":
                        alignment = "diverging_put_expanding"
                        premium_behavior = "expanding_despite_spot_up"
                        divergence = True
                    else:
                        alignment = "neutral_or_flat"

            # Optional theoretical BSM delta check when option chain greeks/IV exist
            greeks_note = None
            chain_row = None
            for chain in option_chains.values():
                for c in chain.get("contracts", []):
                    if c.get("symbol") == opt["instrument"] or c.get("strike") == opt.get("strike_price") and c.get("type") == opt.get("option_type"):
                        chain_row = c
                        break
            if chain_row:
                iv = number(chain_row.get("iv"))
                delta = number(chain_row.get("delta"))
                theta = number(chain_row.get("theta"))
                spread_pct = number(chain_row.get("spread_pct")) or opt.get("spread_pct")
                parts = []
                if delta is not None:
                    parts.append(f"delta {delta:.2f}")
                if iv is not None:
                    parts.append(f"IV {iv:.1f}%")
                if theta is not None:
                    parts.append(f"theta {theta:.2f}")
                if spread_pct is not None:
                    parts.append(f"spread {spread_pct:.2f}%")
                if parts:
                    greeks_note = ", ".join(parts)

            pair = {
                "relationship": "index_vs_call" if is_call else "index_vs_put",
                "primary": idx["instrument"],
                "secondary": opt["instrument"],
                "primary_location": idx.get("spatial_location"),
                "secondary_location": opt.get("spatial_location"),
                "alignment": alignment,
                "divergence": divergence,
                "premium_behavior": premium_behavior,
                "primary_return_pct": r_idx,
                "secondary_return_pct": r_opt,
                "derivatives_context": greeks_note,
                "assumption": "Option premiums vary non-linearly with spot, IV, and theta decay; no fixed delta ratio is assumed.",
            }
            pairs.append(pair)

            if r_idx is not None and r_opt is not None:
                obs = (
                    f"{_loc_prefix(idx)} ({idx['structure']}, {r_idx:+.2f}%) while "
                    f"{_loc_prefix(opt)} is {premium_behavior.replace('_', ' ')} ({r_opt:+.2f}%)"
                )
                if greeks_note:
                    obs += f" [{greeks_note}]"
                observations.append(obs)

    # 2. Call vs Put relative strength on same underlying
    for ce in calls:
        for pe in puts:
            if ce.get("underlying") and pe.get("underlying") and ce["underlying"] != pe["underlying"]:
                continue
            r_ce, r_pe = ce["return_pct"], pe["return_pct"]
            rel = (r_ce - r_pe) if (r_ce is not None and r_pe is not None) else None
            pairs.append({
                "relationship": "call_vs_put",
                "primary": ce["instrument"],
                "secondary": pe["instrument"],
                "call_return_pct": r_ce,
                "put_return_pct": r_pe,
                "relative_strength_pct_pts": round(rel, 4) if rel is not None else None,
            })
            if rel is not None:
                stronger = _loc_prefix(ce) if rel > 0 else _loc_prefix(pe)
                weaker = _loc_prefix(pe) if rel > 0 else _loc_prefix(ce)
                observations.append(f"{stronger} shows relative strength over {weaker} ({abs(rel):.2f} pct pts spread).")

    # 3. Multiple indices comparison
    for i, a in enumerate(indices):
        for b in indices[i + 1 :]:
            ra, rb = a["return_pct"], b["return_pct"]
            aligned = (a["direction"] == b["direction"]) if a["direction"] != "unknown" and b["direction"] != "unknown" else None
            rel = (ra - rb) if ra is not None and rb is not None else None
            pairs.append({
                "relationship": "multi_index",
                "primary": a["instrument"],
                "secondary": b["instrument"],
                "aligned": aligned,
                "relative_strength_pct_pts": round(rel, 4) if rel is not None else None,
            })
            if ra is not None and rb is not None:
                leader = _loc_prefix(a) if ra >= rb else _loc_prefix(b)
                observations.append(
                    f"Between {_loc_prefix(a)} ({ra:+.2f}%) and {_loc_prefix(b)} ({rb:+.2f}%), {leader} is relatively stronger."
                )

    # 4. Spot vs Futures basis (reusing core.financial_derivatives.futures_basis when expiry known, else raw spread)
    for idx in indices:
        for fut in futures:
            p_spot, p_fut = idx.get("price"), fut.get("price")
            basis_pts = (p_fut - p_spot) if p_spot is not None and p_fut is not None else None
            basis_pct = (100.0 * basis_pts / p_spot) if basis_pts is not None and p_spot else None
            carry = None
            if p_spot and p_fut and fut.get("years_to_expiry"):
                try:
                    carry = futures_basis(p_spot, p_fut, fut["years_to_expiry"], 0.065)
                except ValueError:
                    carry = None
            pairs.append({
                "relationship": "spot_vs_futures",
                "primary": idx["instrument"],
                "secondary": fut["instrument"],
                "basis_points": round(basis_pts, 4) if basis_pts is not None else None,
                "basis_pct": round(basis_pct, 4) if basis_pct is not None else None,
                "carry_model": carry,
            })

    # 5. Multi-timeframe comparisons for same instrument
    by_inst_tf: dict[str, list[dict[str, Any]]] = {}
    for item in items:
        by_inst_tf.setdefault(item["instrument"], []).append(item)
    for inst, group in by_inst_tf.items():
        if len(group) >= 2:
            tfs = {g.get("timeframe") or f"chart_{i}": g["structure"] for i, g in enumerate(group)}
            pairs.append({"relationship": "multi_timeframe", "instrument": inst, "timeframes": tfs})

    # 6. Liquidity/spread check across all observed instruments
    wide_spreads = [p for p in items if p.get("spread_pct") is not None and p["spread_pct"] >= 0.75]
    for wp in wide_spreads:
        observations.append(f"Liquidity note: {_loc_prefix(wp)} displays wide bid-ask spread ({wp['spread_pct']:.2f}%).")

    return {
        "available": bool(pairs),
        "instruments_compared": [p["instrument"] for p in items],
        "pairs": pairs,
        "observations": observations[:10],
        "limitation": "Cross-chart observations reflect contemporaneous sampled evidence and do not imply causation or fixed option delta.",
    }
