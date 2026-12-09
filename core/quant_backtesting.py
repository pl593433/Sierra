"""Extended backtesting & performance mathematics: PSR, DSR, PBO (CSCV), ratios, and leakage audit."""

from __future__ import annotations

from itertools import combinations
import math
from statistics import NormalDist

import numpy as np

from core.financial_analysis import number, series
from core.financial_distributions import integer, positive
from core.quant_core_math import _rect_matrix

_NORMAL = NormalDist()
_EULER_GAMMA = 0.5772156649015329


def extended_performance_metrics(
    returns: list[float],
    benchmark_returns: list[float] | None = None,
    periods: int = 252,
    risk_free_rate: float = 0.0,
) -> dict:
    """Sortino, Calmar, Omega, Ulcer Index, Recovery Factor, Treynor, Information Ratio, Alpha/Beta."""
    r = np.asarray(series(returns, "Returns", 4), dtype=float)
    if np.any(r <= -1.0):
        raise ValueError("Simple returns must exceed -100%.")
    ppy = integer(periods, 1, 8784, "Periods per year")
    rf_ann = number(risk_free_rate, "Annual risk-free rate")
    rf_per = (1.0 + rf_ann) ** (1.0 / ppy) - 1.0
    excess = r - rf_per

    equity = np.cumprod(1.0 + r)
    peaks = np.maximum.accumulate(np.insert(equity, 0, 1.0))[1:]
    drawdowns = (peaks - equity) / peaks
    max_dd = float(np.max(drawdowns))
    ulcer = math.sqrt(float(np.mean((drawdowns * 100.0) ** 2)))

    # Max drawdown duration in bars
    max_dd_dur = cur_dur = 0
    peak_val = 1.0
    for eq in equity:
        if eq >= peak_val:
            peak_val = float(eq)
            cur_dur = 0
        else:
            cur_dur += 1
            max_dd_dur = max(max_dd_dur, cur_dur)

    total_ret = float(equity[-1] - 1.0)
    cagr = float(equity[-1] ** (ppy / len(r)) - 1.0)
    mean_ex = float(np.mean(excess))
    sd = float(np.std(r, ddof=1))
    sharpe = (mean_ex / sd) * math.sqrt(ppy) if sd > 0 else 0.0
    downside = np.minimum(0.0, excess)
    down_dev = math.sqrt(float(np.mean(downside * downside)))
    sortino = (mean_ex / down_dev) * math.sqrt(ppy) if down_dev > 0 else None
    calmar = cagr / max_dd if max_dd > 0 else None
    gains = float(np.sum(np.maximum(0.0, excess)))
    losses = float(np.sum(np.maximum(0.0, -excess)))
    omega = gains / losses if losses > 0 else None
    recovery_factor = total_ret / max_dd if max_dd > 0 else None

    out: dict = {
        "total_return": total_ret,
        "cagr": cagr,
        "annualized_volatility": sd * math.sqrt(ppy),
        "sharpe_ratio": sharpe,
        "sortino_ratio": sortino,
        "calmar_ratio": calmar,
        "omega_ratio": omega,
        "ulcer_index_pct": ulcer,
        "max_drawdown": max_dd,
        "max_drawdown_duration_bars": max_dd_dur,
        "recovery_factor": recovery_factor,
        "note": "Historical simulation performance never guarantees future returns.",
    }
    if benchmark_returns is not None:
        b = np.asarray(series(benchmark_returns, "Benchmark returns", len(r)), dtype=float)
        if len(b) != len(r):
            raise ValueError("Benchmark returns must match strategy returns length.")
        b_ex = b - rf_per
        b_var = float(np.var(b_ex, ddof=1))
        beta = float(np.cov(excess, b_ex, ddof=1)[0, 1] / b_var) if b_var > 0 else 0.0
        alpha_per = float(np.mean(excess)) - beta * float(np.mean(b_ex))
        active = r - b
        te = float(np.std(active, ddof=1)) * math.sqrt(ppy)
        ir = (float(np.mean(active)) * ppy) / te if te > 0 else 0.0
        treynor = ((float(np.mean(excess)) * ppy) / beta) if abs(beta) > 1e-12 else None
        out.update({
            "beta": beta,
            "jensens_alpha_annual": alpha_per * ppy,
            "tracking_error": te,
            "information_ratio": ir,
            "treynor_ratio": treynor,
        })
    return out


def trade_excursion_metrics(trade_pnls: list[float], mae_list: list[float] | None = None,
                            mfe_list: list[float] | None = None) -> dict:
    """Trade expectancy, payoff ratio, profit factor, and MAE/MFE statistics."""
    pnls = np.asarray(series(trade_pnls, "Trade P&Ls", 2), dtype=float)
    wins = pnls[pnls > 0]
    losses = pnls[pnls < 0]
    win_rate = float(np.mean(pnls > 0))
    avg_win = float(np.mean(wins)) if len(wins) else 0.0
    avg_loss = float(np.mean(np.abs(losses))) if len(losses) else 0.0
    payoff_ratio = avg_win / avg_loss if avg_loss > 0 else None
    profit_factor = float(np.sum(wins)) / float(np.sum(np.abs(losses))) if len(losses) else None
    out: dict = {
        "trades": len(pnls),
        "win_rate": win_rate,
        "expectancy": float(np.mean(pnls)),
        "payoff_ratio": payoff_ratio,
        "profit_factor": profit_factor,
    }
    if mae_list is not None:
        mae = np.asarray(series(mae_list, "MAE", len(pnls)), dtype=float)
        if len(mae) != len(pnls):
            raise ValueError("MAE length mismatch.")
        out["mean_mae"] = float(np.mean(mae))
    if mfe_list is not None:
        mfe = np.asarray(series(mfe_list, "MFE", len(pnls)), dtype=float)
        if len(mfe) != len(pnls):
            raise ValueError("MFE length mismatch.")
        out["mean_mfe"] = float(np.mean(mfe))
    return out


def probabilistic_sharpe_ratio(returns: list[float], benchmark_sr: float = 0.0) -> dict:
    """Bailey & Lopez de Prado (2012) Probabilistic Sharpe Ratio (per-period SR scale)."""
    r = np.asarray(series(returns, "Returns", 8), dtype=float)
    sd = float(np.std(r, ddof=1))
    if sd <= 0.0:
        raise ValueError("Constant return series has undefined Sharpe ratio.")
    sr_obs = float(np.mean(r)) / sd
    sr_star = number(benchmark_sr, "Benchmark per-period SR*")
    c = (r - r.mean()) / sd
    skew = float(np.mean(c ** 3))
    kurt = float(np.mean(c ** 4))
    denom_sq = max(1e-8, 1.0 - skew * sr_obs + 0.25 * (kurt - 1.0) * (sr_obs ** 2))
    z = (sr_obs - sr_star) * math.sqrt(len(r) - 1.0) / math.sqrt(denom_sq)
    return {
        "per_period_sharpe": sr_obs,
        "benchmark_sr": sr_star,
        "skewness": skew,
        "kurtosis": kurt,
        "psr": _NORMAL.cdf(z),
        "z_statistic": z,
    }


def deflated_sharpe_ratio(returns: list[float], num_trials: int,
                          trial_sharpe_variance: float | None = None, periods: int = 252) -> dict:
    """Bailey & Lopez de Prado (2014) Deflated Sharpe Ratio correcting for selection across N trials."""
    n_trials = integer(num_trials, 2, 10_000, "Number of trials")
    r = np.asarray(series(returns, "Returns", 8), dtype=float)
    sd_r = float(np.std(r, ddof=1))
    if sd_r <= 0.0:
        raise ValueError("Zero return volatility.")
    # Estimate cross-trial SR variance if not supplied: approximate variance of sample SR ~ 1 / (T - 1)
    sr_var = positive(trial_sharpe_variance, "Trial SR variance") if trial_sharpe_variance is not None else 1.0 / (len(r) - 1.0)
    sr_sd = math.sqrt(sr_var)
    z1 = _NORMAL.inv_cdf(1.0 - 1.0 / n_trials)
    z2 = _NORMAL.inv_cdf(1.0 - 1.0 / (n_trials * math.e))
    sr_star = sr_sd * ((1.0 - _EULER_GAMMA) * z1 + _EULER_GAMMA * z2)
    psr_res = probabilistic_sharpe_ratio(returns, benchmark_sr=sr_star)
    return {
        "num_trials": n_trials,
        "expected_max_null_sr_per_period": sr_star,
        "annualized_sharpe": psr_res["per_period_sharpe"] * math.sqrt(periods),
        "dsr": psr_res["psr"],
        "psr_vs_zero": probabilistic_sharpe_ratio(returns, 0.0)["psr"],
    }


def probability_backtest_overfitting(trial_returns_matrix: list[list[float]], n_partitions: int = 6) -> dict:
    """Bailey et al. (2017) CSCV Probability of Backtest Overfitting (PBO)."""
    mat = _rect_matrix(trial_returns_matrix, "Trial returns (T x M)", max_rows=2000, max_cols=32)
    t_len, m_trials = mat.shape
    if m_trials < 2 or t_len < 12:
        raise ValueError("PBO requires at least 2 strategy trials and 12 time bars.")
    s = integer(n_partitions, 4, 10, "Even number of partitions S")
    if s % 2 != 0:
        raise ValueError("n_partitions S must be even.")
    block_len = t_len // s
    if block_len < 2:
        raise ValueError("Too few observations per partition.")
    mat = mat[: block_len * s]
    blocks = [mat[i * block_len: (i + 1) * block_len] for i in range(s)]

    def _sr(sub: np.ndarray) -> np.ndarray:
        sd = np.std(sub, axis=0, ddof=1)
        return np.where(sd > 1e-12, np.mean(sub, axis=0) / sd, 0.0)

    logits = []
    oos_best_srs = []
    for is_idx in combinations(range(s), s // 2):
        oos_idx = [i for i in range(s) if i not in is_idx]
        is_mat = np.vstack([blocks[i] for i in is_idx])
        oos_mat = np.vstack([blocks[i] for i in oos_idx])
        sr_is = _sr(is_mat)
        sr_oos = _sr(oos_mat)
        best_n = int(np.argmax(sr_is))
        oos_best_srs.append(float(sr_oos[best_n]))
        # Rank of OOS performance of IS-optimal strategy in (0, 1)
        rank = float(np.sum(sr_oos <= sr_oos[best_n])) / (m_trials + 1.0)
        rank = min(1.0 - 1e-6, max(1e-6, rank))
        logits.append(math.log(rank / (1.0 - rank)))

    pbo = float(np.mean(np.asarray(logits) <= 0.0))
    return {
        "partitions": s,
        "combinations_evaluated": len(logits),
        "pbo": pbo,
        "mean_oos_sharpe_of_is_winner": float(np.mean(oos_best_srs)),
    }


def leakage_audit(signal_times: list[float], return_start_times: list[float],
                  return_end_times: list[float]) -> dict:
    """Verify strict chronological causality: signal_time <= return_start_time < return_end_time."""
    st = series(signal_times, "Signal timestamps", 1)
    rs = series(return_start_times, "Return start timestamps", len(st))
    re = series(return_end_times, "Return end timestamps", len(st))
    if not (len(st) == len(rs) == len(re)):
        raise ValueError("Timestamp arrays must have equal length.")
    lookahead_indices = []
    invalid_window_indices = []
    for i, (ts, r0, r1) in enumerate(zip(st, rs, re)):
        if r1 <= r0:
            invalid_window_indices.append(i)
        if ts > r0:
            lookahead_indices.append(i)
    return {
        "observations": len(st),
        "lookahead_violations": len(lookahead_indices),
        "invalid_return_windows": len(invalid_window_indices),
        "lookahead_indices": lookahead_indices[:50],
        "leakage_free": len(lookahead_indices) == 0 and len(invalid_window_indices) == 0,
    }


def parameter_sensitivity_grid(
    prices: list[float],
    fast_windows: list[int],
    slow_windows: list[int],
    cost_bps: float = 0.0,
) -> dict:
    """Grid evaluation of moving-average crossover parameter sensitivity and robustness."""
    from core.financial_analysis import moving_average_backtest

    px = series(prices, "Prices", 10)
    fasts = sorted({integer(int(w), 2, len(px) - 2, "Fast window") for w in fast_windows})
    slows = sorted({integer(int(w), 3, len(px) - 1, "Slow window") for w in slow_windows})
    cost = number(cost_bps, "Cost bps")
    if cost < 0.0:
        raise ValueError("cost_bps must be non-negative.")

    grid = []
    px_arr = np.asarray(px, dtype=float)
    cost_frac = cost / 10_000.0
    for f_w in fasts:
        for s_w in slows:
            if f_w >= s_w or s_w >= len(px) - 1:
                continue
            res = moving_average_backtest(px, fast=f_w, slow=s_w, cost_bps=cost)
            bar_rets = []
            pos = 0
            for ex in range(s_w, len(px) - 1):
                sig = int(np.mean(px_arr[ex - f_w : ex]) > np.mean(px_arr[ex - s_w : ex]))
                chg = abs(sig - pos)
                gross = (px_arr[ex + 1] / px_arr[ex] - 1.0) if sig else 0.0
                bar_rets.append((1.0 - chg * cost_frac) * (1.0 + gross) - 1.0)
                pos = sig
            br = np.asarray(bar_rets, dtype=float)
            sd = float(np.std(br, ddof=1)) if len(br) > 1 else 0.0
            sharpe = (float(np.mean(br)) / sd) * math.sqrt(252.0) if sd > 1e-12 else 0.0
            grid.append({
                "fast": f_w,
                "slow": s_w,
                "total_return": float(res["strategy_return"]),
                "max_drawdown": float(res["positive_max_drawdown"]),
                "sharpe_ratio": float(sharpe),
            })

    if not grid:
        raise ValueError("No valid (fast < slow) parameter pairs for the supplied price length.")
    sharpes = np.array([g["sharpe_ratio"] for g in grid], dtype=float)
    rets = np.array([g["total_return"] for g in grid], dtype=float)
    best = max(grid, key=lambda g: g["sharpe_ratio"])
    return {
        "combinations_tested": len(grid),
        "best_params": best,
        "median_sharpe": float(np.median(sharpes)),
        "sharpe_std": float(np.std(sharpes)),
        "positive_return_fraction": float(np.mean(rets > 0.0)),
        "grid": grid,
    }


def regime_performance_breakdown(
    returns: list[float],
    vol_window: int = 20,
    threshold_quantile: float = 0.6,
    periods: int = 252,
) -> dict:
    """Causal rolling-volatility and trend regime performance attribution (no look-ahead)."""
    r = np.asarray(series(returns, "Returns", 25), dtype=float)
    w = integer(vol_window, 5, len(r) - 5, "Volatility window")
    q = number(threshold_quantile, "Threshold quantile")
    ppy = integer(periods, 1, 8784, "Periods per year")
    if not 0.1 <= q <= 0.9:
        raise ValueError("threshold_quantile must lie in [0.1, 0.9].")

    # Strictly causal rolling volatility from r[t-w : t] evaluated BEFORE observing r[t]
    trailing_vols = np.array([float(np.std(r[t - w : t], ddof=1)) for t in range(w, len(r))], dtype=float)
    trailing_means = np.array([float(np.mean(r[t - w : t])) for t in range(w, len(r))], dtype=float)
    oos_r = r[w:]
    vol_cut = float(np.quantile(trailing_vols, q))

    def _stats(sub: np.ndarray) -> dict:
        if len(sub) == 0:
            return {"count": 0, "mean_return": None, "annualized_sharpe": None, "win_rate": None}
        sd = float(np.std(sub, ddof=1)) if len(sub) > 1 else 0.0
        mu = float(np.mean(sub))
        return {
            "count": int(len(sub)),
            "mean_return": mu,
            "annualized_sharpe": (mu / sd) * math.sqrt(ppy) if sd > 1e-12 else 0.0,
            "win_rate": float(np.mean(sub > 0.0)),
        }

    low_vol = oos_r[trailing_vols <= vol_cut]
    high_vol = oos_r[trailing_vols > vol_cut]
    bull = oos_r[trailing_means >= 0.0]
    bear = oos_r[trailing_means < 0.0]
    return {
        "evaluated_periods": int(len(oos_r)),
        "volatility_threshold": vol_cut,
        "regimes": {
            "low_volatility": _stats(low_vol),
            "high_volatility": _stats(high_vol),
            "trailing_bull": _stats(bull),
            "trailing_bear": _stats(bear),
        },
    }


def survivorship_bias_check(
    active_returns: list[list[float]],
    dead_returns: list[list[float]],
    delisting_return: float = -0.3,
    periods: int = 12,
) -> dict:
    """Quantify annual return and Sharpe overstatement from omitting dead/delisted assets."""
    act = _rect_matrix(active_returns, "Active returns", max_rows=200, max_cols=1000)
    dead = _rect_matrix(dead_returns, "Dead returns", max_rows=200, max_cols=1000)
    if act.shape[1] != dead.shape[1]:
        raise ValueError("Active and dead return series must span the same number of periods.")
    t_len = act.shape[1]
    delist = number(delisting_return, "Delisting return")
    if delist <= -1.0:
        raise ValueError("delisting_return must exceed -100%.")
    ppy = integer(periods, 1, 8784, "Periods per year")

    # Dead asset last period incurs terminal delisting return if specified
    dead_adj = dead.copy()
    dead_adj[:, -1] = (1.0 + dead_adj[:, -1]) * (1.0 + delist) - 1.0

    active_ew = np.mean(act, axis=0)
    full_ew = np.mean(np.vstack((act, dead_adj)), axis=0)

    def _ann_metrics(vec: np.ndarray) -> tuple[float, float]:
        cagr = float(np.prod(1.0 + vec) ** (ppy / t_len) - 1.0)
        sd = float(np.std(vec, ddof=1)) if len(vec) > 1 else 0.0
        sharpe = (float(np.mean(vec)) / sd) * math.sqrt(ppy) if sd > 1e-12 else 0.0
        return cagr, sharpe

    act_cagr, act_sharpe = _ann_metrics(active_ew)
    full_cagr, full_sharpe = _ann_metrics(full_ew)
    return {
        "active_count": int(act.shape[0]),
        "dead_count": int(dead.shape[0]),
        "survivor_only_annual_return": act_cagr,
        "bias_adjusted_annual_return": full_cagr,
        "annualized_survivorship_bias": act_cagr - full_cagr,
        "survivor_only_sharpe": act_sharpe,
        "bias_adjusted_sharpe": full_sharpe,
        "sharpe_overstatement": act_sharpe - full_sharpe,
    }
