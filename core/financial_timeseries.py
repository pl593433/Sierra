"""Bounded time-series research and reproducible stochastic simulation."""
import math

import numpy as np

from core.financial_analysis import number, series


def _length(value, label, lower, upper):
    if type(value) is not int or not lower <= value <= upper:
        raise ValueError(f"{label} must be an integer between {lower} and {upper}.")
    return value


def time_series_profile(values, max_lag=None):
    """Return autocorrelation, a linear trend, and a naive one-period error."""
    data = np.array(series(values, "Time series", 5))
    scale = float(np.max(np.abs(data)))
    if not scale:
        raise ValueError("A constant series has no defined autocorrelation.")
    upper = min(100, len(data) - 2)
    lag = min(12, upper) if max_lag is None else _length(max_lag, "Maximum lag", 1, upper)
    scaled = data / scale
    centered = scaled - np.mean(scaled)
    denom = float(centered @ centered)
    if denom <= np.finfo(float).tiny:
        raise ValueError("A constant series has no defined autocorrelation.")
    t = np.arange(len(data), dtype=np.float64)
    t -= t.mean()
    slope = float(t @ centered / (t @ t)) * scale
    return {"observations": len(data), "linear_slope_per_period": slope,
            "naive_one_step_rmse": float(np.sqrt(np.mean(np.diff(scaled) ** 2))) * scale,
            "autocorrelation": [float(centered[k:] @ centered[:-k] / denom) for k in range(1, lag + 1)],
            "assumption": "Equally spaced, ordered levels, biased sample ACF with a common variance denominator. No stationarity claim."}


def ewma_volatility(returns, decay=.94, periods=252, initialization=20):
    """Zero-mean EWMA with an explicit seed window and one-step timing."""
    values = series(returns, "Returns", 4)
    if any(v <= -1 or abs(v) > 100 for v in values):
        raise ValueError("Provide simple decimal returns greater than -1 and at most 100.")
    decay = number(decay, "Decay")
    if not 0 < decay < 1:
        raise ValueError("Decay must lie between 0 and 1.")
    periods = _length(periods, "Periods per year", 1, 8784)
    initial = _length(initialization, "Initialization", 2, len(values) - 1)
    variance = math.fsum(value * value for value in values[:initial]) / initial
    errors = []
    for value in values[initial:]:
        realized = value * value
        errors.append((variance - realized) ** 2)
        variance = decay * variance + (1 - decay) * realized
    return {"annualized_next_period_volatility": math.sqrt(variance * periods),
            "holdout_variance_rmse": math.sqrt(math.fsum(errors) / len(errors)),
            "holdout_observations": len(errors), "decay": decay,
            "assumption": "Zero-mean EWMA on ordered equal-period simple returns. Each error uses information through the prior period.",
            "status": "experimental_baseline"}


def walk_forward_ar(values, lags=2, training_window=60, holdout=20):
    """Refit a fixed-order AR model on every prior rolling window."""
    data = np.array(series(values, "Time series", 12))
    lags = _length(lags, "Lag order", 1, 20)
    window = _length(training_window, "Training window", 2 * lags + 4, min(1000, len(data) - 2))
    holdout = _length(holdout, "Holdout length", 2, min(250, len(data) - window))
    errors, comparisons, fallback = [], [], 0
    for index in range(len(data) - holdout, len(data)):
        train = data[index-window:index]
        scale = max(float(np.max(np.abs(train))), np.finfo(float).tiny)
        normalized = train / scale
        lagged = np.lib.stride_tricks.sliding_window_view(normalized, lags + 1)
        features = np.column_stack((np.ones(len(lagged)), lagged[:, :-1]))
        coefficients, _, rank, _ = np.linalg.lstsq(features, lagged[:, -1], rcond=None)
        if rank == lags + 1:
            prediction = float(np.r_[1.0, normalized[-lags:]] @ coefficients) * scale
        else:
            prediction = float(train[-1])
            fallback += 1
        errors.append(float(data[index]) - prediction)
        comparisons.append(float(data[index]) - float(train[-1]))
    return {
        "status": "experimental_baseline", "holdout_observations": holdout,
        "ar_rmse": math.hypot(*errors) / math.sqrt(holdout),
        "naive_rmse": math.hypot(*comparisons) / math.sqrt(holdout),
        "ar_mae": math.fsum(abs(x) for x in errors) / holdout,
        "rank_deficient_naive_fallbacks": fallback,
        "assumption": "Chronological, one-step walk-forward evaluation with fixed lag/window choices. No tuning on holdout, confidence intervals, or live forecast.",
    }


def simulate_process(process, initial, horizon, steps=100, paths=1000, seed=0, drift=0,
                     volatility=.2, mean_reversion=1, long_run_mean=0, threshold=None):
    """Known-parameter GBM, Brownian motion, and exact-discretization OU paths."""
    if process not in ("gbm", "brownian", "ornstein_uhlenbeck"):
        raise ValueError("Choose gbm, brownian, or ornstein_uhlenbeck.")
    x, t, mu, sigma, kappa, mean = (number(value, label) for value, label in (
        (initial, "Initial value"), (horizon, "Horizon"), (drift, "Drift"),
        (volatility, "Volatility"), (mean_reversion, "Mean reversion"), (long_run_mean, "Long-run mean")))
    if not 0 < t <= 100 or not 0 <= sigma <= 100 or abs(mu) > 100 or max(abs(x), abs(mean)) > 1e12:
        raise ValueError("Simulation parameters exceed computational bounds.")
    if process == "gbm" and (x <= 0 or (abs(mu) + .5 * sigma**2) * t + 12 * sigma * math.sqrt(t) > 500):
        raise ValueError("GBM requires a positive initial level and a bounded log-price range.")
    if process == "ornstein_uhlenbeck" and not 0 < kappa <= 100:
        raise ValueError("OU mean reversion must be positive and at most 100.")
    steps = _length(steps, "Steps", 1, 2000)
    paths = _length(paths, "Paths", 2, min(20_000, 2_000_000 // steps))
    seed = _length(seed, "Seed", 0, 2**32 - 1)
    threshold = number(threshold, "Threshold") if threshold is not None else None
    dt = t / steps
    rng = np.random.default_rng(seed)
    if process == "ornstein_uhlenbeck":
        transition = math.exp(-kappa * dt)
        step_sd = sigma * math.sqrt(-math.expm1(-2 * kappa * dt) / (2 * kappa))
    current = np.full(paths, x, dtype=np.float64)
    for _ in range(steps):
        z = rng.standard_normal(paths)
        if process == "gbm":
            current *= np.exp((mu - .5 * sigma**2) * dt + sigma * math.sqrt(dt) * z)
        elif process == "brownian":
            current += mu * dt + sigma * math.sqrt(dt) * z
        else:
            current = mean + (current - mean) * transition + step_sd * z
    result = {
        "status": "simulation", "process": process, "paths": paths, "steps": steps, "seed": seed,
        "terminal_mean": float(current.mean()),
        "terminal_mean_monte_carlo_se": float(current.std(ddof=1) / math.sqrt(paths)),
        "terminal_quantiles": [float(q) for q in np.quantile(current, [.05, .5, .95])],
        "assumption": "Synthetic paths conditional on supplied constant parameters. No calibration or live probability.",
    }
    if threshold is not None:
        result["terminal_at_or_above_threshold_fraction"] = float(np.mean(current >= threshold))
    return result


def range_volatility(bars, periods=252):
    """Three classical OHLC estimators expressed as annualized volatility."""
    if not isinstance(bars, list) or not 2 <= len(bars) <= 5000:
        raise ValueError("Provide 2–5,000 ordered OHLC rows.")
    periods = _length(periods, "Periods per year", 1, 8784)
    park, gk, rs = [], [], []
    for row in bars:
        if not isinstance(row, list) or len(row) != 4:
            raise ValueError("Each row must be [open, high, low, close].")
        o,h,l,c = series(row,"OHLC row",4)
        if not 0 < l <= min(o,c) <= max(o,c) <= h:
            raise ValueError("OHLC row must obey positive low ≤ open/close ≤ high.")
        lo,lh,ll,lc = map(math.log,(o,h,l,c))
        log_range, close_move = lh-ll,lc-lo
        park.append(log_range**2/(4*math.log(2)))
        gk.append(.5*log_range**2-(2*math.log(2)-1)*close_move**2)
        rs.append((lh-lc)*(lh-lo)+(ll-lc)*(ll-lo))
    n = len(bars)
    return {"observations":n, "parkinson_volatility":math.sqrt(periods*math.fsum(park)/n),
            "garman_klass_volatility":math.sqrt(periods*math.fsum(gk)/n),
            "rogers_satchell_volatility":math.sqrt(periods*math.fsum(rs)/n),
            "assumption":"Ordered equal-length sessions; estimates use within-bar ranges only and exclude overnight gaps. Synthetic fixtures validate the formulas, not historical performance."}


def descriptive_regime(returns, window=20, calibration=60, trend_threshold=1.5):
    """Classify trailing realized behavior using only prior reference windows."""
    values = np.asarray(series(returns,"Returns",8))
    if np.min(values) <= -1 or np.max(values) > 100:
        raise ValueError("Supply bounded simple returns in decimal units.")
    window = _length(window,"Window",3,min(252,len(values)-4))
    calibration = _length(calibration,"Reference windows",3,min(500,len(values)-window))
    threshold = number(trend_threshold,"Trend threshold")
    if not 0 < threshold <= 10:
        raise ValueError("Trend threshold must be in (0, 10].")
    data = np.lib.stride_tricks.sliding_window_view(np.log1p(values),window)
    movement = data.sum(axis=1)
    window_sd = data.std(axis=1,ddof=1)
    labels = []
    for i in range(calibration,len(data)):
        low,high = np.quantile(window_sd[i-calibration:i],[.25,.75])
        volatility = "high" if window_sd[i] > high else "low" if window_sd[i] < low else "middle"
        scale = window_sd[i]*math.sqrt(window)
        trend = ("up" if movement[i] > threshold * scale else
                 "down" if movement[i] < -threshold * scale else "sideways")
        labels.append((trend,volatility))
    transitions = {}
    for one,two in zip(labels,labels[1:]):
        label = f"{'/'.join(one)} → {'/'.join(two)}"
        transitions[label] = transitions.get(label,0)+1
    return {"status":"descriptive_history", "latest_trend":labels[-1][0],
            "latest_volatility":labels[-1][1], "classified_windows":len(labels),
            "transition_counts":transitions,
            "assumption":"Trend uses net trailing log movement versus trailing variation. Volatility quartiles use prior windows only. Overlapping windows make counts dependent; this is not a forecast or regime-transition probability."}
