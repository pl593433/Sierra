"""Bounded statistical diagnostics on user-supplied, time-ordered data."""

from dataclasses import dataclass
import math

import numpy as np

from core.financial_analysis import number, series


def _data(values, label, minimum=8):
    data = np.array(series(values, label, minimum))
    if np.max(np.abs(data)) > 1e12:
        raise ValueError(f"{label} exceeds the magnitude limit of 1e12.")
    return data


def _integer(value, label, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{label} must be an integer in [{low}, {high}].")
    return value


def _bounded(value, label, low, high):
    value = number(value, label)
    if not low <= value <= high:
        raise ValueError(f"{label} must lie in [{low}, {high}].")
    return value


@dataclass(frozen=True)
class _Fit:
    coefficients: np.ndarray
    residuals: np.ndarray
    design: np.ndarray
    scales: np.ndarray
    q: np.ndarray
    bread: np.ndarray

    @property
    def degrees(self):
        return self.design.shape[0] - self.design.shape[1]

    @property
    def rss(self):
        return float(self.residuals @ self.residuals)


def _fit(design, target):
    if design.shape[0] <= design.shape[1]:
        raise ValueError("The regression needs positive residual degrees of freedom.")
    scales = np.max(np.abs(design), axis=0)
    if np.any(scales == 0):
        raise ValueError("Regressors are rank deficient.")
    scaled = design / scales
    q, r = np.linalg.qr(scaled, mode="reduced")
    if np.linalg.cond(r) > 1e10:
        raise ValueError("Regressors are rank deficient or poorly conditioned.")
    coefficients = np.linalg.solve(r, q.T @ target)
    inverse = np.linalg.solve(r, np.eye(len(r)))
    return _Fit(coefficients/scales, target - scaled @ coefficients,
                scaled, scales, q, inverse @ inverse.T)


def _nondegenerate_residuals(fit, target):
    if fit.rss <= np.finfo(float).eps * float(target @ target):
        raise ValueError("The fitted residual variance is too small for inference.")


def _deterministic(n, kind):
    if kind == "trend":
        return np.column_stack((np.ones(n), np.linspace(0, 1, n)))
    if kind == "constant":
        return np.ones((n, 1))
    raise ValueError("Deterministic term must be constant or trend.")


# MacKinnon (2010), Queen's Economics Department Working Paper 1227, Tables 2–3.
# Coefficients are the published 5% response surfaces for one or two series.
_MACKINNON = {
    ("constant", 1): (-2.86154, -2.8903, -4.234, -40.040),
    ("trend", 1): (-3.41049, -4.3904, -9.036, -45.374),
    ("constant", 2): (-3.33613, -6.1101, -6.823, 0.0),
    ("trend", 2): (-3.78057, -9.5106, -12.074, 0.0),
}
# Kwiatkowski et al. (1992), Table 1, asymptotic 5% quantiles.
_KPSS = {"constant": 0.463, "trend": 0.146}


def _critical(kind, series_count, n):
    if n < 25:
        raise ValueError("At least 25 usable observations are required for the critical-value approximation.")
    a, b, c, d = _MACKINNON[kind, series_count]
    return a + (b + (c + d/n)/n)/n


def _adf(values, lags, deterministic=None):
    delta = np.diff(values)
    target = delta[lags:]
    n = len(target)
    terms = [values[lags:-1]]
    terms.extend(delta[lags-i:-i] for i in range(1, lags + 1))
    if deterministic is not None:
        terms.append(_deterministic(n, deterministic))
    fit = _fit(np.column_stack(terms), target)
    _nondegenerate_residuals(fit, target)
    se = math.sqrt(fit.bread[0, 0] * fit.rss / fit.degrees) / fit.scales[0]
    return float(fit.coefficients[0] / se), n


def _bartlett_cross_product(scores, lags):
    matrix = scores.T @ scores
    for lag in range(1, lags + 1):
        cross = scores[lag:].T @ scores[:-lag]
        matrix += (1 - lag/(lags + 1)) * (cross + cross.T)
    return matrix


def stationarity(values, adf_lags=None, kpss_lags=4, deterministic="constant"):
    """Compare fixed-lag ADF and KPSS tests with their separate nulls."""
    data = _data(values, "Ordered series", minimum=26)
    n = len(data)
    adf_lags = min(1, n - 26) if adf_lags is None else _integer(
        adf_lags, "ADF lags", 0, min(24, n - 26, (n - 5)//2))
    kpss_lags = _integer(kpss_lags, "KPSS lags", 0, min(48, n - 1))
    design = _deterministic(n, deterministic)
    # Offset shifts do not change either statistic when a constant is included.
    data -= data[0]
    adf_stat, observations = _adf(data, adf_lags, deterministic)
    adf_critical = _critical(deterministic, 1, observations)
    fit = _fit(design, data)
    _nondegenerate_residuals(fit, data)
    long_run = float(_bartlett_cross_product(fit.residuals[:, None], kpss_lags)[0, 0]) / n
    if long_run <= np.finfo(float).eps * fit.rss/n:
        raise ValueError("The KPSS long-run variance is too small for inference.")
    partial = np.cumsum(fit.residuals)
    kpss_stat = float(partial @ partial) / (n**2 * long_run)
    kpss_critical = _KPSS[deterministic]
    adf_reject = adf_stat < adf_critical
    kpss_reject = kpss_stat > kpss_critical
    finding = {
        (True, False): "consistent_with_stationarity",
        (False, True): "consistent_with_nonstationarity",
        (True, True): "tests_disagree",
        (False, False): "insufficient_evidence",
    }[adf_reject, kpss_reject]
    return {
        "status": "historical_diagnostic", "deterministic": deterministic, "finding": finding,
        "adf": {"statistic": adf_stat, "critical_value_5pct": adf_critical,
                "reject_unit_root_5pct": adf_reject, "lags": adf_lags, "observations": observations},
        "kpss": {"statistic": kpss_stat, "critical_value_5pct": kpss_critical,
                 "reject_stationarity_5pct": kpss_reject, "lags": kpss_lags, "observations": n},
        "assumptions": "Equally spaced levels, fixed lags, stated constant or trend, and approximate 5% critical values. No automatic lag selection or structural-break adjustment.",
    }


def cointegration(dependent, explanatory, lags=None, deterministic="constant"):
    """Two-step Engle–Granger diagnostic with pair-specific critical values."""
    y = _data(dependent, "Dependent levels", minimum=26)
    x = _data(explanatory, "Explanatory levels", minimum=26)
    n = len(y)
    if len(x) != n:
        raise ValueError("Cointegration requires aligned level series.")
    lags = min(1, n - 26) if lags is None else _integer(
        lags, "Residual ADF lags", 0, min(24, n - 26, (n - 5)//2))
    terms = _deterministic(n, deterministic)
    if deterministic == "trend":
        terms[:, 1] = np.arange(n, dtype=np.float64)
    # Estimate on shifted levels while retaining coefficients in original units.
    fit = _fit(np.column_stack((terms, x - x[0])), y - y[0])
    _nondegenerate_residuals(fit, y-y[0])
    slope = float(fit.coefficients[-1])
    intercept = float(fit.coefficients[0] + y[0] - slope*x[0])
    stat, effective = _adf(fit.residuals, lags)
    critical = _critical(deterministic, 2, n - 1)
    return {"status": "historical_diagnostic", "statistic": stat, "critical_value_5pct": critical,
            "reject_no_cointegration_5pct": stat < critical, "deterministic": deterministic,
            "intercept": intercept, "explanatory_coefficient": slope,
            "trend_coefficient_per_period": float(fit.coefficients[1]) if deterministic == "trend" else None,
            "observations": n, "adf_observations": effective, "lags": lags,
            "assumptions": "Both input levels must be I(1) and aligned. The dependent variable choice matters. Uses Engle–Granger residual critical values, not ordinary ADF thresholds."}


def _chi_square_survival(statistic, df):
    """Upper-tail probability for integer chi-square degrees of freedom."""
    if statistic <= 0:
        return 1.0
    x = statistic / 2
    start = 0.5 if df % 2 else 1.0
    tail = math.erfc(math.sqrt(x)) if start == 0.5 else math.exp(-x)
    return min(1.0, tail + math.fsum(
        math.exp(a * math.log(x) - x - math.lgamma(a + 1))
        for a in (start + i for i in range((df - 1)//2 if df % 2 else df//2 - 1))
    ))


def serial_dependence(values, max_lag=None, model_degrees=0):
    """Yule–Walker partial autocorrelation and Ljung–Box portmanteau."""
    x = _data(values, "Ordered series")
    n = len(x)
    lag = min(10, n//2 - 1) if max_lag is None else _integer(max_lag, "Maximum lag", 1, min(100, n//2 - 1))
    dof = lag - _integer(model_degrees, "Fitted model degrees", 0, lag - 1)
    x -= x[0]
    x -= x.mean()
    total = float(x @ x)
    if not total:
        raise ValueError("Serial dependence is undefined on a constant sample.")
    acf = np.array([1.0, *(float(x[i:] @ x[:-i])/total for i in range(1, lag + 1))])
    coefficients = np.empty(0)
    pacf = []
    error = 1.0
    for i in range(1, lag + 1):
        if error <= 1e-12:
            raise ValueError("The autocorrelation system is numerically singular.")
        reflection = float((acf[i] - coefficients @ acf[1:i][::-1]) / error)
        pacf.append(reflection)
        coefficients = np.r_[coefficients - reflection * coefficients[::-1], reflection]
        error *= 1 - reflection**2
    statistic = float(n * (n+2) * np.sum(acf[1:]**2 / (n - np.arange(1, lag+1))))
    return {"observations": n, "lags": list(range(1, lag + 1)),
            "autocorrelations": acf[1:].tolist(), "partial_autocorrelations": pacf,
            "ljung_box": {"statistic": statistic, "degrees_of_freedom": dof,
                          "asymptotic_p_value": _chi_square_survival(statistic, dof)},
            "assumptions": "Equidistant observations, biased sample autocorrelations and Yule–Walker partials. Ljung–Box chi-square approximation is unreliable for short or strongly nonstationary samples."}


def regression_diagnostics(target, features, covariance="hac", max_lag=None):
    """OLS with HC3 or Bartlett/Newey–West standard errors."""
    y = _data(target, "Target")
    if not isinstance(features, list) or len(features) != len(y):
        raise ValueError("Provide one aligned feature row per observation.")
    if not isinstance(features[0], list) or not 1 <= len(features[0]) <= 16:
        raise ValueError("Provide 1–16 feature columns.")
    columns = len(features[0])
    if any(not isinstance(row, list) or len(row) != columns for row in features):
        raise ValueError("Feature rows must have a common width.")
    design = np.column_stack((np.ones(len(y)), [_data(row, "Feature row", 1) for row in features]))
    shifted_y = y - y[0]
    fit = _fit(design, shifted_y)
    _nondegenerate_residuals(fit, shifted_y)
    if covariance == "hc3":
        if max_lag is not None:
            raise ValueError("HC3 does not use a lag.")
        hat_complement = 1 - np.sum(fit.q**2, axis=1)
        if min(hat_complement) <= 1e-10:
            raise ValueError("HC3 is undefined for an observation with nearly unit leverage.")
        scores = fit.design * (fit.residuals / hat_complement)[:, None]
        meat = scores.T @ scores
    elif covariance == "hac":
        max_lag = min(6, len(y)//4) if max_lag is None else _integer(max_lag, "HAC lags", 0, min(48, len(y)-1))
        scores = fit.design * fit.residuals[:, None]
        meat = _bartlett_cross_product(scores, max_lag)
    else:
        raise ValueError("Choose hc3 or hac covariance.")
    variance = fit.bread @ meat @ fit.bread
    se = np.sqrt(np.maximum(0, np.diag(variance))) / fit.scales
    r2 = 1 - fit.rss / float((y-y.mean()) @ (y-y.mean())) if np.ptp(y) else None
    changes = np.diff(fit.residuals)
    estimates = fit.coefficients.tolist()
    estimates[0] += float(y[0])
    return {"coefficients_intercept_first": estimates, "standard_errors": se.tolist(),
            "covariance": covariance, "max_lag": max_lag, "r_squared": r2,
            "residual_degrees_of_freedom": fit.degrees, "observations": len(y),
            "durbin_watson": float(changes @ changes) / fit.rss,
            "assumptions": "OLS with intercept on aligned observations. HAC uses Bartlett weights without small-sample scaling. Standard errors do not establish causal effects."}


def arch_diagnostic(returns, lags=4):
    """Engle ARCH LM statistic based on lagged squared demeaned returns."""
    data = _data(returns, "Ordered returns", 24)
    lags = _integer(lags, "ARCH lags", 1, min(20, (len(data)-4)//2))
    squared = (data - data.mean())**2
    lagged = np.lib.stride_tricks.sliding_window_view(squared, lags+1)
    y = lagged[:, -1]
    deviation = y-y.mean()
    total = float(deviation @ deviation)
    if not total:
        raise ValueError("The squared returns have no variation for ARCH diagnostics.")
    fit = _fit(np.column_stack((np.ones(len(y)), lagged[:, :-1])), y)
    statistic = len(y) * max(0.0, min(1.0, 1 - fit.rss/total))
    return {"status": "historical_diagnostic", "lm_statistic": statistic,
            "degrees_of_freedom": lags, "asymptotic_p_value": _chi_square_survival(statistic, lags),
            "observations": len(y), "assumptions": "Demeaned equally spaced returns. Use suitably filtered innovations if the conditional mean is serially dependent. This diagnostic does not fit an ARCH forecasting model."}


def vector_autoregression(first, second, lags=2):
    """Fit a bivariate fixed-order VAR and nested Granger F statistics."""
    a = _data(first, "First aligned series", 16)
    b = _data(second, "Second aligned series", 16)
    if len(a) != len(b):
        raise ValueError("VAR inputs must be aligned and have equal length.")
    n = len(a)
    lags = _integer(lags, "VAR lags", 1, min(16, (n-5)//3))
    a -= a[0]
    b -= b[0]
    packed = np.column_stack((a,b))
    predictors = [packed[lags-i:n-i] for i in range(1, lags+1)]
    design = np.column_stack((np.ones(n-lags), *predictors))
    coefficients, granger = [], []
    names = ("second_to_first","first_to_second")
    for i, name in enumerate(names):
        target = packed[lags:, i]
        fit = _fit(design, target)
        _nondegenerate_residuals(fit, target)
        restricted = _fit(np.column_stack((design[:, 0], design[:, i+1::2])), target)
        granger.append({"direction": name,
                        "f_statistic": max(0.0, (restricted.rss-fit.rss)/lags)/(fit.rss/fit.degrees),
                        "degrees_of_freedom": [lags, fit.degrees]})
        coefficients.append(fit.coefficients[1:])
    stacked = np.array(coefficients)
    companion = np.eye(2*lags, k=-2)
    companion[:2] = stacked
    radius = float(np.max(np.abs(np.linalg.eigvals(companion))))
    return {"status":"historical_diagnostic", "lags":lags, "observations":n-lags,
            "lag_matrices": [stacked[:, 2*i:2*i+2].tolist() for i in range(lags)],
            "companion_spectral_radius": radius, "stable_point_estimate": radius < 1,
            "granger": granger, "assumptions":"Aligned stationary series and fixed lags. Nested F statistics are predictive diagnostics, not causal evidence. No automatic p-value for nonstationarity, heteroskedasticity or lag search."}


def level_changes(values, penalty, min_segment=10, max_breaks=4):
    """Optimal ordered piecewise-constant means under an explicit penalty."""
    data = _data(values, "Ordered series", 8)
    n = len(data)
    segment = _integer(min_segment, "Minimum segment", 3, n)
    maximum = _integer(max_breaks, "Maximum breaks", 0, 8)
    maximum = min(maximum, n//segment - 1)
    penalty = _bounded(penalty, "Squared-error penalty", 1e-30, 1e25)
    y = data - data[0]
    sums = np.r_[0, np.cumsum(y)]
    squares = np.r_[0, np.cumsum(y*y)]
    path = np.zeros((maximum+2, n+1), dtype=np.int64)
    previous = np.full(n+1, np.inf)
    previous[0] = 0
    best = math.inf
    best_segments = 0
    for segments in range(1, maximum+2):
        current = np.full(n+1, np.inf)
        for j in range(segments*segment, n+1):
            origins = np.arange((segments-1)*segment, j-segment+1)
            squared = squares[j] - squares[origins]
            cost = np.maximum(0, squared - (sums[j]-sums[origins])**2 / (j-origins))
            candidates = previous[origins] + cost
            winner = int(np.argmin(candidates))
            current[j] = candidates[winner]
            path[segments,j] = origins[winner]
        objective = current[n] + penalty*(segments-1)
        if objective < best:
            best = float(objective)
            best_segments = segments
        previous = current
    ends = [n]
    for segment_count in range(best_segments,0,-1):
        ends.append(int(path[segment_count,ends[-1]]))
    ends.reverse()
    return {"status":"descriptive_history","break_indices":ends[1:-1],
            "segments":[{"start":i,"end_exclusive":j,"mean":float(data[i:j].mean())}
                        for i,j in zip(ends,ends[1:])],
            "penalized_objective":best,"penalty_per_break":penalty,
            "assumptions":"Exact dynamic program for retrospectively fitted mean shifts given penalty and length bounds. Break indices are zero based. No significance test or forward detection claim."}


def kalman_filter(values, observation_variance, initial_level=0, initial_variance=1,
                  level_variance=0.1, trend_variance=None, initial_trend=0, missing_indices=None,
                  recent=12):
    """Causal local-level or local-linear-trend filter with known variances."""
    observed = _data(values, "Ordered observations", 1)
    n = len(observed)
    noise = _bounded(observation_variance,"Observation variance",1e-18,1e24)
    prior = _bounded(initial_variance,"Initial variance",0,1e24)
    level = _bounded(level_variance,"Level variance",0,1e24)
    initial_level = _bounded(initial_level,"Initial level",-1e12,1e12)
    drift = _bounded(initial_trend,"Initial trend",-1e12,1e12)
    if trend_variance is None and drift:
        raise ValueError("Provide a trend variance to use the local-linear-trend model.")
    tail = _integer(recent,"Recent states",0,60)
    missing = [] if missing_indices is None else missing_indices
    if not isinstance(missing,list) or len(missing) >= n:
        raise ValueError("Missing indices must be unique and leave at least one observation.")
    absent = {_integer(i,"Missing index",0,n-1) for i in missing}
    if len(absent) != len(missing):
        raise ValueError("Missing indices must be unique.")
    if trend_variance is None:
        state = np.array([initial_level])
        transition = np.eye(1)
        state_noise = np.diag([level])
    else:
        trend = _bounded(trend_variance,"Trend variance",0,1e24)
        state = np.array([initial_level,drift])
        transition = np.array([[1.0,1.0],[0,1.0]])
        state_noise = np.diag([level,trend])
    dim = len(state)
    identity = np.eye(dim)
    covariance = prior*identity
    log_likelihood = 0.0
    history = []
    for i, value in enumerate(observed):
        if i:
            state = transition @ state
            covariance = transition @ covariance @ transition.T + state_noise
        prediction = float(state[0])
        variance = float(covariance[0,0]) + noise
        standardized = None
        if i not in absent:
            innovation = float(value - prediction)
            standardized = innovation/math.sqrt(variance)
            gain = covariance[:,0] / variance
            state = state + gain*innovation
            residual_update = identity.copy()
            residual_update[:,0] -= gain
            # Joseph form preserves covariance symmetry/positivity under rounding.
            covariance = residual_update @ covariance @ residual_update.T + np.outer(gain,gain)*noise
            log_likelihood -= 0.5*(math.log(2*math.pi*variance) + standardized**2)
        if i >= n-tail:
            history.append({"index":i,"prior_level":prediction,"filtered_level":float(state[0]),
                            "filtered_sd":math.sqrt(max(0,float(covariance[0,0]))),
                            "standardized_innovation":standardized})
    next_state = transition @ state
    next_covariance = transition @ covariance @ transition.T + state_noise
    next_sd = math.sqrt(max(0,float(next_covariance[0,0])) + noise)
    return {"status":"conditional_model_diagnostic",
            "model":"local_linear_trend" if dim == 2 else "local_level",
            "observations_used":n-len(absent),"skipped_missing":len(absent),
            "filtered_state":state.tolist(),"state_covariance":covariance.tolist(),
            "conditional_gaussian_log_likelihood":log_likelihood,
            "next_observation_mean_conditional":float(next_state[0]),
            "next_observation_sd_conditional":next_sd,"recent_states":history,
            "assumptions":"Known supplied variances and explicit initial state. Equidistant linear Gaussian model. Missing observations skip updates. No future observations enter filtered states; model outputs are not empirically validated forecasts."}


def markov_transitions(states, horizon=1, smoothing=0, start=None):
    """Estimate discrete-time transition counts, probabilities and projections."""
    if (not isinstance(states, list) or not 2 <= len(states) <= 5000
            or any(not isinstance(state, str) or not state.strip() or len(state) > 64 for state in states)):
        raise ValueError("Provide 2–5,000 ordered non-empty state labels of up to 64 characters.")
    labels = list(dict.fromkeys(states))
    if len(labels) > 24:
        raise ValueError("At most 24 distinct states are supported.")
    horizon = _integer(horizon, "Projection horizon", 1, 2000)
    smooth = _bounded(smoothing,"Smoothing per transition",0,1e3)
    start = states[-1] if start is None else start
    if not isinstance(start,str) or start not in labels:
        raise ValueError("The starting state must be among the supplied labels.")
    indices = {label:i for i,label in enumerate(labels)}
    levels = [indices[state] for state in states]
    n = len(labels)
    counts = np.zeros((n,n), dtype=np.int64)
    np.add.at(counts, (levels[:-1],levels[1:]), 1)
    weighted = counts + smooth
    totals = weighted.sum(axis=1)
    matrix = np.divide(weighted, totals[:,None], out=np.zeros_like(weighted), where=totals[:,None] > 0)
    projection = stationary = None
    # A terminal-only state has no estimated outgoing distribution. Do not
    # make it absorbing or invent a row to compute a projection.
    if np.all(totals > 0):
        forecast = np.linalg.matrix_power(matrix,horizon)[indices[start]]
        projection = (forecast/forecast.sum()).tolist()
        balance = np.vstack((matrix.T - np.eye(n),np.ones(n)))
        target = np.r_[np.zeros(n),1]
        stationary_solution, _, rank, _ = np.linalg.lstsq(balance,target,rcond=None)
        if rank == n and np.min(stationary_solution) >= -1e-12 and np.linalg.norm(balance@stationary_solution-target) < 1e-10:
            solution = np.maximum(0,stationary_solution)
            stationary = (solution/solution.sum()).tolist()
    return {"status":"conditional_model_diagnostic","state_order":labels,
            "transition_counts":counts.tolist(),"transition_probabilities":[
                row.tolist() if count else None for row,count in zip(matrix,totals)
            ],"starting_state":start,"horizon":horizon,
            "conditional_projection":projection,"unique_stationary_distribution":stationary,
            "smoothing_per_transition":smooth,
            "assumptions":"Ordered states at equal intervals, first-order time-homogeneous chain. Smoothing adds the specified pseudocount to each cell. A stationary distribution is not a guarantee of convergence or future market probabilities."}
