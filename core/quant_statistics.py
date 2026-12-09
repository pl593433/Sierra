"""Extended statistical inference, regularized/GLM/robust/quantile regressions, and resampling."""

from __future__ import annotations

import math
from statistics import NormalDist

import numpy as np

from core.financial_analysis import number, series
from core.financial_distributions import bounded, integer, positive
from core.financial_statistics import _design, _matrix, _ranks, _vector
from core.quant_probability import _dist_spec

_NORMAL = NormalDist()


def robust_stats(values: list[float], trim_proportion: float = 0.1) -> dict:
    """MAD, normalized MAD, trimmed mean, winsorized mean, and quartiles."""
    x = np.sort(_vector(values, minimum=4))
    tp = number(trim_proportion, "Trim proportion")
    if not 0.0 <= tp < 0.45:
        raise ValueError("Trim proportion must lie in [0, 0.45).")
    med = float(np.median(x))
    mad = float(np.median(np.abs(x - med)))
    q1, q3 = np.quantile(x, [0.25, 0.75])
    k = int(math.floor(tp * len(x)))
    trimmed = x[k: len(x) - k] if k > 0 else x
    wins = x.copy()
    if k > 0:
        wins[:k] = x[k]
        wins[-k:] = x[-k - 1]
    return {
        "observations": len(x),
        "median": med,
        "mad": mad,
        "normalized_mad": 1.4826 * mad,
        "q1": float(q1),
        "q3": float(q3),
        "iqr": float(q3 - q1),
        "trimmed_mean": float(trimmed.mean()),
        "winsorized_mean": float(wins.mean()),
    }


def hypothesis_test(test: str, **kwargs) -> dict:
    """Parametric and nonparametric hypothesis tests with exact p-values."""
    if test == "one_sample_t":
        x = _vector(kwargs.get("values"), minimum=2)
        mu0 = bounded(kwargs.get("null_mean", 0.0), "Null mean")
        sd = float(np.std(x, ddof=1))
        if sd == 0.0:
            raise ValueError("Sample standard deviation is zero.")
        n = len(x)
        se = sd / math.sqrt(n)
        t_stat = (float(x.mean()) - mu0) / se
        _, t_cdf, _, _, _, _ = _dist_spec("student_t", [n - 1])
        p_val = 2.0 * (1.0 - t_cdf(abs(t_stat)))
        return {"test": test, "t_statistic": t_stat, "df": n - 1, "two_sided_p": p_val, "mean": float(x.mean())}

    if test == "two_sample_t":
        x = _vector(kwargs.get("values"), "First sample", 2)
        y = _vector(kwargs.get("paired_values"), "Second sample", 2)
        equal_var = bool(kwargs.get("equal_var", False))
        vx, vy = float(np.var(x, ddof=1)), float(np.var(y, ddof=1))
        nx, ny = len(x), len(y)
        if equal_var:
            sp2 = ((nx - 1) * vx + (ny - 1) * vy) / (nx + ny - 2)
            se = math.sqrt(sp2 * (1.0 / nx + 1.0 / ny))
            df = float(nx + ny - 2)
        else:
            sx, sy = vx / nx, vy / ny
            se = math.sqrt(sx + sy)
            df = (sx + sy) ** 2 / (sx * sx / (nx - 1) + sy * sy / (ny - 1))
        if se == 0.0:
            raise ValueError("Pooled standard error is zero.")
        t_stat = float(x.mean() - y.mean()) / se
        _, t_cdf, _, _, _, _ = _dist_spec("student_t", [df])
        p_val = 2.0 * (1.0 - t_cdf(abs(t_stat)))
        return {"test": "welch_t" if not equal_var else "student_t", "t_statistic": t_stat, "df": df, "two_sided_p": p_val}

    if test == "paired_t":
        x = _vector(kwargs.get("values"), "First sample", 2)
        y = _vector(kwargs.get("paired_values"), "Second sample", 2)
        if len(x) != len(y):
            raise ValueError("Paired samples must have equal length.")
        return hypothesis_test("one_sample_t", values=(x - y).tolist(), null_mean=0.0) | {"test": "paired_t"}

    if test == "f_variance_ratio":
        x = _vector(kwargs.get("values"), "First sample", 2)
        y = _vector(kwargs.get("paired_values"), "Second sample", 2)
        vx, vy = float(np.var(x, ddof=1)), float(np.var(y, ddof=1))
        if vy == 0.0:
            raise ValueError("Second sample variance is zero.")
        f_stat = vx / vy
        _, f_cdf, _, _, _, _ = _dist_spec("f", [len(x) - 1, len(y) - 1])
        cdf_val = f_cdf(f_stat)
        p_val = min(1.0, 2.0 * min(cdf_val, 1.0 - cdf_val))
        return {"test": test, "f_statistic": f_stat, "df1": len(x) - 1, "df2": len(y) - 1, "two_sided_p": p_val}

    if test == "one_way_anova":
        groups = kwargs.get("groups")
        if not isinstance(groups, list) or len(groups) < 2:
            raise ValueError("Supply at least 2 groups for one-way ANOVA.")
        vecs = [_vector(g, "Group", 2) for g in groups]
        all_vals = np.concatenate(vecs)
        grand = float(all_vals.mean())
        ss_between = sum(len(g) * ((float(g.mean()) - grand) ** 2) for g in vecs)
        ss_within = sum(float(np.sum((g - g.mean()) ** 2)) for g in vecs)
        df_b = len(vecs) - 1
        df_w = len(all_vals) - len(vecs)
        if ss_within <= 0.0:
            raise ValueError("Within-group variance is zero.")
        f_stat = (ss_between / df_b) / (ss_within / df_w)
        _, f_cdf, _, _, _, _ = _dist_spec("f", [df_b, df_w])
        return {"test": test, "f_statistic": f_stat, "df_between": df_b, "df_within": df_w, "p_value": 1.0 - f_cdf(f_stat)}

    if test == "chi_square_gof":
        obs = np.asarray(series(kwargs.get("observed"), "Observed counts", 2), dtype=float)
        exp = np.asarray(series(kwargs.get("expected"), "Expected counts", 2), dtype=float)
        if len(obs) != len(exp) or np.any(obs < 0) or np.any(exp <= 0):
            raise ValueError("Matched non-negative observed and positive expected counts required.")
        stat = float(np.sum(((obs - exp) ** 2) / exp))
        df = len(obs) - 1
        _, c_cdf, _, _, _, _ = _dist_spec("chi_square", [df])
        return {"test": test, "chi_square": stat, "df": df, "p_value": 1.0 - c_cdf(stat)}

    if test == "jarque_bera":
        x = _vector(kwargs.get("values"), minimum=8)
        n = len(x)
        c = x - x.mean()
        m2 = float(np.mean(c ** 2))
        if m2 <= 0.0:
            raise ValueError("Constant series has zero variance.")
        skew = float(np.mean(c ** 3)) / (m2 ** 1.5)
        kurt = float(np.mean(c ** 4)) / (m2 ** 2)
        jb = (n / 6.0) * (skew * skew + 0.25 * ((kurt - 3.0) ** 2))
        _, c_cdf, _, _, _, _ = _dist_spec("chi_square", [2])
        return {"test": test, "jb_statistic": jb, "skewness": skew, "kurtosis": kurt, "p_value": 1.0 - c_cdf(jb)}

    if test == "mann_whitney_u":
        x = _vector(kwargs.get("values"), "First sample", 3)
        y = _vector(kwargs.get("paired_values"), "Second sample", 3)
        merged = np.concatenate((x, y))
        ranks = _ranks(merged)
        nx, ny = len(x), len(y)
        r1 = float(np.sum(ranks[:nx]))
        u1 = r1 - nx * (nx + 1) / 2.0
        u2 = nx * ny - u1
        u = min(u1, u2)
        mu_u = nx * ny / 2.0
        _, counts = np.unique(merged, return_counts=True)
        n_tot = nx + ny
        tie_corr = float(np.sum(counts ** 3 - counts)) / (n_tot * (n_tot - 1))
        sd_u = math.sqrt((nx * ny / 12.0) * ((n_tot + 1) - tie_corr))
        if sd_u == 0.0:
            raise ValueError("Zero variance under tie structure.")
        z = (u - mu_u) / sd_u
        return {"test": test, "u_statistic": u, "z": z, "two_sided_p": math.erfc(abs(z) / math.sqrt(2.0))}

    raise ValueError("Unsupported hypothesis test.")


def regularized_regression(
    target: list[float],
    features: list[list[float]],
    method: str = "ridge",
    alpha: float = 1.0,
    l1_ratio: float = 0.5,
    max_iter: int = 1000,
) -> dict:
    """Ridge, Lasso, or Elastic Net linear regression via closed-form or coordinate descent."""
    y = _vector(target, "Target", 4)
    x_raw = _matrix(features, "Features", max_rows=5000, max_cols=32)
    if x_raw.shape[0] != len(y):
        raise ValueError("Feature rows must match target length.")
    lam = number(alpha, "Regularization alpha")
    if lam < 0:
        raise ValueError("Regularization alpha must be non-negative.")

    x_mean = x_raw.mean(axis=0)
    y_mean = float(y.mean())
    x_std = np.std(x_raw, axis=0)
    x_std = np.where(x_std == 0, 1.0, x_std)
    xs = (x_raw - x_mean) / x_std
    yc = y - y_mean
    n, p = xs.shape

    if method == "ridge":
        w_std = np.linalg.solve(xs.T @ xs + lam * np.eye(p), xs.T @ yc)
        iters, converged = 1, True
    elif method in {"lasso", "elastic_net"}:
        ratio = 1.0 if method == "lasso" else number(l1_ratio, "l1_ratio")
        if not 0.0 <= ratio <= 1.0:
            raise ValueError("l1_ratio must lie in [0, 1].")
        l1 = n * lam * ratio
        l2 = n * lam * (1.0 - ratio)
        w_std = np.zeros(p, dtype=float)
        col_norm = np.sum(xs * xs, axis=0) + l2
        converged = False
        iters = 0
        for it in range(1, max_iter + 1):
            iters = it
            w_old = w_std.copy()
            r = yc - xs @ w_std
            for j in range(p):
                r += xs[:, j] * w_std[j]
                rho = float(xs[:, j] @ r)
                if rho > l1:
                    w_std[j] = (rho - l1) / col_norm[j]
                elif rho < -l1:
                    w_std[j] = (rho + l1) / col_norm[j]
                else:
                    w_std[j] = 0.0
                r -= xs[:, j] * w_std[j]
            if np.max(np.abs(w_std - w_old)) < 1e-7:
                converged = True
                break
    else:
        raise ValueError("Method must be ridge, lasso, or elastic_net.")

    coef = w_std / x_std
    intercept = y_mean - float(x_mean @ coef)
    pred = intercept + x_raw @ coef
    resid = y - pred
    tss = float(np.sum(yc * yc))
    rss = float(resid @ resid)
    return {
        "method": method,
        "alpha": lam,
        "intercept": intercept,
        "coefficients": coef.tolist(),
        "rmse": math.sqrt(rss / n),
        "r_squared": 1.0 - rss / tss if tss > 0 else None,
        "iterations": iters,
        "converged": converged,
    }


def logistic_regression(
    target: list[float],
    features: list[list[float]],
    l2: float = 1e-4,
    max_iter: int = 100,
) -> dict:
    """Binary logistic regression via regularized Newton-IRLS."""
    y = _vector(target, "Binary target", 6)
    if np.any((y != 0) & (y != 1)):
        raise ValueError("Logistic regression requires binary 0/1 target labels.")
    design = _design(features, len(y))
    reg = number(l2, "L2 penalty")
    if reg < 0:
        raise ValueError("L2 penalty must be non-negative.")

    beta = np.zeros(design.shape[1], dtype=float)
    pen = np.eye(design.shape[1]) * reg
    pen[0, 0] = 0.0
    converged = False
    iters = 0
    for it in range(1, max_iter + 1):
        iters = it
        logits = np.clip(design @ beta, -30.0, 30.0)
        probs = 1.0 / (1.0 + np.exp(-logits))
        w = np.maximum(probs * (1.0 - probs), 1e-8)
        grad = design.T @ (probs - y) + pen @ beta
        hess = (design.T * w) @ design + pen
        step = np.linalg.solve(hess, grad)
        beta_new = beta - step
        if np.max(np.abs(step)) < 1e-8:
            beta = beta_new
            converged = True
            break
        beta = beta_new

    probs = 1.0 / (1.0 + np.exp(-np.clip(design @ beta, -30.0, 30.0)))
    eps = 1e-12
    log_loss = -float(np.mean(y * np.log(np.clip(probs, eps, 1 - eps)) + (1 - y) * np.log(np.clip(1 - probs, eps, 1 - eps))))
    acc = float(np.mean((probs >= 0.5) == (y == 1)))
    return {
        "intercept": float(beta[0]),
        "coefficients": beta[1:].tolist(),
        "log_loss": log_loss,
        "accuracy": acc,
        "probabilities": probs.tolist(),
        "iterations": iters,
        "converged": converged,
    }


def quantile_regression(target: list[float], features: list[list[float]], tau: float = 0.5, max_iter: int = 100) -> dict:
    """Linear quantile regression via iteratively reweighted least squares (IRLS)."""
    y = _vector(target, "Target", 6)
    design = _design(features, len(y))
    q = number(tau, "Quantile tau")
    if not 0.0 < q < 1.0:
        raise ValueError("Quantile tau must lie strictly in (0, 1).")
    beta, _, _, _ = np.linalg.lstsq(design, y, rcond=None)
    converged = False
    iters = 0
    for it in range(1, max_iter + 1):
        iters = it
        r = y - design @ beta
        abs_r = np.maximum(np.abs(r), 1e-6)
        w = np.where(r >= 0, q, 1.0 - q) / abs_r
        xt_w = design.T * w
        beta_new = np.linalg.solve(xt_w @ design + 1e-10 * np.eye(design.shape[1]), xt_w @ y)
        if np.max(np.abs(beta_new - beta)) < 1e-6:
            beta = beta_new
            converged = True
            break
        beta = beta_new
    r = y - design @ beta
    pinball = float(np.mean(np.maximum(q * r, (q - 1.0) * r)))
    return {
        "tau": q,
        "intercept": float(beta[0]),
        "coefficients": beta[1:].tolist(),
        "pinball_loss": pinball,
        "iterations": iters,
        "converged": converged,
    }


def huber_regression(target: list[float], features: list[list[float]], epsilon: float = 1.35, max_iter: int = 100) -> dict:
    """Huber M-estimator robust linear regression via IRLS."""
    y = _vector(target, "Target", 6)
    design = _design(features, len(y))
    eps = positive(epsilon, "Huber threshold")
    beta, _, _, _ = np.linalg.lstsq(design, y, rcond=None)
    converged = False
    iters = 0
    for it in range(1, max_iter + 1):
        iters = it
        r = y - design @ beta
        scale = max(1.4826 * float(np.median(np.abs(r - np.median(r)))), 1e-6)
        u = np.abs(r) / scale
        w = np.where(u <= eps, 1.0, eps / u)
        xt_w = design.T * w
        beta_new = np.linalg.solve(xt_w @ design + 1e-10 * np.eye(design.shape[1]), xt_w @ y)
        if np.max(np.abs(beta_new - beta)) < 1e-7:
            beta = beta_new
            converged = True
            break
        beta = beta_new
    return {
        "epsilon": eps,
        "intercept": float(beta[0]),
        "coefficients": beta[1:].tolist(),
        "iterations": iters,
        "converged": converged,
    }


def regression_diagnostics_ext(target: list[float], features: list[list[float]]) -> dict:
    """VIF multicollinearity, Breusch-Pagan heteroskedasticity, and Jarque-Bera residual check."""
    y = _vector(target, "Target", 8)
    x_raw = _matrix(features, "Features", max_rows=5000, max_cols=16)
    design = _design(features, len(y))
    beta, _, _, _ = np.linalg.lstsq(design, y, rcond=None)
    resid = y - design @ beta

    # VIF per column
    vifs = []
    if x_raw.shape[1] == 1:
        vifs = [1.0]
    else:
        for j in range(x_raw.shape[1]):
            xj = x_raw[:, j]
            others = np.column_stack((np.ones(len(y)), np.delete(x_raw, j, axis=1)))
            b_j, _, _, _ = np.linalg.lstsq(others, xj, rcond=None)
            r_j = xj - others @ b_j
            tss_j = float(np.sum((xj - xj.mean()) ** 2))
            r2_j = 1.0 - float(r_j @ r_j) / tss_j if tss_j > 0 else 1.0
            vifs.append(1.0 / max(1e-12, 1.0 - r2_j))

    # Breusch-Pagan test: regress squared residuals on design
    r2_sq = resid * resid
    b_bp, _, _, _ = np.linalg.lstsq(design, r2_sq, rcond=None)
    pred_bp = design @ b_bp
    tss_bp = float(np.sum((r2_sq - r2_sq.mean()) ** 2))
    ess_bp = float(np.sum((pred_bp - r2_sq.mean()) ** 2))
    bp_stat = len(y) * (ess_bp / tss_bp) if tss_bp > 0 else 0.0
    df_bp = x_raw.shape[1]
    _, c_cdf, _, _, _, _ = _dist_spec("chi_square", [df_bp])
    bp_p = 1.0 - c_cdf(bp_stat)
    jb = hypothesis_test("jarque_bera", values=resid.tolist())
    return {
        "vif": vifs,
        "breusch_pagan_lm": bp_stat,
        "breusch_pagan_p": bp_p,
        "residual_jarque_bera_p": jb["p_value"],
    }


def block_bootstrap(values: list[float], block_length: int = 5, repetitions: int = 500,
                    confidence: float = 0.95, seed: int = 0) -> dict:
    """Moving-block bootstrap confidence interval for dependent time series."""
    x = _vector(values, "Series", 6)
    bl = integer(block_length, 1, len(x) // 2, "Block length")
    reps = integer(repetitions, 20, 5000, "Repetitions")
    conf = number(confidence, "Confidence")
    if not 0.5 < conf < 1.0:
        raise ValueError("Confidence must lie in (0.5, 1).")
    rng = np.random.default_rng(integer(seed, 0, 2**32 - 1, "Seed"))
    n_blocks = math.ceil(len(x) / bl)
    max_start = len(x) - bl
    means = np.empty(reps, dtype=float)
    for r in range(reps):
        starts = rng.integers(0, max_start + 1, size=n_blocks)
        sample = np.concatenate([x[s: s + bl] for s in starts])[:len(x)]
        means[r] = float(sample.mean())
    tail = (1.0 - conf) / 2.0
    return {
        "sample_mean": float(x.mean()),
        "block_length": bl,
        "percentile_interval": np.quantile(means, [tail, 1.0 - tail]).tolist(),
        "bootstrap_se": float(np.std(means, ddof=1)),
        "seed": seed,
    }


def jackknife(values: list[float]) -> dict:
    """Leave-one-out jackknife bias and standard error of the sample mean."""
    x = _vector(values, "Sample", 3)
    n = len(x)
    total = float(x.sum())
    loo = (total - x) / (n - 1)
    j_mean = float(loo.mean())
    se = math.sqrt(((n - 1) / n) * float(np.sum((loo - j_mean) ** 2)))
    return {"sample_mean": float(x.mean()), "jackknife_mean": j_mean, "jackknife_se": se}


def kde_evaluate(values: list[float], query_points: list[float], bandwidth: float | None = None) -> dict:
    """Gaussian Kernel Density Estimation with Silverman's rule-of-thumb fallback."""
    x = _vector(values, "Observations", 3)
    q = _vector(query_points, "Query points", 1)
    sd = float(np.std(x, ddof=1))
    iqr = float(np.quantile(x, 0.75) - np.quantile(x, 0.25))
    scale = min(sd, iqr / 1.34) if iqr > 0 else sd
    if scale <= 0:
        raise ValueError("Observations have zero spread for KDE.")
    bw = positive(bandwidth, "Bandwidth") if bandwidth is not None else 0.9 * scale * (len(x) ** (-0.2))
    diffs = (q[:, None] - x[None, :]) / bw
    dens = np.mean(np.exp(-0.5 * diffs * diffs), axis=1) / (bw * math.sqrt(2.0 * math.pi))
    return {"bandwidth": bw, "query_points": q.tolist(), "densities": dens.tolist()}


def sample_size_power(effect_size: float, alpha: float = 0.05, power: float = 0.8, two_sided: bool = True) -> dict:
    """Required per-group sample size for two-sample normal mean comparison."""
    d = positive(abs(effect_size), "Standardized effect size |d|")
    a = number(alpha, "Alpha")
    pwr = number(power, "Power")
    if not 0.0 < a < 0.5 or not 0.5 < pwr < 1.0:
        raise ValueError("Require 0 < alpha < 0.5 and 0.5 < power < 1.")
    za = _NORMAL.inv_cdf(1.0 - a / (2.0 if two_sided else 1.0))
    zb = _NORMAL.inv_cdf(pwr)
    n_per_group = math.ceil(2.0 * (((za + zb) / d) ** 2))
    return {"effect_size": d, "alpha": a, "power": pwr, "two_sided": bool(two_sided), "n_per_group": n_per_group}


def polynomial_regression(target: list[float], x_values: list[float], degree: int = 2) -> dict:
    """Polynomial OLS regression y = b0 + b1 x + ... + bd x^d."""
    y = _vector(target, "Target", 4)
    x = _vector(x_values, "x_values", len(y))
    if len(x) != len(y):
        raise ValueError("x_values and target length mismatch.")
    deg = integer(degree, 1, min(8, len(y) - 2), "Polynomial degree")
    design = np.column_stack([x ** k for k in range(deg + 1)])
    coef, _, _, _ = np.linalg.lstsq(design, y, rcond=None)
    pred = design @ coef
    resid = y - pred
    tss = float(np.sum((y - y.mean()) ** 2))
    return {
        "degree": deg,
        "coefficients_ascending": coef.tolist(),
        "rmse": float(np.sqrt(np.mean(resid ** 2))),
        "r_squared": 1.0 - float(resid @ resid) / tss if tss > 0 else None,
    }


def glm_poisson_gamma(target: list[float], features: list[list[float]],
                      family: str = "poisson", max_iter: int = 50) -> dict:
    """Log-link Poisson or Gamma Generalized Linear Model via IRLS."""
    y = _vector(target, "Target", 6)
    design = _design(features, len(y))
    if family == "poisson" and np.any(y < 0):
        raise ValueError("Poisson GLM requires non-negative target counts.")
    if family == "gamma" and np.any(y <= 0):
        raise ValueError("Gamma GLM requires strictly positive targets.")
    if family not in {"poisson", "gamma"}:
        raise ValueError("Family must be 'poisson' or 'gamma'.")

    beta = np.zeros(design.shape[1], dtype=float)
    beta[0] = math.log(max(float(np.mean(y)), 1e-4))
    converged = False
    iters = 0
    for it in range(1, max_iter + 1):
        iters = it
        eta = np.clip(design @ beta, -15.0, 15.0)
        mu = np.exp(eta)
        # Canonical/log-link IRLS weights: W = mu for Poisson, W = 1 for log-link Gamma
        w = np.maximum(mu, 1e-8) if family == "poisson" else np.ones_like(mu)
        z = eta + (y - mu) / np.maximum(mu, 1e-8)
        xt_w = design.T * w
        beta_new = np.linalg.solve(xt_w @ design + 1e-10 * np.eye(design.shape[1]), xt_w @ z)
        if np.max(np.abs(beta_new - beta)) < 1e-7:
            beta = beta_new
            converged = True
            break
        beta = beta_new

    mu = np.exp(np.clip(design @ beta, -15.0, 15.0))
    return {
        "family": family,
        "link": "log",
        "intercept": float(beta[0]),
        "coefficients": beta[1:].tolist(),
        "fitted_means": mu.tolist(),
        "iterations": iters,
        "converged": converged,
    }


def ancova(target: list[float], group_labels: list[int], covariate: list[float]) -> dict:
    """One-way ANCOVA testing group effect adjusted for a continuous covariate."""
    y = _vector(target, "Target", 6)
    cov = _vector(covariate, "Covariate", len(y))
    if not isinstance(group_labels, list) or len(group_labels) != len(y):
        raise ValueError("group_labels must match target length.")
    uniq = sorted(set(group_labels))
    if len(uniq) < 2:
        raise ValueError("ANCOVA requires at least 2 distinct groups.")
    dummies = [np.array([1.0 if g == u else 0.0 for g in group_labels]) for u in uniq[1:]]
    x_reduced = np.column_stack((np.ones(len(y)), cov))
    x_full = np.column_stack([np.ones(len(y)), cov] + dummies)
    b_r, _, _, _ = np.linalg.lstsq(x_reduced, y, rcond=None)
    b_f, _, _, _ = np.linalg.lstsq(x_full, y, rcond=None)
    rss_r = float(np.sum((y - x_reduced @ b_r) ** 2))
    rss_f = float(np.sum((y - x_full @ b_f) ** 2))
    df1 = len(uniq) - 1
    df2 = len(y) - x_full.shape[1]
    if df2 <= 0 or rss_f <= 0:
        raise ValueError("Insufficient residual degrees of freedom for ANCOVA.")
    f_stat = max(0.0, ((rss_r - rss_f) / df1) / (rss_f / df2))
    _, f_cdf, _, _, _, _ = _dist_spec("f", [df1, df2])
    return {
        "covariate_slope": float(b_f[1]),
        "group_effects": b_f[2:].tolist(),
        "f_statistic_group": f_stat,
        "df1": df1,
        "df2": df2,
        "p_value": 1.0 - f_cdf(f_stat),
    }


def gmm_moment_estimator(observations: list[float], family: str = "student_t") -> dict:
    """Method of Moments / GMM parameter estimation for symmetric Student-t or Gamma."""
    x = _vector(observations, "Observations", 10)
    mu = float(x.mean())
    var = float(np.var(x, ddof=1))
    if var <= 0:
        raise ValueError("Observations have zero variance.")
    if family == "gamma":
        if np.any(x <= 0):
            raise ValueError("Gamma MoM requires positive observations.")
        shape = (mu * mu) / var
        scale = var / mu
        return {"family": "gamma", "shape": shape, "scale": scale}
    if family == "student_t":
        centered = (x - mu) / math.sqrt(var)
        ex_kurt = float(np.mean(centered ** 4) - 3.0)
        if ex_kurt <= 0.1:
            df = 50.0
        else:
            df = max(4.2, 4.0 + 6.0 / ex_kurt)
        return {"family": "student_t", "loc": mu, "df_estimate": df, "excess_kurtosis": ex_kurt}
    raise ValueError("Family must be 'student_t' or 'gamma'.")


def white_heteroskedasticity_test(target: list[float], features: list[list[float]]) -> dict:
    """White (1980) general heteroskedasticity LM test using levels, squares, and cross-products."""
    y = _vector(target, "Target", 10)
    x_raw = _matrix(features, "Features", max_rows=2000, max_cols=6)
    design = _design(features, len(y))
    b, _, _, _ = np.linalg.lstsq(design, y, rcond=None)
    e2 = (y - design @ b) ** 2
    cols = [np.ones(len(y))]
    p = x_raw.shape[1]
    for i in range(p):
        cols.append(x_raw[:, i])
        cols.append(x_raw[:, i] ** 2)
        for j in range(i + 1, p):
            cols.append(x_raw[:, i] * x_raw[:, j])
    aux = np.column_stack(cols)
    if len(y) <= aux.shape[1]:
        raise ValueError("Insufficient observations for White auxiliary regression.")
    ba, _, _, _ = np.linalg.lstsq(aux, e2, rcond=None)
    pred = aux @ ba
    tss = float(np.sum((e2 - e2.mean()) ** 2))
    r2 = 1.0 - float(np.sum((e2 - pred) ** 2)) / tss if tss > 0 else 0.0
    lm = len(y) * max(0.0, r2)
    df = aux.shape[1] - 1
    _, c_cdf, _, _, _, _ = _dist_spec("chi_square", [df])
    return {"white_lm_statistic": lm, "df": df, "p_value": 1.0 - c_cdf(lm)}
