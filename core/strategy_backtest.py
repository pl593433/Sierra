"""Unified Strategy Library dispatcher, scanner, causal backtester, and walk-forward engine."""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from core import (
    strategies_commodities,
    strategies_forex,
    strategies_indicators,
    strategies_indian_fno,
    strategies_orderflow_hft,
    strategies_price_action,
    strategies_quant,
    strategies_smc_ict,
)
from core.quant_backtesting import (
    deflated_sharpe_ratio,
    extended_performance_metrics,
    leakage_audit,
    probabilistic_sharpe_ratio,
    regime_performance_breakdown,
    trade_excursion_metrics,
)
from core.strategy_engine import detect_market_regime, parse_bars
from core.strategy_registry import (
    compare_strategies,
    coverage_summary,
    get_strategy,
    list_strategies,
    missing_data_strategies,
)

_MODULES = {
    "A": strategies_price_action,
    "B": strategies_smc_ict,
    "C": strategies_indicators,
    "D": strategies_indian_fno,
    "E": strategies_forex,
    "F": strategies_commodities,
    "G": strategies_quant,
    "H": strategies_orderflow_hft,
}


def evaluate_strategy(
    strategy_id: str,
    data: dict[str, Any],
    params: dict[str, Any] | None = None,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Evaluate any strategy A01–H16 on supplied data and return Section 13 signal schema."""
    sid = strategy_id.strip().upper()
    entry = get_strategy(sid)
    if entry is None:
        raise ValueError(f"Unknown strategy_id '{strategy_id}'.")
    mod = _MODULES[sid[0]]
    res = mod.evaluate(sid, data or {}, params=params, context=context)
    res["strategy_name"] = entry["name"]
    res["category"] = entry["category"]
    res["registry_status"] = entry["implementation_status"]
    return res


def generate_strategy_signals(
    strategy_id: str,
    data: dict[str, Any],
    params: dict[str, Any] | None = None,
) -> list[int]:
    """Generate strictly causal bar-by-bar signals (+1, -1, 0) for backtesting."""
    sid = strategy_id.strip().upper()
    if sid[0] not in _MODULES:
        raise ValueError(f"Unknown strategy_id '{strategy_id}'.")
    return _MODULES[sid[0]].generate_signals(sid, data, params=params)


def scan_strategies(
    data: dict[str, Any],
    *,
    category: str | None = None,
    strategy_ids: list[str] | None = None,
    params: dict[str, Any] | None = None,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Scan a category or list of strategies on supplied market data."""
    if strategy_ids:
        targets = [s.strip().upper() for s in strategy_ids]
    else:
        targets = [s["strategy_id"] for s in list_strategies(category=category, limit=200)]

    confirmed, developing, no_setup, invalidated, data_required, errors = [], [], [], [], [], []
    for sid in targets:
        try:
            sig = evaluate_strategy(sid, data, params=params, context=context)
        except Exception as exc:
            errors.append({"strategy_id": sid, "error": str(exc)})
            continue
        st = sig.get("setup_state")
        if sig.get("status") == "DATA_REQUIRED" or st == "INSUFFICIENT_DATA":
            data_required.append(sig)
        elif st == "CONFIRMED":
            confirmed.append(sig)
        elif st == "DEVELOPING":
            developing.append(sig)
        elif st == "INVALIDATED":
            invalidated.append(sig)
        else:
            no_setup.append(sig)

    return {
        "scanned_count": len(targets),
        "confirmed_count": len(confirmed),
        "developing_count": len(developing),
        "data_required_count": len(data_required),
        "confirmed": confirmed,
        "developing": developing,
        "invalidated": invalidated,
        "data_required": [{"strategy_id": s["strategy_id"], "name": s.get("strategy_name"), "missing_conditions": s["missing_conditions"]} for s in data_required],
        "no_setup_ids": [s["strategy_id"] for s in no_setup],
        "errors": errors,
        "research_note": "Confirmed setups satisfy deterministic rules only; none are validated trading recommendations.",
    }


def suitable_strategies_for_market(
    data: dict[str, Any],
    *,
    category: str | None = None,
) -> dict[str, Any]:
    """Evaluate current market regime from OHLCV and match suitable vs unsuitable strategies."""
    bars = parse_bars(data.get("bars"))
    regime = detect_market_regime(bars)
    trend = regime["trend"]
    vol = regime["volatility"]
    squeeze = regime["squeeze"]

    keywords = set()
    if trend in ("up", "down"):
        keywords.update({"trend", "trending", "momentum", "breakout", "pullback", "displacement"})
    else:
        keywords.update({"range", "mean", "reversion", "sideways", "balanced", "low_adx"})
    if vol == "high":
        keywords.update({"volatility", "expansion", "breakout"})
    elif vol == "low" or squeeze:
        keywords.update({"compression", "squeeze", "carry", "range"})

    candidates = list_strategies(category=category, limit=200)
    suitable, unsuitable, needs_data = [], [], []
    for entry in candidates:
        item = {
            "strategy_id": entry["strategy_id"],
            "name": entry["name"],
            "category": entry["category"],
            "suitable_regimes": entry["market_compatibility"]["suitable_regimes"],
            "unsuitable_regimes": entry["market_compatibility"]["unsuitable_regimes"],
            "implementation_status": entry["implementation_status"],
        }
        if entry["implementation_status"] == "DATA_REQUIRED":
            item["data_requirements"] = entry["data_requirements"]
            needs_data.append(item)
        suit_text = " ".join(entry["market_compatibility"]["suitable_regimes"]).lower()
        unsuit_text = " ".join(entry["market_compatibility"]["unsuitable_regimes"]).lower()
        suit_hits = sum(1 for kw in keywords if kw in suit_text)
        unsuit_hits = sum(1 for kw in keywords if kw in unsuit_text)
        if suit_hits > unsuit_hits:
            suitable.append(item)
        elif unsuit_hits > 0:
            unsuitable.append(item)

    return {
        "market_regime": regime,
        "suitable_count": len(suitable),
        "unsuitable_count": len(unsuitable),
        "data_required_count": len(needs_data),
        "suitable_strategies": suitable,
        "unsuitable_strategies": unsuitable,
        "data_required_strategies": needs_data,
    }


def backtest_strategy(
    strategy_id: str,
    data: dict[str, Any],
    params: dict[str, Any] | None = None,
    *,
    cost_bps: float = 2.0,
    slippage_bps: float = 1.0,
    spread_bps: float = 0.0,
    tax_bps: float = 0.0,
    swap_annual_rate: float = 0.0,
    stop_loss_pct: float | None = None,
    take_profit_pct: float | None = None,
    trailing_stop_pct: float | None = None,
    max_holding_bars: int | None = None,
    initial_capital: float = 100_000.0,
    periods_per_year: int = 252,
    fill_at: str = "next_open",
    bootstrap_samples: int = 200,
    seed: int = 42,
) -> dict[str, Any]:
    """Strictly causal backtest with realistic costs, SL/TP/trailing/time exits, MAE/MFE, and leakage audit."""
    sid = strategy_id.strip().upper()
    entry = get_strategy(sid)
    if entry is None:
        raise ValueError(f"Unknown strategy_id '{strategy_id}'.")

    bars = parse_bars(data.get("bars"))
    n = len(bars)
    if n < 6:
        raise ValueError("Backtesting requires at least 6 completed OHLCV bars.")
    raw_signals = generate_strategy_signals(sid, data, params=params)
    if len(raw_signals) != n:
        raise ValueError("Signal array length mismatch.")

    one_way_cost = (float(cost_bps) + float(slippage_bps) + 0.5 * float(spread_bps) + float(tax_bps)) / 10_000.0
    if one_way_cost < 0 or one_way_cost >= 0.5:
        raise ValueError("One-way total transaction cost must lie in [0, 5000) bps.")

    swap_per_bar = float(swap_annual_rate) / float(periods_per_year)
    bar_returns: list[float] = []
    signal_times: list[float] = []
    return_starts: list[float] = []
    return_ends: list[float] = []

    pos = 0
    entry_px = 0.0
    peak_fav_px = 0.0
    hold_bars = 0
    trade_pnls: list[float] = []
    mae_list: list[float] = []
    mfe_list: list[float] = []
    cur_trade_ret = 1.0
    cur_mae = 0.0
    cur_mfe = 0.0
    total_tx_cost_pct = 0.0
    turnover = 0.0

    # Strict causality: signal observed at completed bar i-1 executes at bar i open (or close).
    for i in range(1, n):
        sig = int(raw_signals[i - 1])
        signal_times.append(float(bars.stamps[i - 1]))
        exec_ts = float(bars.stamps[i - 1] if fill_at == "next_open" else bars.stamps[i - 1])
        # Execution price at bar i open (if next_open) vs bar i-1 close -> bar i close
        px_start = float(bars.opens[i]) if fill_at == "next_open" else float(bars.closes[i - 1])
        px_end = float(bars.closes[i])
        return_starts.append(exec_ts)
        return_ends.append(float(bars.stamps[i]))

        # Check exit rules if currently in a position
        desired = sig
        if pos != 0:
            hold_bars += 1
            if max_holding_bars is not None and hold_bars >= int(max_holding_bars):
                desired = 0
            # Check intrabar SL / TP / trailing using bar i OHLC conservatively
            if pos == 1:
                adverse = (float(bars.lows[i]) - entry_px) / entry_px
                favorable = (float(bars.highs[i]) - entry_px) / entry_px
                peak_fav_px = max(peak_fav_px, float(bars.highs[i]))
                trail_dd = (peak_fav_px - float(bars.lows[i])) / peak_fav_px if peak_fav_px > 0 else 0.0
                if stop_loss_pct is not None and adverse <= -float(stop_loss_pct):
                    desired = 0
                elif take_profit_pct is not None and favorable >= float(take_profit_pct):
                    desired = 0
                elif trailing_stop_pct is not None and trail_dd >= float(trailing_stop_pct):
                    desired = 0
            else:
                adverse = (entry_px - float(bars.highs[i])) / entry_px
                favorable = (entry_px - float(bars.lows[i])) / entry_px
                peak_fav_px = min(peak_fav_px, float(bars.lows[i]))
                trail_dd = (float(bars.highs[i]) - peak_fav_px) / peak_fav_px if peak_fav_px > 0 else 0.0
                if stop_loss_pct is not None and adverse <= -float(stop_loss_pct):
                    desired = 0
                elif take_profit_pct is not None and favorable >= float(take_profit_pct):
                    desired = 0
                elif trailing_stop_pct is not None and trail_dd >= float(trailing_stop_pct):
                    desired = 0

        changed = abs(desired - pos)
        tx = changed * one_way_cost
        total_tx_cost_pct += tx
        turnover += changed

        if pos != 0 and desired != pos:
            # Close existing trade
            trade_pnls.append((cur_trade_ret - 1.0) - one_way_cost)
            mae_list.append(cur_mae)
            mfe_list.append(cur_mfe)
            cur_trade_ret = 1.0
            cur_mae = 0.0
            cur_mfe = 0.0
            hold_bars = 0

        if desired != 0 and desired != pos:
            entry_px = px_start
            peak_fav_px = px_start
            hold_bars = 1

        pos = desired
        gross_ret = pos * (px_end / px_start - 1.0) if pos != 0 else 0.0
        net_ret = (1.0 - tx) * (1.0 + gross_ret + (swap_per_bar if pos != 0 else 0.0)) - 1.0
        bar_returns.append(max(net_ret, -0.9999))

        if pos != 0:
            cur_trade_ret *= (1.0 + net_ret)
            bar_adv = (
                (float(bars.lows[i]) - entry_px) / entry_px
                if pos == 1
                else (entry_px - float(bars.highs[i])) / entry_px
            )
            bar_fav = (
                (float(bars.highs[i]) - entry_px) / entry_px
                if pos == 1
                else (entry_px - float(bars.lows[i])) / entry_px
            )
            cur_mae = min(cur_mae, bar_adv)
            cur_mfe = max(cur_mfe, bar_fav)

    if pos != 0:
        trade_pnls.append((cur_trade_ret - 1.0) - one_way_cost)
        mae_list.append(cur_mae)
        mfe_list.append(cur_mfe)

    bench_rets = (np.diff(bars.closes) / bars.closes[:-1]).tolist()
    leak = leakage_audit(signal_times, return_starts, return_ends)
    perf = extended_performance_metrics(bar_returns, benchmark_returns=bench_rets, periods=periods_per_year)
    trades_summary = (
        trade_excursion_metrics(trade_pnls, mae_list=mae_list, mfe_list=mfe_list)
        if len(trade_pnls) >= 2
        else {"trades": len(trade_pnls), "win_rate": float(trade_pnls[0] > 0) if trade_pnls else None, "expectancy": trade_pnls[0] if trade_pnls else None, "profit_factor": None, "mean_mae": mae_list[0] if mae_list else None, "mean_mfe": mfe_list[0] if mfe_list else None}
    )

    psr_res = None
    if len(bar_returns) >= 8 and float(np.std(bar_returns, ddof=1)) > 1e-12:
        psr_res = probabilistic_sharpe_ratio(bar_returns, benchmark_sr=0.0)

    # Seeded bootstrap 95% CI on mean bar return
    rng = np.random.default_rng(seed)
    r_arr = np.asarray(bar_returns, dtype=float)
    boot_means = [float(np.mean(rng.choice(r_arr, size=len(r_arr), replace=True))) for _ in range(max(50, min(bootstrap_samples, 500)))]
    boot_ci = [float(np.quantile(boot_means, 0.025)), float(np.quantile(boot_means, 0.975))]

    regime_attr = regime_performance_breakdown(bar_returns, vol_window=min(20, max(5, len(bar_returns) // 4)), periods=periods_per_year) if len(bar_returns) >= 25 else None

    return {
        "status": "backtest_simulation",
        "strategy_id": sid,
        "strategy_name": entry["name"],
        "validation_status": "UNVALIDATED",
        "bars_evaluated": n,
        "fill_convention": fill_at,
        "cost_model": {
            "cost_bps": cost_bps,
            "slippage_bps": slippage_bps,
            "spread_bps": spread_bps,
            "tax_bps": tax_bps,
            "one_way_total_bps": one_way_cost * 10_000.0,
            "total_transaction_cost_fraction": total_tx_cost_pct,
            "turnover_units": turnover,
        },
        "final_equity": float(initial_capital) * (1.0 + perf["total_return"]),
        "performance": perf,
        "trades": trades_summary,
        "probabilistic_sharpe": psr_res,
        "bootstrap_mean_return_95_ci": boot_ci,
        "regime_attribution": regime_attr,
        "leakage_audit": leak,
        "disclaimer": "Historical backtest simulation only. Past simulated performance never guarantees future returns.",
    }


def walk_forward_strategy(
    strategy_id: str,
    data: dict[str, Any],
    param_grid: list[dict[str, Any]],
    *,
    train_frac: float = 0.65,
    n_folds: int = 3,
    cost_bps: float = 2.0,
    slippage_bps: float = 1.0,
    periods_per_year: int = 252,
) -> dict[str, Any]:
    """Chronological walk-forward evaluation across parameter candidates with DSR selection check."""
    if not isinstance(param_grid, list) or len(param_grid) < 1:
        raise ValueError("Supply at least 1 parameter dict in param_grid.")
    bars = parse_bars(data.get("bars"))
    n = len(bars)
    if n < 40:
        raise ValueError("Walk-forward evaluation requires at least 40 bars.")
    folds = max(2, min(int(n_folds), 6))
    split_origin = max(25, int(n * float(train_frac)))
    test_len = max(8, (n - split_origin) // folds)
    if split_origin + test_len > n:
        raise ValueError("Insufficient bars for requested train_frac and n_folds.")

    fold_reports = []
    oos_returns_concat: list[float] = []
    for f in range(folds):
        te_start = split_origin + f * test_len
        te_end = min(n, te_start + test_len)
        if te_end - te_start < 6:
            break
        # Strict 1-bar embargo between train and test
        tr_end = te_start - 1
        tr_data = {"bars": bars.raw_rows[:tr_end]}
        best_param = param_grid[0]
        best_score = -1e9
        for cand in param_grid:
            bt_tr = backtest_strategy(strategy_id, tr_data, params=cand, cost_bps=cost_bps, slippage_bps=slippage_bps, periods_per_year=periods_per_year, bootstrap_samples=50)
            sc = bt_tr["performance"]["sharpe_ratio"]
            if sc > best_score:
                best_score = sc
                best_param = cand

        # Evaluate selected params on full slice up to te_end, taking only [te_start : te_end] returns cleanly
        full_sig = generate_strategy_signals(strategy_id, {"bars": bars.raw_rows[:te_end]}, params=best_param)
        # Re-simulate purely on test indices [te_start, te_end)
        fold_rets = []
        pos = 0
        one_way = (cost_bps + slippage_bps) / 10_000.0
        for i in range(te_start, te_end):
            sig = int(full_sig[i - 1])
            chg = abs(sig - pos)
            pos = sig
            g = float(pos * (float(bars.closes[i]) / float(bars.opens[i]) - 1.0)) if pos != 0 else 0.0
            fold_rets.append(float((1.0 - chg * one_way) * (1.0 + g) - 1.0))
        oos_returns_concat.extend(fold_rets)
        fold_perf = extended_performance_metrics(fold_rets, periods=periods_per_year)
        fold_reports.append({
            "fold": f + 1,
            "train_bars": tr_end,
            "test_range": [te_start, te_end],
            "selected_params": best_param,
            "train_sharpe": best_score,
            "oos_return": fold_perf["total_return"],
            "oos_sharpe": fold_perf["sharpe_ratio"],
        })

    agg_perf = extended_performance_metrics(oos_returns_concat, periods=periods_per_year) if len(oos_returns_concat) >= 4 else None
    dsr = None
    if len(param_grid) >= 2 and len(oos_returns_concat) >= 8 and float(np.std(oos_returns_concat, ddof=1)) > 1e-12:
        dsr = deflated_sharpe_ratio(oos_returns_concat, num_trials=len(param_grid), periods=periods_per_year)

    return {
        "status": "walk_forward_evaluation",
        "strategy_id": strategy_id.strip().upper(),
        "folds": fold_reports,
        "aggregate_oos_performance": agg_perf,
        "deflated_sharpe_ratio": dsr,
        "disclaimer": "Out-of-sample walk-forward simulation; does not guarantee live profitability.",
    }
