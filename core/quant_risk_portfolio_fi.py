"""Extended risk analytics, portfolio optimization (MVO, BL, CVaR LP), and fixed-income/credit models."""

from __future__ import annotations

import math
from statistics import NormalDist

import numpy as np

from core.financial_analysis import european_option, number, series
from core.financial_distributions import integer, positive
from core.financial_rates import fit_zero_curve
from core.quant_core_math import _rect_matrix
from core.quant_optimization import solve_lp, solve_qp

_NORMAL = NormalDist()


# ── Domain 18: Extended Risk Mathematics ──────────────────────────────────────

def cornish_fisher_var_es(returns: list[float], confidence: float = 0.95) -> dict:
    """Parametric Gaussian and Cornish-Fisher skewness/kurtosis-adjusted VaR & ES."""
    r = np.asarray(series(returns, "Returns", 10), dtype=float)
    conf = number(confidence, "Confidence")
    if not 0.5 < conf < 1.0:
        raise ValueError("Confidence must lie in (0.5, 1).")
    mu = float(np.mean(r))
    sd = float(np.std(r, ddof=1))
    if sd <= 0.0:
        raise ValueError("Return standard deviation must be positive.")
    centered = (r - mu) / sd
    skew = float(np.mean(centered ** 3))
    ex_kurt = float(np.mean(centered ** 4) - 3.0)
    alpha = 1.0 - conf
    z = _NORMAL.inv_cdf(alpha)  # negative left-tail quantile
    z_cf = (
        z
        + (z * z - 1.0) * skew / 6.0
        + (z ** 3 - 3.0 * z) * ex_kurt / 24.0
        - (2.0 * (z ** 3) - 5.0 * z) * (skew * skew) / 36.0
    )
    gauss_var = -(mu + z * sd)
    cf_var = -(mu + z_cf * sd)
    gauss_es = -(mu - sd * _NORMAL.pdf(z) / alpha)
    return {
        "confidence": conf,
        "gaussian_var_loss": gauss_var,
        "cornish_fisher_var_loss": cf_var,
        "gaussian_es_loss": gauss_es,
        "skewness": skew,
        "excess_kurtosis": ex_kurt,
    }


def portfolio_var_decomposition(weights: list[float], covariance: list[list[float]],
                                confidence: float = 0.95) -> dict:
    """Gaussian portfolio VaR with Euler Marginal & Component VaR decomposition."""
    w = np.asarray(series(weights, "Weights", 2), dtype=float)
    cov = _rect_matrix(covariance, "Covariance", max_rows=len(w), max_cols=len(w))
    if cov.shape != (len(w), len(w)):
        raise ValueError("Covariance must match weights length.")
    cov = 0.5 * (cov + cov.T)
    if np.min(np.linalg.eigvalsh(cov)) <= 0:
        raise ValueError("Covariance matrix must be positive definite.")
    conf = number(confidence, "Confidence")
    if not 0.5 < conf < 1.0:
        raise ValueError("Confidence must lie in (0.5, 1).")
    z = _NORMAL.inv_cdf(conf)
    port_var_sq = float(w @ cov @ w)
    if port_var_sq <= 0.0:
        raise ValueError("Portfolio variance must be positive.")
    port_vol = math.sqrt(port_var_sq)
    port_var = z * port_vol
    marginal = z * (cov @ w) / port_vol
    component = w * marginal
    pct = component / port_var
    return {
        "portfolio_volatility": port_vol,
        "portfolio_var": port_var,
        "marginal_var": marginal.tolist(),
        "component_var": component.tolist(),
        "component_share": pct.tolist(),
        "euler_sum_check": float(np.sum(component)),
    }


def risk_of_ruin(win_prob: float, payoff_ratio: float, risk_per_trade: float, ruin_drawdown: float = 0.5) -> dict:
    """Analytical risk of reaching ruin_drawdown before doubling/infinite horizon."""
    p = number(win_prob, "Win probability")
    b = positive(payoff_ratio, "Payoff ratio win/loss")
    f = number(risk_per_trade, "Risk fraction per trade")
    dd = number(ruin_drawdown, "Ruin drawdown fraction")
    if not 0.0 < p < 1.0 or not 0.0 < f < 1.0 or not 0.0 < dd < 1.0:
        raise ValueError("Probabilities, risk_per_trade, and ruin_drawdown must lie in (0, 1).")
    # Compounding step in log wealth: up = ln(1 + b*f), down = ln(1 - f)
    up = math.log1p(b * f)
    down = math.log1p(-f)  # negative
    expected_log_step = p * up + (1.0 - p) * down
    if expected_log_step <= 0.0:
        ruin_prob = 1.0
    else:
        # Solve p * exp(-theta * up) + (1-p) * exp(-theta * down) = 1 for theta > 0
        # At theta=0, g(0)=0 and g'(0)<0; as theta->inf, g(theta)->+inf.
        lo, hi = 1e-6, 1.0
        def g(th: float) -> float:
            if -th * down > 700.0:
                return math.inf
            return p * math.exp(-th * up) + (1.0 - p) * math.exp(-th * down) - 1.0
        while g(hi) < 0 and hi < 1e4:
            hi *= 2.0
        for _ in range(80):
            mid = 0.5 * (lo + hi)
            if g(mid) < 0:
                lo = mid
            else:
                hi = mid
        theta = 0.5 * (lo + hi)
        barrier = -math.log1p(-dd)
        ruin_prob = min(1.0, math.exp(-theta * barrier))
    return {
        "win_prob": p,
        "payoff_ratio": b,
        "risk_per_trade": f,
        "ruin_drawdown": dd,
        "expected_log_growth_per_trade": expected_log_step,
        "risk_of_ruin": ruin_prob,
    }


def merton_credit_model(asset_value: float, debt_face: float, asset_vol: float,
                        risk_free_rate: float, maturity: float) -> dict:
    """Merton (1974) structural credit model: equity, debt, distance-to-default, PD, credit spread."""
    v = positive(asset_value, "Asset value")
    d = positive(debt_face, "Debt face value")
    sig = positive(asset_vol, "Asset volatility")
    r = number(risk_free_rate, "Risk-free rate")
    t = positive(maturity, "Maturity (years)")
    eq = european_option(v, d, t, r, sig, "call", 0.0)
    equity_val = eq["price"]
    debt_val = v - equity_val
    rt = math.sqrt(t)
    d1 = (math.log(v / d) + (r + 0.5 * sig * sig) * t) / (sig * rt)
    d2 = d1 - sig * rt
    pd_rn = _NORMAL.cdf(-d2)
    credit_yield = -math.log(max(debt_val / d, 1e-12)) / t
    spread = max(0.0, credit_yield - r)
    return {
        "equity_value": equity_val,
        "debt_value": debt_val,
        "distance_to_default": d2,
        "risk_neutral_default_prob": pd_rn,
        "credit_spread": spread,
        "expected_credit_loss": d * math.exp(-r * t) - debt_val,
    }


def counterparty_ee_pfe(current_value: float, drift: float, vol: float, horizon: float,
                        steps: int = 20, paths: int = 1000, confidence: float = 0.95, seed: int = 0) -> dict:
    """Simulated counterparty Expected Exposure (EE) and Potential Future Exposure (PFE) profile."""
    v0 = number(current_value, "Current mark-to-market")
    mu = number(drift, "Drift")
    sig = positive(vol, "Volatility")
    t_h = positive(horizon, "Horizon")
    n_steps = integer(steps, 2, 200, "Steps")
    n_paths = integer(paths, 50, 10_000, "Paths")
    conf = number(confidence, "Confidence")
    if not 0.5 < conf < 1.0:
        raise ValueError("Confidence must lie in (0.5, 1).")
    rng = np.random.default_rng(integer(seed, 0, 2**32 - 1, "Seed"))
    dt = t_h / n_steps
    z = rng.standard_normal((n_paths, n_steps))
    vals = v0 + np.cumsum(mu * dt + sig * math.sqrt(dt) * z, axis=1)
    pos_exp = np.maximum(0.0, vals)
    ee_profile = np.mean(pos_exp, axis=0)
    pfe_profile = np.quantile(pos_exp, conf, axis=0)
    return {
        "status": "synthetic",
        "times": np.linspace(dt, t_h, n_steps).tolist(),
        "ee_profile": ee_profile.tolist(),
        "pfe_profile": pfe_profile.tolist(),
        "epe": float(np.mean(ee_profile)),
        "peak_pfe": float(np.max(pfe_profile)),
        "seed": seed,
    }


# ── Domain 19: Extended Portfolio Mathematics (Hypothetical Only) ─────────────

def mean_variance_optimize(
    expected_returns: list[float],
    covariance: list[list[float]],
    objective: str = "max_sharpe",
    risk_free_rate: float = 0.0,
    target_return: float | None = None,
    long_only: bool = True,
    max_weight: float = 1.0,
    frontier_points: int = 8,
) -> dict:
    """Mean-variance optimization: min_variance, max_sharpe, target_return, max_diversification, frontier."""
    mu = np.asarray(series(expected_returns, "Expected returns", 2), dtype=float)
    n = len(mu)
    cov = _rect_matrix(covariance, "Covariance", max_rows=n, max_cols=n)
    if cov.shape != (n, n):
        raise ValueError("Covariance shape must match expected_returns.")
    cov = 0.5 * (cov + cov.T)
    if np.min(np.linalg.eigvalsh(cov)) <= 0:
        raise ValueError("Covariance must be positive definite.")
    rf = number(risk_free_rate, "Risk-free rate")
    ub_val = positive(max_weight, "Max asset weight")
    if long_only and ub_val * n < 1.0 - 1e-9:
        raise ValueError("max_weight * n must be >= 1 for fully invested long-only portfolio.")
    lb = [0.0] * n if long_only else [-ub_val] * n
    ub = [ub_val] * n
    ones = [1.0] * n

    def _stats(w_vec: np.ndarray) -> dict:
        ret = float(w_vec @ mu)
        vol = math.sqrt(max(0.0, float(w_vec @ cov @ w_vec)))
        sharpe = (ret - rf) / vol if vol > 1e-12 else 0.0
        return {
            "status": "hypothetical_analysis",
            "weights": w_vec.tolist(),
            "expected_return": ret,
            "volatility": vol,
            "sharpe_ratio": sharpe,
        }

    if objective == "min_variance":
        res = solve_qp(cov.tolist(), [0.0] * n, a_eq=[ones], b_eq=[1.0], lb=lb, ub=ub)
        return _stats(np.asarray(res["x"], dtype=float)) | {"converged": res["converged"]}

    if objective == "target_return":
        if target_return is None:
            raise ValueError("Provide target_return.")
        tr = number(target_return, "Target return")
        res = solve_qp(cov.tolist(), [0.0] * n, a_eq=[ones, mu.tolist()], b_eq=[1.0, tr], lb=lb, ub=ub)
        return _stats(np.asarray(res["x"], dtype=float)) | {"converged": res["converged"]}

    if objective == "max_diversification":
        vols = np.sqrt(np.diag(cov))
        # Maximize (w^T sigma) / sqrt(w^T Sigma w) via normalized correlation QP: min 0.5 y^T Corr y s.t. sum(y)=1, y>=0 -> w = y/vols / sum(y/vols)
        corr = cov / np.outer(vols, vols)
        res = solve_qp(corr.tolist(), [0.0] * n, a_eq=[ones], b_eq=[1.0], lb=[0.0] * n, ub=[1.0] * n)
        y = np.asarray(res["x"], dtype=float)
        w = (y / vols)
        w = w / float(np.sum(w))
        div_ratio = float(w @ vols) / math.sqrt(float(w @ cov @ w))
        return _stats(w) | {"diversification_ratio": div_ratio, "converged": res["converged"]}

    if objective == "max_sharpe":
        # Grid over efficient frontier to handle arbitrary box/long-only bounds cleanly
        min_v = solve_qp(cov.tolist(), [0.0] * n, a_eq=[ones], b_eq=[1.0], lb=lb, ub=ub)
        w_min = np.asarray(min_v["x"], dtype=float)
        r_min = float(w_min @ mu)
        r_max = float(np.max(mu)) if long_only else max(r_min + 0.05, float(np.max(mu)))
        best = _stats(w_min)
        for tr in np.linspace(r_min, r_max, 25):
            sol = solve_qp(cov.tolist(), [0.0] * n, a_eq=[ones, mu.tolist()], b_eq=[1.0, float(tr)], lb=lb, ub=ub)
            if sol["constraint_violation"] < 1e-5:
                st = _stats(np.asarray(sol["x"], dtype=float))
                if st["sharpe_ratio"] > best["sharpe_ratio"]:
                    best = st
        return best

    if objective == "efficient_frontier":
        k_pts = integer(frontier_points, 3, 30, "Frontier points")
        min_v = solve_qp(cov.tolist(), [0.0] * n, a_eq=[ones], b_eq=[1.0], lb=lb, ub=ub)
        r_min = float(np.asarray(min_v["x"]) @ mu)
        r_max = float(np.max(mu))
        frontier = []
        for tr in np.linspace(r_min, r_max, k_pts):
            sol = solve_qp(cov.tolist(), [0.0] * n, a_eq=[ones, mu.tolist()], b_eq=[1.0, float(tr)], lb=lb, ub=ub)
            frontier.append(_stats(np.asarray(sol["x"], dtype=float)))
        return {"status": "hypothetical_analysis", "frontier": frontier}

    raise ValueError("Objective must be min_variance, target_return, max_sharpe, max_diversification, or efficient_frontier.")


def black_litterman(
    market_weights: list[float],
    covariance: list[list[float]],
    view_matrix: list[list[float]],
    view_returns: list[float],
    view_confidences: list[float] | None = None,
    risk_aversion: float = 2.5,
    tau: float = 0.05,
) -> dict:
    """Black-Litterman equilibrium prior & Gaussian view posterior returns and optimal weights."""
    w_mkt = np.asarray(series(market_weights, "Market weights", 2), dtype=float)
    n = len(w_mkt)
    cov = _rect_matrix(covariance, "Covariance", max_rows=n, max_cols=n)
    p = _rect_matrix(view_matrix, "View matrix P", max_rows=16, max_cols=n)
    q = np.asarray(series(view_returns, "View returns Q", p.shape[0]), dtype=float)
    if cov.shape != (n, n) or p.shape[1] != n or len(q) != p.shape[0]:
        raise ValueError("Black-Litterman matrix dimensions mismatch.")
    cov = 0.5 * (cov + cov.T)
    delta = positive(risk_aversion, "Risk aversion delta")
    tau_v = positive(tau, "Prior scalar tau")
    pi = delta * (cov @ w_mkt)
    tau_cov = tau_v * cov
    if view_confidences is None:
        omega = np.diag(np.maximum(np.diag(p @ tau_cov @ p.T), 1e-10))
    else:
        confs = np.asarray(series(view_confidences, "View variances", len(q)), dtype=float)
        if len(confs) != len(q) or np.any(confs <= 0):
            raise ValueError("View uncertainties must be positive and match Q.")
        omega = np.diag(confs)

    tau_cov_inv = np.linalg.inv(tau_cov)
    omega_inv = np.linalg.inv(omega)
    post_prec = tau_cov_inv + p.T @ omega_inv @ p
    post_cov = np.linalg.inv(post_prec)
    post_mu = post_cov @ (tau_cov_inv @ pi + p.T @ omega_inv @ q)
    w_post = np.linalg.solve(delta * (cov + post_cov), post_mu)
    return {
        "status": "hypothetical_analysis",
        "implied_equilibrium_returns": pi.tolist(),
        "posterior_returns": post_mu.tolist(),
        "posterior_covariance": (cov + post_cov).tolist(),
        "unconstrained_posterior_weights": (w_post / np.sum(w_post)).tolist(),
    }


def min_cvar_portfolio(asset_returns: list[list[float]], confidence: float = 0.95) -> dict:
    """Rockafellar-Uryasev (2000) long-only minimum-CVaR LP portfolio optimization."""
    r = _rect_matrix(asset_returns, "Asset returns (T x N)", max_rows=300, max_cols=16)
    t_len, n = r.shape
    if t_len < 10 or n < 2:
        raise ValueError("Need at least 10 observations and 2 assets for CVaR LP.")
    conf = number(confidence, "Confidence")
    if not 0.5 < conf < 1.0:
        raise ValueError("Confidence must lie in (0.5, 1).")
    alpha_tail = 1.0 - conf

    # Variables: [w_1..w_n >= 0, alpha_pos >= 0, alpha_neg >= 0, u_1..u_T >= 0]
    # where VaR threshold alpha = alpha_pos - alpha_neg.
    # Minimize alpha_pos - alpha_neg + (1 / ((1-conf)*T)) * sum u_t
    # s.t. sum w_i = 1, and -w^T r_t - (alpha_pos - alpha_neg) - u_t <= 0
    n_vars = n + 2 + t_len
    c = np.zeros(n_vars, dtype=float)
    c[n] = 1.0
    c[n + 1] = -1.0
    c[n + 2:] = 1.0 / (alpha_tail * t_len)

    a_ub = np.zeros((t_len, n_vars), dtype=float)
    a_ub[:, :n] = -r
    a_ub[:, n] = -1.0
    a_ub[:, n + 1] = 1.0
    for t in range(t_len):
        a_ub[t, n + 2 + t] = -1.0
    b_ub = np.zeros(t_len, dtype=float)

    a_eq = np.zeros((1, n_vars), dtype=float)
    a_eq[0, :n] = 1.0
    b_eq = [1.0]

    lp = solve_lp(c.tolist(), a_ub=a_ub.tolist(), b_ub=b_ub.tolist(), a_eq=a_eq.tolist(), b_eq=b_eq, maximize=False)
    if not lp.get("converged"):
        raise ValueError("CVaR LP did not converge.")
    x = np.asarray(lp["x"], dtype=float)
    weights = x[:n]
    return {
        "status": "hypothetical_analysis",
        "weights": weights.tolist(),
        "var_threshold": float(x[n] - x[n + 1]),
        "minimized_cvar": float(lp["objective_value"]),
        "confidence": conf,
    }


def factor_attribution(portfolio_returns: list[float], factor_returns: list[list[float]],
                       risk_free_rate: float = 0.0) -> dict:
    """CAPM / Fama-French OLS factor regression and return attribution."""
    rp = np.asarray(series(portfolio_returns, "Portfolio returns", 8), dtype=float) - number(risk_free_rate, "Risk-free")
    f_mat = _rect_matrix(factor_returns, "Factor returns", max_rows=len(rp), max_cols=12)
    if f_mat.shape[0] != len(rp):
        raise ValueError("Factor rows must match portfolio returns.")
    design = np.column_stack((np.ones(len(rp)), f_mat))
    coef, _, _, _ = np.linalg.lstsq(design, rp, rcond=None)
    resid = rp - design @ coef
    tss = float(np.sum((rp - rp.mean()) ** 2))
    r2 = 1.0 - float(resid @ resid) / tss if tss > 0 else None
    mean_f = np.mean(f_mat, axis=0)
    return {
        "alpha_per_period": float(coef[0]),
        "factor_betas": coef[1:].tolist(),
        "factor_contributions": (coef[1:] * mean_f).tolist(),
        "r_squared": r2,
        "idiosyncratic_vol": float(np.std(resid, ddof=design.shape[1])),
    }


# ── Domain 20: Fixed Income, Credit & Short-Rate Models ───────────────────────

def interest_rate_swap(notional: float, fixed_rate: float, payment_times: list[float],
                       discount_factors: list[float], payer: bool = True) -> dict:
    """Fixed-for-floating par swap rate, PV, and DV01 from explicit discount curve."""
    notl = positive(notional, "Notional")
    k_fix = number(fixed_rate, "Fixed swap rate")
    ts = np.asarray(series(payment_times, "Payment times", 2), dtype=float)
    dfs = np.asarray(series(discount_factors, "Discount factors", len(ts)), dtype=float)
    if len(ts) != len(dfs) or np.any(ts <= 0) or np.any(np.diff(ts) <= 0) or np.any(dfs <= 0) or np.any(dfs > 1.0):
        raise ValueError("Increasing positive payment times and discount factors in (0, 1] required.")
    deltas = np.concatenate(([ts[0]], np.diff(ts)))
    annuity = float(np.sum(deltas * dfs))
    float_pv = notl * (1.0 - float(dfs[-1]))
    fixed_pv = notl * k_fix * annuity
    par_rate = (1.0 - float(dfs[-1])) / annuity
    npv = (float_pv - fixed_pv) if payer else (fixed_pv - float_pv)
    return {
        "par_swap_rate": par_rate,
        "fixed_leg_pv": fixed_pv,
        "floating_leg_pv": float_pv,
        "swap_npv": npv,
        "annuity_rpv01": annuity,
        "dv01": notl * annuity * 1e-4,
    }


def credit_hazard_cds(hazard_rate: float, recovery_rate: float, maturity: float,
                      payment_freq: int = 4, risk_free_rate: float = 0.04) -> dict:
    """Constant hazard-rate survival probabilities, risky PV01, and par CDS spread."""
    lam = positive(hazard_rate, "Hazard rate")
    rec = number(recovery_rate, "Recovery rate")
    t_mat = positive(maturity, "Maturity")
    freq = integer(payment_freq, 1, 12, "Payments per year")
    r = number(risk_free_rate, "Risk-free rate")
    if not 0.0 <= rec < 1.0:
        raise ValueError("Recovery rate must lie in [0, 1).")

    n_steps = max(1, round(t_mat * freq))
    dt = t_mat / n_steps
    rpv01 = 0.0
    prot_leg = 0.0
    for i in range(1, n_steps + 1):
        t_cur = i * dt
        t_prev = (i - 1) * dt
        s_cur = math.exp(-lam * t_cur)
        s_prev = math.exp(-lam * t_prev)
        df = math.exp(-r * t_cur)
        rpv01 += dt * df * s_cur
        df_mid = math.exp(-r * 0.5 * (t_cur + t_prev))
        prot_leg += (1.0 - rec) * df_mid * (s_prev - s_cur)

    par_spread = prot_leg / rpv01
    return {
        "survival_probability": math.exp(-lam * t_mat),
        "cumulative_default_probability": -math.expm1(-lam * t_mat),
        "risky_pv01": rpv01,
        "par_cds_spread": par_spread,
        "par_cds_spread_bps": par_spread * 10_000.0,
    }


def short_rate_bond(model: str, r0: float, kappa: float, theta: float,
                    sigma: float, maturity: float) -> dict:
    """Analytical affine zero-coupon bond price & spot yield under Vasicek or CIR."""
    r_init = number(r0, "Initial short rate")
    kap = positive(kappa, "Mean reversion kappa")
    th = number(theta, "Long-run mean theta")
    sig = number(sigma, "Short-rate volatility")
    t = positive(maturity, "Maturity")
    if sig < 0:
        raise ValueError("Volatility must be non-negative.")

    if model == "vasicek":
        b = (1.0 - math.exp(-kap * t)) / kap
        ln_a = (th - (sig * sig) / (2.0 * kap * kap)) * (b - t) - (sig * sig) * (b * b) / (4.0 * kap)
        price = math.exp(ln_a - b * r_init)
        return {"model": "vasicek", "bond_price": price, "spot_yield": -math.log(price) / t, "b_loading": b}

    if model == "cir":
        if r_init < 0 or th <= 0:
            raise ValueError("CIR requires r0 >= 0 and theta > 0.")
        gamma = math.sqrt(kap * kap + 2.0 * sig * sig)
        exp_gt = math.exp(gamma * t)
        denom = (gamma + kap) * (exp_gt - 1.0) + 2.0 * gamma
        b = 2.0 * (exp_gt - 1.0) / denom
        a_pow = (2.0 * kap * th) / (sig * sig) if sig > 0 else 0.0
        a_val = ((2.0 * gamma * math.exp(0.5 * (kap + gamma) * t)) / denom) ** a_pow if sig > 0 else math.exp(-th * t)
        price = a_val * math.exp(-b * r_init) if sig > 0 else math.exp(-th * t - b * (r_init - th))
        return {
            "model": "cir",
            "feller_satisfied": 2.0 * kap * th >= sig * sig,
            "bond_price": price,
            "spot_yield": -math.log(price) / t,
            "b_loading": b,
        }

    raise ValueError("Short-rate model must be 'vasicek' or 'cir'.")


def calibrate_nelson_siegel(maturities: list[float], zero_rates: list[float]) -> dict:
    """Jointly optimize Nelson-Siegel decay parameter lambda and linear loadings."""
    mats = series(maturities, "Maturities", 4)
    rates = series(zero_rates, "Zero rates", len(mats))
    best_lam = 1.0
    best_fit = fit_zero_curve(mats, rates, decay_years=best_lam)
    best_rmse = best_fit["in_sample_rate_rmse"]

    for lam in np.linspace(0.2, 5.0, 25):
        fit = fit_zero_curve(mats, rates, decay_years=float(lam))
        if fit["in_sample_rate_rmse"] < best_rmse:
            best_rmse = fit["in_sample_rate_rmse"]
            best_lam = float(lam)
            best_fit = fit

    # Fine golden-section refinement around best_lam
    lo, hi = max(0.05, best_lam - 0.3), best_lam + 0.3
    for _ in range(25):
        m1 = lo + 0.381966 * (hi - lo)
        m2 = hi - 0.381966 * (hi - lo)
        f1 = fit_zero_curve(mats, rates, decay_years=m1)["in_sample_rate_rmse"]
        f2 = fit_zero_curve(mats, rates, decay_years=m2)["in_sample_rate_rmse"]
        if f1 < f2:
            hi = m2
        else:
            lo = m1
    best_lam = 0.5 * (lo + hi)
    best_fit = fit_zero_curve(mats, rates, decay_years=best_lam)
    return {**best_fit, "calibrated_decay_years": best_lam}


def reverse_stress_test(
    weights: list[float],
    covariance: list[list[float]],
    loss_threshold: float,
) -> dict:
    """Minimum-Mahalanobis-norm return shock scenario producing exact loss threshold."""
    w = np.asarray(series(weights, "Weights", 1), dtype=float)
    cov = _rect_matrix(covariance, "Covariance", max_rows=256, max_cols=256)
    n = len(w)
    if cov.shape != (n, n):
        raise ValueError("Covariance shape must match weight dimension.")
    cov = 0.5 * (cov + cov.T)
    loss = positive(loss_threshold, "Loss threshold")
    port_var = float(w @ cov @ w)
    if port_var <= 1e-15:
        raise ValueError("Portfolio variance must be positive for reverse stress testing.")
    sigma_p = math.sqrt(port_var)
    shock = -(loss / port_var) * (cov @ w)
    z_dist = loss / sigma_p
    implied_loss = float(-(w @ shock))
    return {
        "target_loss": loss,
        "implied_loss": implied_loss,
        "shock_vector": [float(v) for v in shock],
        "portfolio_volatility": sigma_p,
        "mahalanobis_sigma_distance": z_dist,
    }


def liquidity_adjusted_var(
    returns: list[float],
    avg_spread_pct: float,
    spread_vol_pct: float = 0.0,
    confidence: float = 0.95,
) -> dict:
    """Bangia exogenous liquidity-adjusted VaR combining market VaR and spread cost."""
    r = series(returns, "Returns", 10)
    sp = number(avg_spread_pct, "Average spread pct")
    sp_vol = number(spread_vol_pct, "Spread volatility pct")
    conf = number(confidence, "Confidence")
    if sp < 0.0 or sp_vol < 0.0:
        raise ValueError("Spread mean and volatility must be non-negative.")
    if not 0.5 < conf < 1.0:
        raise ValueError("Confidence must lie in (0.5, 1).")
    base = cornish_fisher_var_es(r, conf)
    z_conf = _NORMAL.inv_cdf(conf)
    liq_cost = 0.5 * (sp + z_conf * sp_vol)
    return {
        "confidence": conf,
        "parametric_var": base["gaussian_var_loss"],
        "cornish_fisher_var": base["cornish_fisher_var_loss"],
        "exogenous_liquidity_cost": liq_cost,
        "liquidity_adjusted_var": base["gaussian_var_loss"] + liq_cost,
        "cf_liquidity_adjusted_var": base["cornish_fisher_var_loss"] + liq_cost,
    }


def incremental_var(
    weights: list[float],
    covariance: list[list[float]],
    asset_index: int,
    confidence: float = 0.95,
) -> dict:
    """Exact incremental VaR alongside marginal and component VaR for an asset."""
    w = np.asarray(series(weights, "Weights", 2), dtype=float)
    cov = _rect_matrix(covariance, "Covariance", max_rows=256, max_cols=256)
    n = len(w)
    if cov.shape != (n, n):
        raise ValueError("Covariance shape must match weights.")
    idx = integer(asset_index, 0, n - 1, "Asset index")
    conf = number(confidence, "Confidence")
    if not 0.5 < conf < 1.0:
        raise ValueError("Confidence must lie in (0.5, 1).")
    cov = 0.5 * (cov + cov.T)
    z = _NORMAL.inv_cdf(conf)
    var_full = float(w @ cov @ w)
    if var_full <= 0.0:
        raise ValueError("Portfolio variance must be positive.")
    sigma_full = math.sqrt(var_full)
    w_ex = w.copy()
    w_ex[idx] = 0.0
    sigma_ex = math.sqrt(max(0.0, float(w_ex @ cov @ w_ex)))
    port_var = z * sigma_full
    port_var_ex = z * sigma_ex
    mvar = z * float((cov @ w)[idx]) / sigma_full
    cvar_i = float(w[idx]) * mvar
    return {
        "asset_index": idx,
        "portfolio_var": port_var,
        "portfolio_var_without_asset": port_var_ex,
        "incremental_var": port_var - port_var_ex,
        "marginal_var": mvar,
        "component_var": cvar_i,
    }


def _project_simplex_and_turnover(
    v: np.ndarray,
    w0: np.ndarray | None,
    turnover_limit: float | None,
) -> np.ndarray:
    """Project vector onto {w >= 0, sum(w) = 1} and optional L1 ball ||w - w0||_1 <= tau."""
    def _proj_simplex(y: np.ndarray) -> np.ndarray:
        u = np.sort(y)[::-1]
        cssv = np.cumsum(u) - 1.0
        ind = np.arange(1, len(y) + 1)
        cond = u - cssv / ind > 0
        rho = int(ind[cond][-1])
        theta = float(cssv[cond][-1]) / rho
        return np.maximum(y - theta, 0.0)

    def _proj_l1_ball(diff: np.ndarray, radius: float) -> np.ndarray:
        if float(np.sum(np.abs(diff))) <= radius + 1e-12:
            return diff
        abs_d = np.abs(diff)
        u = np.sort(abs_d)[::-1]
        cssv = np.cumsum(u) - radius
        ind = np.arange(1, len(u) + 1)
        cond = u - cssv / ind > 0
        rho = int(ind[cond][-1])
        theta = float(cssv[cond][-1]) / rho
        return np.sign(diff) * np.maximum(abs_d - theta, 0.0)

    if w0 is None or turnover_limit is None:
        return _proj_simplex(v)
    x = v.copy()
    p = np.zeros_like(x)
    q = np.zeros_like(x)
    for _ in range(40):
        y = _proj_simplex(x + p)
        p = x + p - y
        x_new = w0 + _proj_l1_ball((y + q) - w0, turnover_limit)
        q = y + q - x_new
        if float(np.linalg.norm(x_new - x, ord=np.inf)) < 1e-10:
            x = x_new
            break
        x = x_new
    x = _proj_simplex(x)
    return x


def robust_turnover_mvo(
    expected_returns: list[float],
    covariance: list[list[float]],
    prev_weights: list[float] | None = None,
    turnover_limit: float | None = None,
    uncertainty_kappa: float = 0.2,
    risk_aversion: float = 2.0,
) -> dict:
    """Ellipsoidal-uncertainty robust MVO with optional L1 turnover constraint."""
    mu = np.asarray(series(expected_returns, "Expected returns", 2), dtype=float)
    cov = _rect_matrix(covariance, "Covariance", max_rows=256, max_cols=256)
    n = len(mu)
    if cov.shape != (n, n):
        raise ValueError("Covariance shape must match expected_returns.")
    cov = 0.5 * (cov + cov.T)
    kappa = number(uncertainty_kappa, "Uncertainty kappa")
    lam = positive(risk_aversion, "Risk aversion")
    if kappa < 0.0:
        raise ValueError("uncertainty_kappa must be non-negative.")

    w0 = None
    tau = None
    if prev_weights is not None:
        w0 = np.asarray(series(prev_weights, "Previous weights", n), dtype=float)
        if len(w0) != n or np.any(w0 < -1e-12) or abs(float(np.sum(w0)) - 1.0) > 1e-6:
            raise ValueError("prev_weights must be a valid simplex portfolio matching asset count.")
        w0 = np.maximum(w0, 0.0)
        w0 /= float(np.sum(w0))
    if turnover_limit is not None:
        tau = number(turnover_limit, "Turnover limit")
        if tau < 0.0:
            raise ValueError("turnover_limit must be non-negative.")
        if w0 is None:
            raise ValueError("prev_weights is required when turnover_limit is set.")

    vols = np.sqrt(np.maximum(np.diag(cov), 0.0))
    mu_worst = mu - kappa * vols
    hess = lam * cov
    lip = max(float(np.linalg.norm(hess, ord=2)), 1e-6)
    step = 1.0 / lip
    w = w0.copy() if w0 is not None else np.full(n, 1.0 / n)

    for _ in range(400):
        grad = hess @ w - mu_worst
        w_next = _project_simplex_and_turnover(w - step * grad, w0, tau)
        if float(np.linalg.norm(w_next - w, ord=1)) < 1e-10:
            w = w_next
            break
        w = w_next

    worst_ret = float(w @ mu_worst)
    nom_ret = float(w @ mu)
    port_var = float(w @ cov @ w)
    turnover = float(np.sum(np.abs(w - w0))) if w0 is not None else None
    return {
        "status": "hypothetical_only",
        "weights": [float(v) for v in w],
        "nominal_return": nom_ret,
        "worst_case_return": worst_ret,
        "volatility": math.sqrt(max(0.0, port_var)),
        "robust_utility": worst_ret - 0.5 * lam * port_var,
        "turnover": turnover,
    }


def yield_to_call(
    face: float,
    coupon_rate: float,
    years_to_call: float,
    call_price: float,
    market_price: float,
    payments_per_year: int = 2,
) -> dict:
    """Solve annualized Yield-to-Call (YTC) for a callable fixed-rate bond."""
    par = positive(face, "Face value")
    cr = number(coupon_rate, "Coupon rate")
    if cr < 0.0:
        raise ValueError("coupon_rate must be non-negative.")
    ytc_years = positive(years_to_call, "Years to call")
    cp = positive(call_price, "Call price")
    px = positive(market_price, "Market price")
    freq = integer(payments_per_year, 1, 12, "Payments per year")
    n_periods = max(1, int(round(ytc_years * freq)))
    coupon = par * cr / freq

    def _pv(y: float) -> float:
        r = y / freq
        if r <= -0.99:
            return 1e18
        total = 0.0
        disc = 1.0
        step = 1.0 + r
        for _ in range(n_periods):
            disc /= step
            total += coupon * disc
        return total + cp * disc

    lo, hi = -0.5, 2.0
    for _ in range(80):
        mid = 0.5 * (lo + hi)
        if _pv(mid) > px:
            lo = mid
        else:
            hi = mid
        if hi - lo < 1e-11:
            break
    y_est = 0.5 * (lo + hi)
    return {
        "yield_to_call": y_est,
        "model_price": _pv(y_est),
        "pricing_error": abs(_pv(y_est) - px),
        "periods_to_call": n_periods,
    }


def key_rate_duration(
    maturities: list[float],
    spot_rates: list[float],
    cashflows: list[float],
    bump_bps: float = 1.0,
) -> dict:
    """Triangular key-rate duration profile across curve maturity nodes."""
    mats = np.asarray(series(maturities, "Maturities", 2), dtype=float)
    rates = np.asarray(series(spot_rates, "Spot rates", len(mats)), dtype=float)
    cfs = np.asarray(series(cashflows, "Cashflows", len(mats)), dtype=float)
    if len(rates) != len(mats) or len(cfs) != len(mats) or np.any(mats <= 0.0):
        raise ValueError("Maturities must be positive and match rates/cashflows lengths.")
    order = np.argsort(mats)
    mats, rates, cfs = mats[order], rates[order], cfs[order]
    bump = positive(bump_bps, "Bump bps") * 1e-4

    def _pv(r_vec: np.ndarray) -> float:
        return float(np.sum(cfs * np.exp(-r_vec * mats)))

    pv0 = _pv(rates)
    if pv0 <= 0.0:
        raise ValueError("Base present value must be positive.")

    krds = []
    n = len(mats)
    for k in range(n):
        tent = np.zeros(n)
        for i in range(n):
            if i == k:
                tent[i] = 1.0
            elif k > 0 and mats[k - 1] <= mats[i] < mats[k]:
                tent[i] = (mats[i] - mats[k - 1]) / (mats[k] - mats[k - 1])
            elif k < n - 1 and mats[k] < mats[i] <= mats[k + 1]:
                tent[i] = (mats[k + 1] - mats[i]) / (mats[k + 1] - mats[k])
        pv_up = _pv(rates + bump * tent)
        pv_dn = _pv(rates - bump * tent)
        krd = -(pv_up - pv_dn) / (2.0 * pv0 * bump)
        krds.append({"maturity": float(mats[k]), "key_rate_duration": float(krd)})

    return {
        "base_pv": pv0,
        "key_rate_durations": krds,
        "sum_key_rate_durations": float(sum(item["key_rate_duration"] for item in krds)),
    }


def hull_white_bond_option(
    kappa: float,
    sigma: float,
    maturities: list[float],
    zero_rates: list[float],
    option_expiry: float,
    bond_maturity: float,
    strike: float,
    kind: str = "call",
) -> dict:
    """Analytical Hull-White 1-factor European option price on a zero-coupon bond."""
    kap = positive(kappa, "Mean reversion kappa")
    sig = positive(sigma, "Short-rate volatility sigma")
    t_opt = positive(option_expiry, "Option expiry")
    s_bond = positive(bond_maturity, "Bond maturity")
    if s_bond <= t_opt:
        raise ValueError("bond_maturity must strictly exceed option_expiry.")
    k_strike = positive(strike, "Strike")
    mats = np.asarray(series(maturities, "Maturities", 2), dtype=float)
    zrates = np.asarray(series(zero_rates, "Zero rates", len(mats)), dtype=float)
    if len(zrates) != len(mats) or np.any(mats <= 0.0):
        raise ValueError("Maturities must be positive and match zero_rates.")
    order = np.argsort(mats)
    mats, zrates = mats[order], zrates[order]
    r_t = float(np.interp(t_opt, mats, zrates))
    r_s = float(np.interp(s_bond, mats, zrates))
    p_t = math.exp(-r_t * t_opt)
    p_s = math.exp(-r_s * s_bond)

    b_ts = (1.0 - math.exp(-kap * (s_bond - t_opt))) / kap
    v_t = (1.0 - math.exp(-2.0 * kap * t_opt)) / (2.0 * kap)
    sigma_p = sig * b_ts * math.sqrt(max(v_t, 0.0))
    h = (1.0 / sigma_p) * math.log(p_s / (p_t * k_strike)) + 0.5 * sigma_p

    side = kind.strip().lower()
    if side == "call":
        price = p_s * _NORMAL.cdf(h) - k_strike * p_t * _NORMAL.cdf(h - sigma_p)
    elif side == "put":
        price = k_strike * p_t * _NORMAL.cdf(-h + sigma_p) - p_s * _NORMAL.cdf(-h)
    else:
        raise ValueError("kind must be 'call' or 'put'.")

    return {
        "kind": side,
        "price": price,
        "p_0_T": p_t,
        "p_0_S": p_s,
        "sigma_P": sigma_p,
        "h": h,
    }


def calibrate_svensson(maturities: list[float], zero_rates: list[float]) -> dict:
    """Calibrate Nelson-Siegel-Svensson (decay1, decay2) zero-curve parameters."""
    mats = series(maturities, "Maturities", 4)
    rates = series(zero_rates, "Zero rates", len(mats))
    if len(rates) != len(mats):
        raise ValueError("Maturities and zero_rates must match.")

    best_lam1, best_lam2, best_err = 1.5, 4.0, float("inf")
    grid1 = [0.4, 0.8, 1.5, 2.5, 4.0]
    grid2 = [0.6, 1.5, 3.0, 5.0, 8.0]
    for l1 in grid1:
        for l2 in grid2:
            if abs(l1 - l2) < 0.15:
                continue
            fit = fit_zero_curve(mats, rates, decay_years=l1, secondary_decay_years=l2)
            err = fit["in_sample_rate_rmse"]
            if err < best_err:
                best_lam1, best_lam2, best_err = l1, l2, err

    step1, step2 = 0.4, 0.6
    for _ in range(6):
        improved = False
        for dl1 in (-step1, 0.0, step1):
            for dl2 in (-step2, 0.0, step2):
                cand1 = max(0.1, best_lam1 + dl1)
                cand2 = max(0.15, best_lam2 + dl2)
                if abs(cand1 - cand2) < 0.08:
                    continue
                err = fit_zero_curve(mats, rates, decay_years=cand1, secondary_decay_years=cand2)["in_sample_rate_rmse"]
                if err < best_err:
                    best_lam1, best_lam2, best_err = cand1, cand2, err
                    improved = True
        if not improved:
            step1 *= 0.5
            step2 *= 0.5

    final_fit = fit_zero_curve(mats, rates, decay_years=best_lam1, secondary_decay_years=best_lam2)
    return {
        **final_fit,
        "calibrated_decay1": best_lam1,
        "calibrated_decay2": best_lam2,
    }


def arrow_debreu_sdf(
    payoff_matrix: list[list[float]],
    asset_prices: list[float],
    physical_probs: list[float] | None = None,
) -> dict:
    """Solve non-negative Arrow-Debreu state prices and Stochastic Discount Factor (SDF)."""
    payoffs = _rect_matrix(payoff_matrix, "Payoff matrix", max_rows=128, max_cols=128)
    n_assets, n_states = payoffs.shape
    prices = np.asarray(series(asset_prices, "Asset prices", n_assets), dtype=float)
    if len(prices) != n_assets:
        raise ValueError("asset_prices length must equal number of rows in payoff_matrix.")

    # Solve min 0.5 ||D q - p||^2 s.t. q >= 0 via projected gradient on Hessian D^T D
    q_hess = payoffs.T @ payoffs + 1e-12 * np.eye(n_states)
    c_vec = -(payoffs.T @ prices)
    sol = solve_qp(q_hess.tolist(), c_vec=c_vec.tolist(), lb=[1e-9] * n_states, ub=[1e6] * n_states, max_iter=1500)
    q = np.asarray(sol["x"], dtype=float)
    residual = float(np.linalg.norm(payoffs @ q - prices, ord=2))
    sum_q = float(np.sum(q))
    rf_implied = (1.0 / sum_q - 1.0) if sum_q > 1e-12 else None

    sdf = None
    if physical_probs is not None:
        pi = np.asarray(series(physical_probs, "Physical probabilities", n_states), dtype=float)
        if len(pi) != n_states or np.any(pi <= 0.0) or abs(float(np.sum(pi)) - 1.0) > 1e-5:
            raise ValueError("physical_probs must be strictly positive and sum to 1.")
        sdf = [float(qi / pi_i) for qi, pi_i in zip(q, pi)]

    return {
        "state_prices": [float(v) for v in q],
        "pricing_residual_l2": residual,
        "arbitrage_free_positive": bool(np.all(q > 1e-7) and residual < 1e-3),
        "implied_risk_free_rate": rf_implied,
        "stochastic_discount_factor": sdf,
    }
