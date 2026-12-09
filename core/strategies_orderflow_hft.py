"""Category H: Order Flow and HFT Research Strategies (H01–H16).

Strictly offline research, historical microstructure analysis, and isolated simulation.
Never connects to live execution venues and fails closed with DATA_REQUIRED when tick/L2 feeds are omitted.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from core.financial_microstructure import depth_snapshot, replay_depth, trade_flow
from core.quant_strategies_hft import (
    avellaneda_stoikov,
    epps_correlation_curve,
    glosten_milgrom_spread,
    lee_ready_classify,
    microstructure_liquidity_metrics,
    orderbook_imbalance_ofi,
    queueing_metrics,
    simulate_exchange_lob,
)
from core.strategy_engine import (
    build_signal,
    ctx_meta,
    data_required_signal,
    hypothetical_risk,
    parse_bars,
)


def _hft_limitations(provenance: str) -> list[str]:
    return [
        f"Observation provenance: {provenance}.",
        "Strictly offline research/simulation only; laptop simulations do NOT represent institutional colocation HFT performance.",
    ]


def evaluate(strategy_id: str, data: dict[str, Any], params: dict[str, Any] | None = None, context: dict[str, Any] | None = None) -> dict[str, Any]:
    """Evaluate Category H Order Flow / HFT Research strategy (H01–H16)."""
    sid = strategy_id.strip().upper()
    p = params or {}
    ctx = context or {}
    provenance = str(data.get("observation_provenance", ctx.get("data_source", "caller-supplied; verify exchange vs broker vs synthetic")))

    if sid == "H01":
        bids, asks = data.get("bids"), data.get("asks")
        if not bids or not asks:
            return data_required_signal(strategy_id="H01", missing_data=["bids ([[price, qty], ...])", "asks ([[price, qty], ...])"], reason="Order Book Imbalance requires L2 bid and ask depth levels.", context=ctx)
        snap = depth_snapshot(bids, asks, top=int(p.get("levels", 5)))
        decay = float(p.get("decay", 0.7))
        w_bid = sum((decay ** i) * row[1] for i, row in enumerate(snap["bids"]))
        w_ask = sum((decay ** i) * row[1] for i, row in enumerate(snap["asks"]))
        w_imb = (w_bid - w_ask) / max(w_bid + w_ask, 1e-12)
        th = float(p.get("imbalance_thresh", 0.3))
        d = "long" if w_imb >= th else "short" if w_imb <= -th else "neutral"
        return build_signal(
            strategy_id="H01", **ctx_meta(ctx), setup_state="CONFIRMED" if d != "neutral" else "NO_SETUP",
            observed_conditions=[f"Multi-level weighted imbalance={w_imb:+.3f}, displayed={snap['displayed_depth_imbalance']:+.3f}"],
            confirmation_status="confirmed" if d != "neutral" else "balanced_book", missing_conditions=[],
            directional_hypothesis=d, relevant_price_levels={"weighted_imbalance": w_imb, "top_of_book": snap["top"]},
            hypothetical_invalidation_level=None, hypothetical_risk_info={"spread": snap["top"]["spread"]},
            market_regime="l2_order_book", supporting_evidence=["Reuses financial_microstructure.depth_snapshot"],
            contradictory_evidence=["Displayed depth excludes hidden/iceberg orders and spoof cancellations"],
            known_limitations=_hft_limitations(provenance),
        )

    if sid == "H02":
        required = ("bid_price", "bid_size", "ask_price", "ask_size", "prev_bid_price", "prev_bid_size", "prev_ask_price", "prev_ask_size")
        if not all(k in data for k in required):
            return data_required_signal(strategy_id="H02", missing_data=list(required), reason="Order Flow Imbalance requires sequential top-of-book bid/ask quotes and sizes.", context=ctx)
        res = orderbook_imbalance_ofi(**{k: float(data[k]) for k in required})
        ofi = res["order_flow_imbalance"]
        d = "long" if ofi > 0 else "short" if ofi < 0 else "neutral"
        return build_signal(
            strategy_id="H02", **ctx_meta(ctx), setup_state="CONFIRMED" if d != "neutral" else "NO_SETUP",
            observed_conditions=[f"Cont-Kukanov-Stoikov OFI={ofi:+.2f}, microprice={res['microprice']:.4f}"],
            confirmation_status="confirmed" if d != "neutral" else "zero_ofi", missing_conditions=[],
            directional_hypothesis=d, relevant_price_levels=res, hypothetical_invalidation_level=None,
            hypothetical_risk_info={"spread": res["spread"]}, market_regime="event_ofi",
            supporting_evidence=["Reuses quant_strategies_hft.orderbook_imbalance_ofi"],
            contradictory_evidence=[], known_limitations=_hft_limitations(provenance),
        )

    if sid == "H03":
        trades, quotes = data.get("trades"), data.get("quotes")
        if not trades or not quotes:
            return data_required_signal(strategy_id="H03", missing_data=["trades ([utc_ms, px, qty, side?])", "quotes ([utc_ms, bid, ask])"], reason="CVD Divergence requires timestamped trades and quotes.", context=ctx)
        tf = trade_flow(trades, quotes)
        delta = tf["signed_volume_delta"] or 0.0
        pxs = [float(t[1]) for t in trades]
        mid = len(pxs) // 2
        price_up = pxs[-1] > pxs[0] if len(pxs) >= 2 else False
        # Compute cumulative delta series for divergence check
        signs = []
        for t in trades:
            s = t[3] if len(t) == 4 else None
            signs.append(float(t[2]) if s == "buy" else -float(t[2]) if s == "sell" else 0.0)
        cvd_first = sum(signs[:max(1, mid)])
        cvd_last = sum(signs)
        cvd_up = cvd_last > cvd_first
        divergent = (price_up and not cvd_up) or (not price_up and cvd_up)
        d = "short" if (price_up and not cvd_up) else "long" if (not price_up and cvd_up) else "neutral"
        return build_signal(
            strategy_id="H03", **ctx_meta(ctx), setup_state="CONFIRMED" if divergent else "DEVELOPING",
            observed_conditions=[f"CVD delta={delta:+.2f}, price_up={price_up}, cvd_up={cvd_up}, divergent={divergent}"],
            confirmation_status="confirmed" if divergent else "aligned_flow", missing_conditions=[],
            directional_hypothesis=d, relevant_price_levels={"trade_flow": tf, "cvd_total": cvd_last},
            hypothetical_invalidation_level=None, hypothetical_risk_info={"estimated_signs": tf["estimated_sign_count"], "observed_signs": tf["supplied_sign_count"]},
            market_regime="aggressor_flow", supporting_evidence=["Reuses financial_microstructure.trade_flow"],
            contradictory_evidence=["Quote-rule inferred signs are estimates when exchange aggressor flag is absent"],
            known_limitations=_hft_limitations(provenance),
        )

    if sid == "H04":
        fp = data.get("footprint_levels")
        if not isinstance(fp, list) or len(fp) < 2:
            return data_required_signal(strategy_id="H04", missing_data=["footprint_levels ([{price, bid_vol, ask_vol}, ...])"], reason="Footprint Imbalance requires bid-ask volume at price levels.", context=ctx)
        ratio_th = float(p.get("imbalance_ratio", 3.0))
        min_stack = int(p.get("min_stack", 3))
        rows = sorted(fp, key=lambda r: float(r["price"]))
        buy_imb, sell_imb = [], []
        for i in range(len(rows)):
            bv = float(rows[i]["bid_vol"])
            av = float(rows[i]["ask_vol"])
            # Diagonal imbalance: ask_vol[i] vs bid_vol[i-1], bid_vol[i] vs ask_vol[i+1]
            if i > 0 and av >= ratio_th * max(float(rows[i - 1]["bid_vol"]), 1e-9):
                buy_imb.append(float(rows[i]["price"]))
            if i + 1 < len(rows) and bv >= ratio_th * max(float(rows[i + 1]["ask_vol"]), 1e-9):
                sell_imb.append(float(rows[i]["price"]))
        d = "long" if len(buy_imb) >= min_stack else "short" if len(sell_imb) >= min_stack else "neutral"
        return build_signal(
            strategy_id="H04", **ctx_meta(ctx), setup_state="CONFIRMED" if d != "neutral" else "NO_SETUP",
            observed_conditions=[f"Diagonal footprint imbalances: buy={len(buy_imb)}, sell={len(sell_imb)} (stack_req={min_stack})"],
            confirmation_status="confirmed" if d != "neutral" else "no_stack", missing_conditions=[],
            directional_hypothesis=d, relevant_price_levels={"buy_imbalance_prices": buy_imb, "sell_imbalance_prices": sell_imb},
            hypothetical_invalidation_level=None, hypothetical_risk_info={"imbalance_ratio": ratio_th},
            market_regime="footprint_imbalance", supporting_evidence=["Diagonal bid-ask volume imbalance clusters"],
            contradictory_evidence=[], known_limitations=_hft_limitations(provenance),
        )

    if sid in ("H05", "H06"):
        if not data.get("bars") or not data.get("volume_deltas"):
            return data_required_signal(strategy_id=sid, missing_data=["bars", "volume_deltas (matched signed aggressor delta)"], reason=f"{sid} requires OHLCV bars and matched signed volume_deltas.", context=ctx)
        bars = parse_bars(data["bars"])
        deltas = np.asarray([float(x) for x in data["volume_deltas"]], dtype=float)
        if len(deltas) != len(bars):
            raise ValueError("volume_deltas must match bars length.")
        atr = float(np.mean(bars.highs - bars.lows))
        body = float(abs(bars.closes[-1] - bars.opens[-1]))
        vol_avg = float(np.mean(bars.volumes[:-1])) if len(bars) > 1 else float(bars.volumes[-1])
        rel_vol = float(bars.volumes[-1]) / max(vol_avg, 1e-9)
        if sid == "H05":
            # Absorption: large aggressive delta & volume with compressed price body
            absorbed = rel_vol >= float(p.get("min_vol_ratio", 1.5)) and body <= float(p.get("max_body_atr", 0.4)) * atr
            d = "long" if (absorbed and deltas[-1] < 0) else "short" if (absorbed and deltas[-1] > 0) else "neutral"
            obs = f"Absorption: rel_vol={rel_vol:.2f}, body/atr={body/max(atr,1e-9):.2f}, delta={deltas[-1]:+.0f}"
        else:
            # Exhaustion: price extends to new local extreme while |delta| contracts
            ext_hi = bars.highs[-1] >= np.max(bars.highs[-min(6, len(bars)):])
            ext_lo = bars.lows[-1] <= np.min(bars.lows[-min(6, len(bars)):])
            prev_abs = float(np.mean(np.abs(deltas[-min(5, len(deltas)):-1]))) if len(deltas) > 2 else abs(deltas[-1])
            declining = abs(deltas[-1]) < 0.6 * max(prev_abs, 1e-9)
            d = "short" if (ext_hi and declining) else "long" if (ext_lo and declining) else "neutral"
            obs = f"Exhaustion check: extreme_hi={ext_hi}, extreme_lo={ext_lo}, delta={deltas[-1]:+.0f} vs avg_abs={prev_abs:.0f}"
        return build_signal(
            strategy_id=sid, **ctx_meta(ctx, bars), setup_state="CONFIRMED" if d != "neutral" else "NO_SETUP",
            observed_conditions=[obs], confirmation_status="confirmed" if d != "neutral" else "no_setup", missing_conditions=[],
            directional_hypothesis=d, relevant_price_levels={"close": float(bars.closes[-1]), "latest_delta": float(deltas[-1])},
            hypothetical_invalidation_level=None, hypothetical_risk_info={"rel_vol": rel_vol},
            market_regime="order_flow", supporting_evidence=["Price vs aggressive delta divergence"],
            contradictory_evidence=[], known_limitations=_hft_limitations(provenance),
        )

    if sid == "H07":
        if not all(k in data for k in ("bids", "asks", "snapshot_sequence", "events")):
            return data_required_signal(strategy_id="H07", missing_data=["bids", "asks", "snapshot_sequence", "events"], reason="Liquidity Migration requires contiguous L2 snapshot and update events.", context=ctx)
        rep = replay_depth(data["bids"], data["asks"], data["snapshot_sequence"], data["events"])
        imb = rep["book"]["displayed_depth_imbalance"]
        d = "long" if imb > 0.2 else "short" if imb < -0.2 else "neutral"
        return build_signal(
            strategy_id="H07", **ctx_meta(ctx), setup_state="CONFIRMED" if d != "neutral" else "DEVELOPING",
            observed_conditions=[f"Replayed {rep['updates']} L2 updates; final displayed imbalance={imb:+.3f}"],
            confirmation_status="confirmed" if d != "neutral" else "balanced", missing_conditions=[],
            directional_hypothesis=d, relevant_price_levels=rep["book"], hypothetical_invalidation_level=None,
            hypothetical_risk_info={"updates": rep["updates"]}, market_regime="l2_migration",
            supporting_evidence=["Reuses financial_microstructure.replay_depth"], contradictory_evidence=[],
            known_limitations=_hft_limitations(provenance),
        )

    if sid in ("H08", "H09"):
        if not data.get("bars"):
            return data_required_signal(strategy_id=sid, missing_data=["bars"], reason=f"{sid} requires OHLCV bars (or price-level volume profile).", context=ctx)
        bars = parse_bars(data["bars"])
        # Build Volume Profile (using explicit profile if supplied, else OHLCV typical-price proxy)
        if isinstance(data.get("volume_profile"), dict) and data["volume_profile"]:
            prof = {float(k): float(v) for k, v in data["volume_profile"].items()}
            prov_note = provenance
        else:
            bins = np.linspace(float(np.min(bars.lows)), float(np.max(bars.highs)), 21)
            prof = {}
            typ = (bars.highs + bars.lows + bars.closes) / 3.0
            for px, vol in zip(typ[:-1], bars.volumes[:-1]):
                b_idx = min(int(np.searchsorted(bins, px)), len(bins) - 2)
                lvl = round(0.5 * (bins[b_idx] + bins[b_idx + 1]), 6)
                prof[lvl] = prof.get(lvl, 0.0) + float(vol)
            prov_note = "estimated_quantity (OHLCV typical-price volume profile proxy)"
        poc = max(prof, key=prof.get)
        tot_vol = sum(prof.values()) or 1.0
        sorted_lvls = sorted(prof.items(), key=lambda x: -x[1])
        va_lvls, acc = [], 0.0
        for lvl, v in sorted_lvls:
            va_lvls.append(lvl)
            acc += v
            if acc / tot_vol >= float(p.get("value_area_pct", 0.70)):
                break
        vah, val = max(va_lvls), min(va_lvls)
        c, prev_c = float(bars.closes[-1]), float(bars.closes[-2])
        if sid == "H08":
            d = "long" if c < val and c > float(bars.opens[-1]) else "short" if c > vah and c < float(bars.opens[-1]) else "neutral"
            state = "CONFIRMED" if d != "neutral" else "DEVELOPING"
        else:
            # H09 Auction Failure: prior bar outside VA, current close back inside VA
            fail_hi = prev_c > vah and c <= vah
            fail_lo = prev_c < val and c >= val
            d = "short" if fail_hi else "long" if fail_lo else "neutral"
            state = "CONFIRMED" if d != "neutral" else "NO_SETUP"
        inv = float(bars.lows[-1]) if d == "long" else float(bars.highs[-1]) if d == "short" else None
        return build_signal(
            strategy_id=sid, **ctx_meta(ctx, bars), setup_state=state,
            observed_conditions=[f"Volume Profile POC={poc:.4f}, VA=[{val:.4f}, {vah:.4f}], close={c:.4f}"],
            confirmation_status="confirmed" if state == "CONFIRMED" else state.lower(), missing_conditions=[],
            directional_hypothesis=d, relevant_price_levels={"poc": poc, "vah": vah, "val": val, "entry_ref": c},
            hypothetical_invalidation_level=inv, hypothetical_risk_info=hypothetical_risk(c, inv, d) if state == "CONFIRMED" else {},
            market_regime="auction_market_profile", supporting_evidence=["Value Area equilibrium analysis"],
            contradictory_evidence=[], known_limitations=_hft_limitations(prov_note),
        )

    if sid == "H10":
        if not all(k in data for k in ("bid_price", "bid_size", "ask_price", "ask_size")):
            return data_required_signal(strategy_id="H10", missing_data=["bid_price", "bid_size", "ask_price", "ask_size"], reason="Microprice Prediction requires L1 bid/ask prices and quantities.", context=ctx)
        res = orderbook_imbalance_ofi(float(data["bid_price"]), float(data["bid_size"]), float(data["ask_price"]), float(data["ask_size"]))
        diff_bps = (res["microprice"] - res["mid_price"]) / res["mid_price"] * 10_000.0
        th = float(p.get("threshold_bps", 0.5))
        d = "long" if diff_bps >= th else "short" if diff_bps <= -th else "neutral"
        return build_signal(
            strategy_id="H10", **ctx_meta(ctx), setup_state="CONFIRMED" if d != "neutral" else "NO_SETUP",
            observed_conditions=[f"Microprice={res['microprice']:.5f} vs mid={res['mid_price']:.5f} ({diff_bps:+.2f} bps)"],
            confirmation_status="confirmed" if d != "neutral" else "below_threshold", missing_conditions=[],
            directional_hypothesis=d, relevant_price_levels={**res, "microprice_edge_bps": diff_bps},
            hypothetical_invalidation_level=None, hypothetical_risk_info={"spread": res["spread"]},
            market_regime="microprice", supporting_evidence=["Reuses orderbook_imbalance_ofi"],
            contradictory_evidence=[], known_limitations=_hft_limitations(provenance),
        )

    if sid == "H11":
        if not all(k in data for k in ("bid_size", "ask_size", "arrival_rate", "service_rate")):
            return data_required_signal(strategy_id="H11", missing_data=["bid_size", "ask_size", "arrival_rate", "service_rate"], reason="Queue Imbalance requires queue sizes and arrival/service rates.", context=ctx)
        bs, asz = float(data["bid_size"]), float(data["ask_size"])
        imb = (bs - asz) / max(bs + asz, 1e-12)
        qm = queueing_metrics(float(data["arrival_rate"]), float(data["service_rate"]), int(p.get("servers", 1)))
        th = float(p.get("imbalance_thresh", 0.4))
        d = "long" if imb >= th else "short" if imb <= -th else "neutral"
        return build_signal(
            strategy_id="H11", **ctx_meta(ctx), setup_state="CONFIRMED" if d != "neutral" else "NO_SETUP",
            observed_conditions=[f"Queue imbalance={imb:+.3f}, utilization={qm['utilization']:.3f}, stable={qm['stable']}"],
            confirmation_status="confirmed" if d != "neutral" else "balanced", missing_conditions=[],
            directional_hypothesis=d, relevant_price_levels={"queue_imbalance": imb, "queue_metrics": qm},
            hypothetical_invalidation_level=None, hypothetical_risk_info={"expected_wait_time": qm.get("expected_wait_time")},
            market_regime="lob_queue", supporting_evidence=["Reuses quant_strategies_hft.queueing_metrics"],
            contradictory_evidence=[], known_limitations=_hft_limitations(provenance),
        )

    if sid == "H12":
        orders = data.get("orders")
        if not isinstance(orders, list):
            return data_required_signal(strategy_id="H12", missing_data=["orders (for isolated offline LOB simulation)"], reason="Market Making Simulation requires simulated order sequence.", context=ctx)
        lob = simulate_exchange_lob(orders, initial_bids=data.get("initial_bids"), initial_asks=data.get("initial_asks"))
        gm = glosten_milgrom_spread(float(p.get("prior_high_prob", 0.5)), float(p.get("informed_frac", 0.25)), float(p.get("value_high", 101.0)), float(p.get("value_low", 99.0)))
        return build_signal(
            strategy_id="H12", **ctx_meta(ctx), setup_state="CONFIRMED",
            observed_conditions=[f"Isolated LOB matched {lob['trade_count']} trades; GM adverse-selection spread={gm['initial']['spread']:.4f}"],
            confirmation_status="simulation_only", missing_conditions=[], directional_hypothesis="neutral",
            relevant_price_levels={"lob_simulation": lob, "glosten_milgrom": gm["initial"]},
            hypothetical_invalidation_level=None, hypothetical_risk_info={"status": "simulation_only"},
            market_regime="offline_lob_simulation", supporting_evidence=["Reuses simulate_exchange_lob and glosten_milgrom_spread"],
            contradictory_evidence=[], known_limitations=_hft_limitations("simulated_result"),
        )

    if sid == "H13":
        mid = data.get("mid_price")
        vol = data.get("volatility")
        if mid is None or vol is None:
            return data_required_signal(strategy_id="H13", missing_data=["mid_price", "volatility"], reason="Avellaneda-Stoikov quoting requires mid_price and volatility.", context=ctx)
        res = avellaneda_stoikov(
            mid_price=float(mid),
            inventory=float(data.get("inventory", 0.0)),
            risk_aversion=float(p.get("risk_aversion", 0.1)),
            volatility=float(vol),
            time_remaining=float(data.get("time_remaining", 1.0)),
            order_intensity_k=float(p.get("order_intensity_k", 1.5)),
        )
        return build_signal(
            strategy_id="H13", **ctx_meta(ctx), setup_state="CONFIRMED",
            observed_conditions=[f"A-S reservation={res['reservation_price']:.4f}, bid={res['bid_quote']:.4f}, ask={res['ask_quote']:.4f}"],
            confirmation_status="simulation_only", missing_conditions=[], directional_hypothesis="neutral",
            relevant_price_levels=res, hypothetical_invalidation_level=None,
            hypothetical_risk_info={"optimal_spread": res["optimal_spread"]},
            market_regime="inventory_market_making", supporting_evidence=["Reuses quant_strategies_hft.avellaneda_stoikov"],
            contradictory_evidence=[], known_limitations=_hft_limitations("simulated_result"),
        )

    if sid == "H14":
        if not all(k in data for k in ("times1", "values1", "times2", "values2")):
            return data_required_signal(strategy_id="H14", missing_data=["times1", "values1", "times2", "values2"], reason="Short-Horizon Stat Arb requires two asynchronous tick series.", context=ctx)
        hy = microstructure_liquidity_metrics("hayashi_yoshida", times1=data["times1"], values1=data["values1"], times2=data["times2"], values2=data["values2"])
        epps = epps_correlation_curve(data["times1"], data["values1"], data["times2"], data["values2"], p.get("sampling_intervals", [1.0, 5.0, 15.0]))
        return build_signal(
            strategy_id="H14", **ctx_meta(ctx), setup_state="CONFIRMED",
            observed_conditions=[f"Hayashi-Yoshida corr={hy['hy_correlation']:+.3f}; Epps curve evaluated at {len(epps['curve'])} horizons"],
            confirmation_status="confirmed", missing_conditions=[], directional_hypothesis="neutral",
            relevant_price_levels={"hayashi_yoshida": hy, "epps_curve": epps}, hypothetical_invalidation_level=None,
            hypothetical_risk_info={"latency_ms_assumed": float(p.get("latency_ms", 10.0)), "fee_bps": float(p.get("fee_bps", 1.0))},
            market_regime="tick_lead_lag", supporting_evidence=["Reuses hayashi_yoshida and epps_correlation_curve"],
            contradictory_evidence=["Microsecond latency and exchange fees constrain live capacity"], known_limitations=_hft_limitations(provenance),
        )

    if sid == "H15":
        qa, qb = data.get("venue_a_quote"), data.get("venue_b_quote")
        if not isinstance(qa, dict) or not isinstance(qb, dict) or "bid" not in qa or "ask" not in qa or "bid" not in qb or "ask" not in qb:
            return data_required_signal(strategy_id="H15", missing_data=["venue_a_quote {bid,ask}", "venue_b_quote {bid,ask}"], reason="Cross-Venue Relative Value requires synchronized quotes from two venues.", context=ctx)
        fee_a = float(p.get("fee_a_bps", 1.0)) / 10_000.0
        fee_b = float(p.get("fee_b_bps", 1.0)) / 10_000.0
        fx = float(data.get("fx_rate", 1.0))
        edge_ab = (float(qb["bid"]) * fx * (1.0 - fee_b)) - (float(qa["ask"]) * (1.0 + fee_a))
        edge_ba = (float(qa["bid"]) * (1.0 - fee_a)) - (float(qb["ask"]) * fx * (1.0 + fee_b))
        best = max(edge_ab, edge_ba)
        return build_signal(
            strategy_id="H15", **ctx_meta(ctx), setup_state="CONFIRMED" if best > 0 else "NO_SETUP",
            observed_conditions=[f"Net cross-venue discrepancy: A->B={edge_ab:+.5f}, B->A={edge_ba:+.5f}"],
            confirmation_status="confirmed" if best > 0 else "no_discrepancy_after_fees", missing_conditions=[],
            directional_hypothesis="neutral", relevant_price_levels={"edge_ab": edge_ab, "edge_ba": edge_ba},
            hypothetical_invalidation_level=None, hypothetical_risk_info={"latency_warning": "Asynchronous timestamps invalidate cross-venue parity"},
            market_regime="cross_venue_rv", supporting_evidence=["Fee- & FX-adjusted cross-venue check"],
            contradictory_evidence=[], known_limitations=_hft_limitations(provenance),
        )

    if sid == "H16":
        trades, quotes = data.get("trades"), data.get("quotes")
        if not trades or not quotes:
            return data_required_signal(strategy_id="H16", missing_data=["trades", "quotes"], reason="Adverse Selection Modelling requires timestamped trades and quotes.", context=ctx)
        tf = trade_flow(trades, quotes, horizon_ms=int(p.get("horizon_ms", 5000)))
        lr = lee_ready_classify([t[1] for t in trades], [q[1] for q in quotes[:len(trades)]], [q[2] for q in quotes[:len(trades)]]) if len(quotes) >= len(trades) else None
        eff = tf["effective_spread"]
        real = tf["retrospective_realized_spread"]
        adv_comp = (eff - real) if eff is not None and real is not None else None
        return build_signal(
            strategy_id="H16", **ctx_meta(ctx), setup_state="CONFIRMED",
            observed_conditions=[f"Effective spread={eff}, realized spread={real}, adverse_selection_component={adv_comp}"],
            confirmation_status="confirmed", missing_conditions=[], directional_hypothesis="neutral",
            relevant_price_levels={"trade_flow": tf, "adverse_selection_spread": adv_comp, "lee_ready_summary": lr},
            hypothetical_invalidation_level=None, hypothetical_risk_info={"adverse_selection_positive": (adv_comp or 0.0) > 0},
            market_regime="adverse_selection_audit", supporting_evidence=["Reuses trade_flow and lee_ready_classify"],
            contradictory_evidence=[], known_limitations=_hft_limitations(provenance),
        )

    raise ValueError(f"Unknown Category H strategy ID: {strategy_id}")


def generate_signals(strategy_id: str, data: dict[str, Any], params: dict[str, Any] | None = None) -> list[int]:
    """Generate causal bar-by-bar signals for bar-supported Category H strategies (H08, H09)."""
    sid = strategy_id.strip().upper()
    if sid not in ("H08", "H09"):
        raise ValueError(f"Strategy {sid} requires tick/L2/footprint simulation; evaluate() supported.")
    bars = parse_bars(data.get("bars"))
    n = len(bars)
    signals = [0] * n
    warmup = min(10, max(2, n - 2))
    for idx in range(warmup, n):
        sub = {"bars": bars.raw_rows[: idx + 1]}
        res = evaluate(sid, sub, params)
        if res["setup_state"] == "CONFIRMED":
            signals[idx] = 1 if res["directional_hypothesis"] == "long" else -1 if res["directional_hypothesis"] == "short" else 0
    return signals
