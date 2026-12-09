"""Extended econometrics & time-series: PP, Johansen, Granger, ARIMA, HAR-RV, CUSUM, Hurst, DiD/2SLS."""

from __future__ import annotations

import math

import numpy as np

from core.financial_analysis import number, series
from core.financial_distributions import integer, positive
from core.financial_econometrics import _bartlett_cross_product, _critical, _data, _deterministic, _fit
from core.quant_core_math import _rect_matrix
from core.quant_probability import _dist_spec


def phillips_perron(values: list[float], lags: int = 4, deterministic: str = "constant") -> dict:
    """Phillips-Perron unit-root test with Bartlett Newey-West long-run variance adjustment."""
    y = _data(values, "Series", minimum=26)
    l = integer(lags, 1, min(20, len(y) // 4), "Newey-West lags")
    n = len(y) - 1
    det = _deterministic(n, deterministic)
    design = np.column_stack((y[:-1], det))
    fit = _fit(design, y[1:])
    rho = float(fit.coefficients[0])
    se_rho = math.sqrt(fit.bread[0, 0] * fit.rss / fit.degrees) / fit.scales[0]
    t_rho = (rho - 1.0) / se_rho
    resid = fit.residuals
    gamma0 = float(resid @ resid) / n
    lrv = float(_bartlett_cross_product(resid[:, None], l)[0, 0]) / n
    lrv = max(lrv, 1e-12)
    lam = 0.5 * (lrv - gamma0)
    sum_y2 = float(np.sum((y[:-1] - y[:-1].mean()) ** 2))
    z_tau = math.sqrt(gamma0 / lrv) * t_rho - (lam / math.sqrt(lrv * max(sum_y2, 1e-12))) * n * se_rho
    crit = _critical(deterministic, 1, n)
    return {
        "test": "phillips_perron",
        "z_tau": float(z_tau),
        "critical_5pct": crit,
        "reject_unit_root_5pct": bool(z_tau < crit),
        "observations": n,
        "lags": l,
    }


def johansen_cointegration(series_matrix: list[list[float]], lags: int = 1) -> dict:
    """Johansen trace & max-eigenvalue cointegration rank test (constant in cointegration)."""
    y = _rect_matrix(series_matrix, "Time-series matrix", max_rows=2000, max_cols=6)
    t_len, k = y.shape
    if k < 2 or t_len < 30:
        raise ValueError("Johansen test requires 2–6 series and at least 30 observations.")
    p = integer(lags, 1, 6, "VAR lag order")
    dy = np.diff(y, axis=0)
    y_lag = y[:-1]
    eff_t = len(dy) - (p - 1)
    if eff_t <= k * p + 4:
        raise ValueError("Too few observations for specified lag order.")
    dy0 = dy[p - 1:]
    y1 = y_lag[p - 1:]
    rhs = [np.ones((eff_t, 1))]
    for j in range(1, p):
        rhs.append(dy[p - 1 - j: len(dy) - j])
    z = np.hstack(rhs)
    # Residualize dy0 and y1 on z
    bz0, _, _, _ = np.linalg.lstsq(z, dy0, rcond=None)
    bz1, _, _, _ = np.linalg.lstsq(z, y1, rcond=None)
    r0 = dy0 - z @ bz0
    r1 = y1 - z @ bz1
    s00 = (r0.T @ r0) / eff_t + 1e-12 * np.eye(k)
    s11 = (r1.T @ r1) / eff_t + 1e-12 * np.eye(k)
    s01 = (r0.T @ r1) / eff_t
    s10 = s01.T

    # Symmetric generalized eigenvalue problem via Cholesky of s11
    l11 = np.linalg.cholesky(s11)
    l11_inv = np.linalg.inv(l11)
    mat = l11_inv @ s10 @ np.linalg.solve(s00, s01) @ l11_inv.T
    mat = 0.5 * (mat + mat.T)
    eigvals, eigvecs = np.linalg.eigh(mat)
    eigvals = np.clip(eigvals[::-1], 0.0, 1.0 - 1e-12)
    vecs_sorted = l11_inv.T @ eigvecs[:, ::-1]

    trace_stats = []
    max_eig_stats = []
    for r in range(k):
        tail = eigvals[r:]
        trace_stats.append(float(-eff_t * np.sum(np.log1p(-tail))))
        max_eig_stats.append(float(-eff_t * math.log1p(-eigvals[r])))

    # Osterwald-Lenum (1992) approximate 5% trace critical values for k<=6 (unrestricted constant)
    trace_crit_5pct = {1: 3.76, 2: 15.41, 3: 29.68, 4: 47.21, 5: 68.52, 6: 94.15}
    return {
        "series_count": k,
        "effective_observations": eff_t,
        "eigenvalues": eigvals.tolist(),
        "trace_statistics": trace_stats,
        "max_eigenvalue_statistics": max_eig_stats,
        "r0_trace_5pct_critical": trace_crit_5pct.get(k),
        "reject_no_cointegration_5pct": bool(trace_stats[0] > trace_crit_5pct[k]) if k in trace_crit_5pct else None,
        "first_cointegrating_vector": (vecs_sorted[:, 0] / (vecs_sorted[0, 0] if abs(vecs_sorted[0, 0]) > 1e-12 else 1.0)).tolist(),
    }


def granger_causality(x_cause: list[float], y_effect: list[float], lags: int = 2) -> dict:
    """F-test for whether lags of x_cause Granger-cause y_effect."""
    x = _data(x_cause, "Cause series", minimum=12)
    y = _data(y_effect, "Effect series", minimum=12)
    if len(x) != len(y):
        raise ValueError("Series must have equal length.")
    p = integer(lags, 1, min(12, len(y) // 4), "Lag order")
    n = len(y) - p
    target = y[p:]
    y_lags = [y[p - j: len(y) - j] for j in range(1, p + 1)]
    x_lags = [x[p - j: len(x) - j] for j in range(1, p + 1)]
    x_restricted = np.column_stack([np.ones(n)] + y_lags)
    x_full = np.column_stack([np.ones(n)] + y_lags + x_lags)
    fit_r = _fit(x_restricted, target)
    fit_f = _fit(x_full, target)
    dof_num = p
    dof_den = fit_f.degrees
    f_stat = max(0.0, ((fit_r.rss - fit_f.rss) / dof_num) / (fit_f.rss / dof_den))
    _, f_cdf, _, _, _, _ = _dist_spec("f", [dof_num, dof_den])
    p_val = 1.0 - f_cdf(f_stat)
    return {
        "lags": p,
        "f_statistic": float(f_stat),
        "df1": dof_num,
        "df2": dof_den,
        "p_value": float(p_val),
        "granger_causes_5pct": bool(p_val < 0.05),
        "assumptions": "Granger causality tests predictive precedence under linear VAR, not structural causation.",
    }


def arma_fit_forecast(values: list[float], p: int = 1, q: int = 0, d: int = 0, holdout: int = 10) -> dict:
    """Chronological ARIMA(p, d, q) fit via conditional sum-of-squares with strict holdout evaluation."""
    raw = _data(values, "Series", minimum=25)
    p_ord = integer(p, 0, 5, "AR order p")
    q_ord = integer(q, 0, 3, "MA order q")
    d_ord = integer(d, 0, 2, "Differencing order d")
    if p_ord == 0 and q_ord == 0:
        raise ValueError("Require p + q >= 1.")
    h = integer(holdout, 2, min(200, len(raw) // 3), "Holdout length")

    work = np.diff(raw, n=d_ord) if d_ord > 0 else raw.copy()
    split = len(work) - h
    train = work[:split]
    test = work[split:]
    mu = float(train.mean())
    yc = train - mu
    start = max(p_ord, q_ord)

    def css_loss(params: np.ndarray) -> float:
        ar = params[:p_ord]
        ma = params[p_ord:]
        eps = np.zeros(len(yc), dtype=float)
        sse = 0.0
        for t in range(start, len(yc)):
            ar_term = float(ar @ yc[t - p_ord: t][::-1]) if p_ord else 0.0
            ma_term = float(ma @ eps[t - q_ord: t][::-1]) if q_ord else 0.0
            e = yc[t] - (ar_term + ma_term)
            eps[t] = e
            sse += e * e
        return sse

    # Initialize AR via Yule-Walker/OLS, MA at 0
    theta = np.zeros(p_ord + q_ord, dtype=float)
    if p_ord > 0:
        design = np.column_stack([yc[start - j: len(yc) - j] for j in range(1, p_ord + 1)])
        b_ar, _, _, _ = np.linalg.lstsq(design, yc[start:], rcond=None)
        theta[:p_ord] = np.clip(b_ar, -0.95, 0.95)

    if q_ord > 0:
        # Nelder-Mead / coordinate polish on CSS
        best_val = css_loss(theta)
        step = 0.1
        for _ in range(40):
            improved = False
            for idx in range(len(theta)):
                for sgn in (-1.0, 1.0):
                    cand = theta.copy()
                    cand[idx] = max(-0.95, min(0.95, cand[idx] + sgn * step))
                    val = css_loss(cand)
                    if val < best_val:
                        best_val = val
                        theta = cand
                        improved = True
            if not improved:
                step *= 0.5
            if step < 1e-4:
                break

    ar_c = theta[:p_ord]
    ma_c = theta[p_ord:]
    # Strictly causal 1-step-ahead holdout filtering over full differenced series
    full_c = work - mu
    eps_all = np.zeros(len(full_c), dtype=float)
    preds = []
    naive = []
    for t in range(start, len(full_c)):
        ar_term = float(ar_c @ full_c[t - p_ord: t][::-1]) if p_ord else 0.0
        ma_term = float(ma_c @ eps_all[t - q_ord: t][::-1]) if q_ord else 0.0
        pred = mu + ar_term + ma_term
        eps_all[t] = work[t] - pred
        if t >= split:
            preds.append(pred)
            naive.append(work[t - 1])

    errs = np.asarray(test) - np.asarray(preds)
    n_errs = np.asarray(test) - np.asarray(naive)
    return {
        "order": [p_ord, d_ord, q_ord],
        "mean": mu,
        "ar_coefficients": ar_c.tolist(),
        "ma_coefficients": ma_c.tolist(),
        "holdout_observations": h,
        "holdout_rmse": float(np.sqrt(np.mean(errs ** 2))),
        "holdout_mae": float(np.mean(np.abs(errs))),
        "naive_holdout_rmse": float(np.sqrt(np.mean(n_errs ** 2))),
        "status": "experimental_baseline",
    }


def har_rv(realized_variances: list[float], holdout: int = 10) -> dict:
    """Corsi (2009) HAR-RV model with strictly causal chronological holdout evaluation."""
    rv = _data(realized_variances, "Realized variances", minimum=35)
    if np.any(rv <= 0):
        raise ValueError("Realized variances must be strictly positive.")
    h = integer(holdout, 2, min(200, len(rv) - 25), "Holdout length")
    rows = []
    targets = []
    for t in range(21, len(rv) - 1):
        d = rv[t]
        w = float(np.mean(rv[t - 4: t + 1]))
        m = float(np.mean(rv[t - 21: t + 1]))
        rows.append([1.0, d, w, m])
        targets.append(rv[t + 1])
    x_mat = np.asarray(rows, dtype=float)
    y_vec = np.asarray(targets, dtype=float)
    split = len(y_vec) - h
    beta, _, _, _ = np.linalg.lstsq(x_mat[:split], y_vec[:split], rcond=None)
    preds = x_mat[split:] @ beta
    errs = y_vec[split:] - preds
    naive = y_vec[split - 1: -1]
    n_errs = y_vec[split:] - naive
    return {
        "intercept": float(beta[0]),
        "beta_daily": float(beta[1]),
        "beta_weekly": float(beta[2]),
        "beta_monthly": float(beta[3]),
        "holdout_rmse": float(np.sqrt(np.mean(errs ** 2))),
        "naive_rmse": float(np.sqrt(np.mean(n_errs ** 2))),
        "next_forecast": float(np.array([1.0, rv[-1], np.mean(rv[-5:]), np.mean(rv[-22:])]) @ beta),
    }


def exponential_smoothing(values: list[float], alpha: float = 0.3, beta: float | None = None,
                          gamma: float | None = None, season_length: int | None = None, horizon: int = 5) -> dict:
    """Simple, Holt linear trend, or Holt-Winters additive seasonal smoothing."""
    y = _data(values, "Series", minimum=8)
    a = number(alpha, "Alpha")
    if not 0.0 < a < 1.0:
        raise ValueError("Alpha must lie in (0, 1).")
    h = integer(horizon, 1, 60, "Forecast horizon")

    if beta is None and gamma is None:
        level = float(y[0])
        fitted = [level]
        for val in y[1:]:
            level = a * float(val) + (1.0 - a) * level
            fitted.append(level)
        return {"model": "simple_exponential_smoothing", "fitted": fitted, "forecasts": [level] * h}

    b = number(beta, "Beta")
    if not 0.0 < b < 1.0:
        raise ValueError("Beta must lie in (0, 1).")

    if gamma is None:
        level = float(y[0])
        trend = float(y[1] - y[0])
        fitted = [level + trend]
        for val in y[1:]:
            prev_l = level
            level = a * float(val) + (1.0 - a) * (level + trend)
            trend = b * (level - prev_l) + (1.0 - b) * trend
            fitted.append(level + trend)
        forecasts = [level + (step * trend) for step in range(1, h + 1)]
        return {"model": "holt_linear", "level": level, "trend": trend, "fitted": fitted, "forecasts": forecasts}

    g = number(gamma, "Gamma")
    m = integer(season_length, 2, len(y) // 2, "Season length")
    if not 0.0 < g < 1.0:
        raise ValueError("Gamma must lie in (0, 1).")
    level = float(np.mean(y[:m]))
    trend = float(np.mean((y[m: 2 * m] - y[:m]) / m)) if len(y) >= 2 * m else 0.0
    season = [float(y[i] - level) for i in range(m)]
    fitted = []
    for t in range(len(y)):
        s_prev = season[t % m]
        prev_l = level
        level = a * (float(y[t]) - s_prev) + (1.0 - a) * (level + trend)
        trend = b * (level - prev_l) + (1.0 - b) * trend
        season[t % m] = g * (float(y[t]) - level) + (1.0 - g) * s_prev
        fitted.append(level + trend + season[t % m])
    forecasts = [level + step * trend + season[(len(y) + step - 1) % m] for step in range(1, h + 1)]
    return {"model": "holt_winters_additive", "forecasts": forecasts, "fitted": fitted}


def cusum_structural_break(values: list[float]) -> dict:
    """Brown-Durbin-Evans style mean-shift CUSUM and max-t break point detector."""
    y = _data(values, "Series", minimum=16)
    n = len(y)
    mu = float(y.mean())
    sd = float(y.std(ddof=1))
    if sd <= 0.0:
        raise ValueError("Constant series has no structural breaks.")
    cusum = np.cumsum((y - mu) / (sd * math.sqrt(n)))
    max_cusum = float(np.max(np.abs(cusum)))
    break_idx = int(np.argmax(np.abs(cusum)))
    # Approximate Brown-Durbin-Evans 5% boundary max |CUSUM| > 1.358
    return {
        "max_abs_cusum": max_cusum,
        "critical_5pct": 1.358,
        "break_detected_5pct": bool(max_cusum > 1.358),
        "most_likely_break_index": break_idx,
    }


def hurst_exponent(values: list[float], method: str = "rs") -> dict:
    """Estimate Hurst exponent H via Rescaled Range (R/S) or Detrended Fluctuation Analysis (DFA)."""
    x = _data(values, "Series", minimum=32)
    n = len(x)
    sizes = [s for s in (8, 12, 16, 24, 32, 48, 64, 96, 128, 256) if s <= n // 2]
    if len(sizes) < 3:
        sizes = [max(4, n // 8), max(6, n // 4), n // 2]

    if method == "rs":
        log_s, log_rs = [], []
        for size in sizes:
            chunks = n // size
            vals = []
            for c in range(chunks):
                seg = x[c * size: (c + 1) * size]
                dev = np.cumsum(seg - seg.mean())
                r = float(np.max(dev) - np.min(dev))
                s = float(np.std(seg, ddof=1))
                if s > 0 and r > 0:
                    vals.append(r / s)
            if vals:
                log_s.append(math.log(size))
                log_rs.append(math.log(float(np.mean(vals))))
        slope = float(np.polyfit(log_s, log_rs, 1)[0])
        return {"method": "rescaled_range", "hurst_exponent": slope, "regime_hint": "persistent" if slope > 0.55 else "mean_reverting" if slope < 0.45 else "random_walk_like"}

    if method == "dfa":
        profile = np.cumsum(x - x.mean())
        log_s, log_f = [], []
        for size in sizes:
            chunks = n // size
            fluct = []
            t_idx = np.arange(size, dtype=float)
            for c in range(chunks):
                seg = profile[c * size: (c + 1) * size]
                coef = np.polyfit(t_idx, seg, 1)
                trend = np.polyval(coef, t_idx)
                fluct.append(float(np.sqrt(np.mean((seg - trend) ** 2))))
            if fluct and np.mean(fluct) > 0:
                log_s.append(math.log(size))
                log_f.append(math.log(float(np.mean(fluct))))
        slope = float(np.polyfit(log_s, log_f, 1)[0])
        return {"method": "dfa", "hurst_exponent": slope}

    raise ValueError("Hurst method must be 'rs' or 'dfa'.")


def causal_panel_methods(method: str, **kwargs) -> dict:
    """Difference-in-Differences (DiD) and Two-Stage Least Squares (2SLS) IV estimator."""
    if method == "diff_in_diff":
        y = np.asarray(series(kwargs.get("outcomes"), "Outcomes", 8), dtype=float)
        treat = np.asarray(series(kwargs.get("treated"), "Treated indicator", len(y)), dtype=float)
        post = np.asarray(series(kwargs.get("post"), "Post indicator", len(y)), dtype=float)
        if len(treat) != len(y) or len(post) != len(y):
            raise ValueError("All DiD vectors must match length.")
        inter = treat * post
        x_mat = np.column_stack((np.ones(len(y)), treat, post, inter))
        fit = _fit(x_mat, y)
        se = math.sqrt(fit.bread[3, 3] * fit.rss / fit.degrees) / fit.scales[3]
        t_stat = float(fit.coefficients[3] / se)
        _, t_cdf, _, _, _, _ = _dist_spec("student_t", [fit.degrees])
        return {
            "method": "diff_in_diff",
            "att_estimate": float(fit.coefficients[3]),
            "standard_error": se,
            "t_statistic": t_stat,
            "p_value": 2.0 * (1.0 - t_cdf(abs(t_stat))),
        }

    if method == "two_stage_ls":
        y = np.asarray(series(kwargs.get("outcome"), "Outcome y", 10), dtype=float)
        endog = np.asarray(series(kwargs.get("endogenous"), "Endogenous x", len(y)), dtype=float)
        inst = _rect_matrix(kwargs.get("instruments"), "Instruments Z", max_rows=len(y), max_cols=16)
        if inst.shape[0] != len(y):
            raise ValueError("Instruments must match outcome length.")
        z_mat = np.column_stack((np.ones(len(y)), inst))
        if kwargs.get("controls") is not None:
            ctrl = _rect_matrix(kwargs["controls"], "Exogenous controls", max_rows=len(y), max_cols=16)
            z_mat = np.column_stack((z_mat, ctrl))
            x_full = np.column_stack((np.ones(len(y)), endog, ctrl))
        else:
            x_full = np.column_stack((np.ones(len(y)), endog))

        b1, _, _, _ = np.linalg.lstsq(z_mat, endog, rcond=None)
        x_hat = z_mat @ b1
        x_hat_mat = x_full.copy()
        x_hat_mat[:, 1] = x_hat
        b2, _, _, _ = np.linalg.lstsq(x_hat_mat, y, rcond=None)
        resid = y - x_full @ b2
        sigma2 = float(resid @ resid) / max(1, len(y) - x_full.shape[1])
        cov_b = sigma2 * np.linalg.inv(x_hat_mat.T @ x_hat_mat + 1e-12 * np.eye(x_hat_mat.shape[1]))
        se = math.sqrt(float(cov_b[1, 1]))
        # First-stage F-stat on instruments
        r1 = endog - x_hat
        tss1 = float(np.sum((endog - endog.mean()) ** 2))
        r2_fs = 1.0 - float(r1 @ r1) / max(tss1, 1e-12)
        k_z = inst.shape[1]
        f_fs = (r2_fs / k_z) / max(1e-12, (1.0 - r2_fs) / max(1, len(y) - z_mat.shape[1]))
        return {
            "method": "two_stage_ls",
            "endogenous_coefficient": float(b2[1]),
            "standard_error": se,
            "first_stage_f": float(f_fs),
            "weak_instrument_warning": bool(f_fs < 10.0),
        }

    raise ValueError("Method must be 'diff_in_diff' or 'two_stage_ls'.")


def sarimax_fit_forecast(
    values: list[float],
    p: int = 1,
    d: int = 0,
    seasonal_p: int = 0,
    season_len: int = 4,
    exog: list[list[float]] | None = None,
    holdout: int = 8,
) -> dict:
    """Chronological SARIMA(p,d,0)x(P,0,0)_s with optional exogenous regressors X (SARIMAX/ARIMAX)."""
    y_raw = _data(values, "Series", minimum=20)
    p_ord = integer(p, 0, 6, "AR order p")
    d_ord = integer(d, 0, 2, "Diff order d")
    sp_ord = integer(seasonal_p, 0, 2, "Seasonal AR order P")
    s_len = integer(season_len, 2, 24, "Season length")
    h = integer(holdout, 2, min(100, len(y_raw) // 3), "Holdout")

    y_work = np.diff(y_raw, n=d_ord) if d_ord > 0 else y_raw.copy()
    ex_mat = _rect_matrix(exog, "Exogenous X", max_rows=len(y_raw), max_cols=8) if exog is not None else None
    if ex_mat is not None:
        if ex_mat.shape[0] != len(y_raw):
            raise ValueError("Exogenous rows must match series length.")
        ex_work = ex_mat[d_ord:]
    else:
        ex_work = None

    max_lag = max(p_ord, sp_ord * s_len, 1)
    if len(y_work) - h <= max_lag + 4:
        raise ValueError("Series too short for specified seasonal/AR lags and holdout.")
    split = len(y_work) - h

    def build_row(t_idx: int) -> list[float]:
        row = [1.0]
        for j in range(1, p_ord + 1):
            row.append(float(y_work[t_idx - j]))
        for j in range(1, sp_ord + 1):
            row.append(float(y_work[t_idx - j * s_len]))
        if ex_work is not None:
            row.extend(ex_work[t_idx].tolist())
        return row

    x_train = np.asarray([build_row(t) for t in range(max_lag, split)], dtype=float)
    y_train = y_work[max_lag:split]
    beta, _, _, _ = np.linalg.lstsq(x_train, y_train, rcond=None)
    preds = [float(np.asarray(build_row(t)) @ beta) for t in range(split, len(y_work))]
    errs = y_work[split:] - np.asarray(preds)
    naive = y_work[split - 1: -1]
    return {
        "order": [p_ord, d_ord, 0],
        "seasonal_ar": [sp_ord, s_len],
        "has_exog": ex_work is not None,
        "coefficients": beta.tolist(),
        "holdout_rmse": float(np.sqrt(np.mean(errs ** 2))),
        "naive_holdout_rmse": float(np.sqrt(np.mean((y_work[split:] - naive) ** 2))),
        "forecasts_holdout": preds,
    }


def vecm_fit(series_matrix: list[list[float]], lags: int = 1) -> dict:
    """Estimate Vector Error Correction Model (VECM) rank=1 using Johansen cointegrating vector."""
    joh = johansen_cointegration(series_matrix, lags=lags)
    y = _rect_matrix(series_matrix, "Time-series matrix", max_rows=2000, max_cols=6)
    dy = np.diff(y, axis=0)
    beta = np.asarray(joh["first_cointegrating_vector"], dtype=float)
    ect = y[:-1] @ beta
    p = integer(lags, 1, 6, "Lags")
    start = p - 1
    eff_t = len(dy) - start
    cols = [np.ones((eff_t, 1)), ect[start:, None]]
    for j in range(1, p):
        cols.append(dy[start - j: len(dy) - j])
    design = np.hstack(cols)
    coef, _, _, _ = np.linalg.lstsq(design, dy[start:], rcond=None)
    return {
        "cointegrating_vector_beta": beta.tolist(),
        "error_correction_speeds_alpha": coef[1].tolist(),
        "intercepts": coef[0].tolist(),
        "effective_observations": eff_t,
    }


def figarch_filter(returns: list[float], omega: float = 1e-5, phi: float = 0.2,
                   d_frac: float = 0.4, beta: float = 0.3, truncation: int = 30) -> dict:
    """FIGARCH(1, d, 1) fractional long-memory conditional variance filter."""
    r = _data(returns, "Returns", minimum=25)
    om = positive(omega, "omega")
    ph = number(phi, "phi")
    d = number(d_frac, "Fractional differencing d")
    be = number(beta, "beta")
    if not (0.0 < d < 1.0 and 0.0 <= be < 1.0 and -0.9 <= ph <= 0.9):
        raise ValueError("Require 0 < d < 1, 0 <= beta < 1, |phi| <= 0.9.")
    trunc = integer(truncation, 10, 80, "Truncation lag")
    # Expansion weights (1 - L)^d = 1 - sum_{k>=1} pi_k L^k, pi_k = pi_{k-1} * (k - 1 - d) / k
    pi = np.zeros(trunc + 1, dtype=float)
    pi[1] = d
    for k in range(2, trunc + 1):
        pi[k] = pi[k - 1] * (k - 1.0 - d) / k
    # lambda(L) = 1 - (1 - beta L)^{-1} (1 - phi L) (1 - L)^d
    # Compute recursive impulse weights lam_k >= 0
    lam = np.zeros(trunc + 1, dtype=float)
    lam[1] = ph - be + d
    for k in range(2, trunc + 1):
        lam[k] = be * lam[k - 1] + (pi[k] - ph * pi[k - 1])
    lam = np.maximum(lam, 0.0)
    lam_sum = float(np.sum(lam[1:]))
    r2 = r * r
    init_var = float(np.mean(r2[:min(10, len(r2))]))
    h = np.empty(len(r), dtype=float)
    const = om / max(1.0 - be, 1e-6)
    for t in range(len(r)):
        acc = const
        for k in range(1, trunc + 1):
            r_lag = r2[t - k] if t - k >= 0 else init_var
            acc += lam[k] * r_lag
        h[t] = max(1e-12, acc)
    return {
        "model": "figarch_1_d_1",
        "d_frac": d,
        "truncation": trunc,
        "lag_weights_sum": lam_sum,
        "conditional_variances": h.tolist(),
        "next_variance_forecast": float(const + sum(lam[k] * r2[-k] for k in range(1, min(trunc, len(r2)) + 1))),
    }


def ekf_ukf_filter(observations: list[float], state_expr: str = "0.95*x", obs_expr: str = "x",
                   q_var: float = 0.05, r_var: float = 0.2, x0: float = 0.0, method: str = "ukf") -> dict:
    """1D Extended Kalman Filter (EKF) or Unscented Kalman Filter (UKF)."""
    from core.quant_core_math import _Dual, _eval_ast, _parse_expr
    ys = _data(observations, "Observations", minimum=4)
    qv = positive(q_var, "Process variance Q")
    rv = positive(r_var, "Observation variance R")
    f_node = _parse_expr(state_expr)
    h_node = _parse_expr(obs_expr)

    def f_eval(x: float) -> tuple[float, float]:
        res = _eval_ast(f_node, {"x": _Dual(x, 1.0)})
        return (float(res.val), float(res.der)) if isinstance(res, _Dual) else (float(res), 0.0)

    def h_eval(x: float) -> tuple[float, float]:
        res = _eval_ast(h_node, {"x": _Dual(x, 1.0)})
        return (float(res.val), float(res.der)) if isinstance(res, _Dual) else (float(res), 0.0)

    x_est = float(x0)
    p_est = 1.0
    states = []
    if method == "ekf":
        for y in ys:
            xp, f_jac = f_eval(x_est)
            pp = f_jac * p_est * f_jac + qv
            yp, h_jac = h_eval(xp)
            s_inn = h_jac * pp * h_jac + rv
            k_gain = pp * h_jac / s_inn
            x_est = xp + k_gain * (float(y) - yp)
            p_est = (1.0 - k_gain * h_jac) * pp
            states.append(x_est)
    elif method == "ukf":
        kappa = 2.0
        w0 = kappa / (1.0 + kappa)
        wi = 0.5 / (1.0 + kappa)
        weights = np.array([w0, wi, wi])
        for y in ys:
            sig = math.sqrt((1.0 + kappa) * max(p_est, 1e-12))
            pts = np.array([x_est, x_est + sig, x_est - sig])
            f_pts = np.array([f_eval(float(pt))[0] for pt in pts])
            xp = float(weights @ f_pts)
            pp = float(weights @ ((f_pts - xp) ** 2)) + qv
            sig_p = math.sqrt((1.0 + kappa) * max(pp, 1e-12))
            pts_p = np.array([xp, xp + sig_p, xp - sig_p])
            y_pts = np.array([h_eval(float(pt))[0] for pt in pts_p])
            yp = float(weights @ y_pts)
            pyy = float(weights @ ((y_pts - yp) ** 2)) + rv
            pxy = float(weights @ ((pts_p - xp) * (y_pts - yp)))
            k_gain = pxy / pyy
            x_est = xp + k_gain * (float(y) - yp)
            p_est = max(1e-10, pp - k_gain * pyy * k_gain)
            states.append(x_est)
    else:
        raise ValueError("Filter method must be 'ekf' or 'ukf'.")
    return {"method": method, "filtered_states": states, "final_variance": p_est}


def seasonal_decompose(values: list[float], period: int = 4, model: str = "additive") -> dict:
    """Classical moving-average seasonal decomposition into trend, seasonal, and residual."""
    y = _data(values, "Series", minimum=8)
    m = integer(period, 2, len(y) // 2, "Seasonal period")
    if model not in {"additive", "multiplicative"}:
        raise ValueError("Model must be 'additive' or 'multiplicative'.")
    if model == "multiplicative" and np.any(y <= 0):
        raise ValueError("Multiplicative decomposition requires positive values.")
    trend = np.full(len(y), np.nan)
    half = m // 2
    for t in range(half, len(y) - half):
        if m % 2 == 1:
            trend[t] = float(np.mean(y[t - half: t + half + 1]))
        else:
            win = y[t - half: t + half + 1]
            trend[t] = float((0.5 * win[0] + np.sum(win[1:-1]) + 0.5 * win[-1]) / m)
    detrended = (y - trend) if model == "additive" else (y / trend)
    seas_avg = np.zeros(m, dtype=float)
    for k in range(m):
        vals = detrended[k::m]
        vals = vals[~np.isnan(vals)]
        seas_avg[k] = float(np.mean(vals)) if len(vals) else (0.0 if model == "additive" else 1.0)
    if model == "additive":
        seas_avg -= float(np.mean(seas_avg))
    else:
        seas_avg /= max(float(np.mean(seas_avg)), 1e-12)
    seasonal = np.array([seas_avg[t % m] for t in range(len(y))])
    resid = (y - trend - seasonal) if model == "additive" else (y / (trend * seasonal))
    return {
        "model": model,
        "period": m,
        "trend": [None if np.isnan(v) else float(v) for v in trend],
        "seasonal": seasonal.tolist(),
        "residual": [None if np.isnan(v) else float(v) for v in resid],
    }


def dynamic_factor_extract(panel_matrix: list[list[float]], n_factors: int = 1) -> dict:
    """Extract latent dynamic factors via PCA and fit AR(1)/VAR(1) factor transition."""
    x = _rect_matrix(panel_matrix, "Panel (T x N)", max_rows=1000, max_cols=32)
    t_len, n_vars = x.shape
    if t_len < 12 or n_vars < 2:
        raise ValueError("Dynamic factor model requires T >= 12 and N >= 2.")
    k = integer(n_factors, 1, min(4, n_vars), "n_factors")
    xc = (x - x.mean(axis=0)) / np.where(x.std(axis=0) == 0, 1.0, x.std(axis=0))
    u, s, vh = np.linalg.svd(xc, full_matrices=False)
    factors = u[:, :k] * s[:k]
    f_prev = np.column_stack((np.ones(t_len - 1), factors[:-1]))
    trans, _, _, _ = np.linalg.lstsq(f_prev, factors[1:], rcond=None)
    return {
        "n_factors": k,
        "loadings": vh[:k].tolist(),
        "factor_series": factors.tolist(),
        "transition_matrix": trans[1:].T.tolist(),
        "explained_variance_ratio": ((s[:k] ** 2) / np.sum(s ** 2)).tolist(),
    }
