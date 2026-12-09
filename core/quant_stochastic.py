"""Stochastic processes, SDE solvers, first-passage probabilities, QMC, variance reduction, and MCMC."""

from __future__ import annotations

import math
from statistics import NormalDist

import numpy as np

from core.financial_analysis import number, series
from core.financial_distributions import integer, positive
from core.quant_core_math import _Dual, _eval_ast, _parse_expr, _rect_matrix, evaluate_expression

_NORMAL = NormalDist()
_PRIMES = (2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37)

# Joe-Kuo (2008) standard Sobol direction numbers (s, a, initial m_i) for dims 2..8
_SOBOL_INIT = (
    (1, 0, (1,)),
    (2, 1, (1, 3)),
    (3, 1, (1, 3, 1)),
    (3, 2, (1, 1, 1)),
    (4, 1, (1, 1, 3, 3)),
    (4, 4, (1, 3, 5, 13)),
    (5, 2, (1, 1, 5, 5, 17)),
)


def _matrix_exp(mat: np.ndarray) -> np.ndarray:
    """Scaling-and-squaring Pade(6,6) matrix exponential for small square matrices."""
    n = mat.shape[0]
    norm = float(np.linalg.norm(mat, ord=np.inf))
    s = max(0, math.ceil(math.log2(norm)) + 1) if norm > 0.5 else 0
    a = mat / (2.0 ** s)
    eye = np.eye(n)
    a2 = a @ a
    a4 = a2 @ a2
    a6 = a4 @ a2
    u = a @ (a6 + 420.0 * a4 + 15120.0 * a2 + 332640.0 * eye)
    v = 12.0 * a6 + 3360.0 * a4 + 110880.0 * a2 + 665280.0 * eye
    # Solve (V - U) * F = (V + U)
    res = np.linalg.solve(v - u, v + u)
    for _ in range(s):
        res = res @ res
    return res


def markov_chain_analysis(transition_matrix: list[list[float]], steps: int = 10,
                          initial_dist: list[float] | None = None) -> dict:
    """Discrete-time Markov chain n-step distribution and stationary vector."""
    p = _rect_matrix(transition_matrix, "Transition matrix", max_rows=32, max_cols=32)
    if p.shape[0] != p.shape[1] or np.any(p < 0):
        raise ValueError("Transition matrix must be square and non-negative.")
    if not np.allclose(p.sum(axis=1), 1.0, atol=1e-8):
        raise ValueError("Each row of transition_matrix must sum to 1.")
    n = p.shape[0]
    steps = integer(steps, 1, 1000, "Steps")
    p_n = np.linalg.matrix_power(p, steps)
    vals, vecs = np.linalg.eig(p.T)
    idx = int(np.argmin(np.abs(vals - 1.0)))
    pi = np.real(vecs[:, idx])
    if np.sum(pi) < 0:
        pi = -pi
    pi = np.maximum(pi, 0.0)
    pi = pi / (pi.sum() if pi.sum() > 0 else 1.0)
    out: dict = {
        "states": n,
        "steps": steps,
        "n_step_matrix": p_n.tolist(),
        "stationary_distribution": pi.tolist(),
    }
    if initial_dist is not None:
        mu0 = np.asarray(series(initial_dist, "Initial distribution", n), dtype=float)
        if len(mu0) != n or np.any(mu0 < 0) or not math.isclose(float(mu0.sum()), 1.0, abs_tol=1e-8):
            raise ValueError("Initial distribution must match states and sum to 1.")
        out["distribution_at_step"] = (mu0 @ p_n).tolist()
    return out


def ctmc_transition_probs(generator_q: list[list[float]], t: float) -> dict:
    """Continuous-time Markov chain P(t) = exp(Q * t) and stationary distribution."""
    q = _rect_matrix(generator_q, "Generator matrix Q", max_rows=24, max_cols=24)
    if q.shape[0] != q.shape[1]:
        raise ValueError("Generator Q must be square.")
    if not np.allclose(q.sum(axis=1), 0.0, atol=1e-8):
        raise ValueError("Each row of generator Q must sum to 0.")
    off_diag = q.copy()
    np.fill_diagonal(off_diag, 0.0)
    if np.any(off_diag < -1e-12):
        raise ValueError("Off-diagonal generator entries must be non-negative.")
    horizon = positive(t, "Horizon t")
    pt = _matrix_exp(q * horizon)
    pt = np.clip(pt, 0.0, 1.0)
    pt = pt / pt.sum(axis=1, keepdims=True)
    vals, vecs = np.linalg.eig(q.T)
    idx = int(np.argmin(np.abs(vals)))
    pi = np.real(vecs[:, idx])
    if pi.sum() < 0:
        pi = -pi
    pi = np.maximum(pi, 0.0)
    pi = pi / (pi.sum() if pi.sum() > 0 else 1.0)
    return {"horizon": horizon, "transition_matrix": pt.tolist(), "stationary_distribution": pi.tolist()}


def hmm_forward_viterbi(
    observations: list[float],
    initial_probs: list[float],
    transition_matrix: list[list[float]],
    emission_means: list[float],
    emission_sds: list[float],
) -> dict:
    """Gaussian HMM forward log-likelihood, filtered posteriors, and Viterbi path."""
    obs = np.asarray(series(observations, "Observations", 2), dtype=float)
    pi = np.asarray(series(initial_probs, "Initial probs", 2), dtype=float)
    a = _rect_matrix(transition_matrix, "Transition matrix", max_rows=16, max_cols=16)
    means = np.asarray(series(emission_means, "Emission means", 2), dtype=float)
    sds = np.asarray(series(emission_sds, "Emission SDs", 2), dtype=float)
    k = len(pi)
    if a.shape != (k, k) or len(means) != k or len(sds) != k or np.any(sds <= 0):
        raise ValueError("HMM dimensions or emission SDs are invalid.")
    if not math.isclose(float(pi.sum()), 1.0, abs_tol=1e-8) or not np.allclose(a.sum(axis=1), 1.0, atol=1e-8):
        raise ValueError("Initial and transition rows must sum to 1.")

    t_len = len(obs)
    log_b = -0.5 * (math.log(2.0 * math.pi) + 2.0 * np.log(sds)[None, :] + ((obs[:, None] - means[None, :]) / sds[None, :]) ** 2)
    b = np.exp(log_b - np.max(log_b, axis=1, keepdims=True))

    alpha = np.zeros((t_len, k), dtype=float)
    scales = np.zeros(t_len, dtype=float)
    alpha[0] = pi * b[0]
    scales[0] = max(float(alpha[0].sum()), 1e-300)
    alpha[0] /= scales[0]
    log_lik = math.log(scales[0]) + float(np.max(log_b[0]))
    for t in range(1, t_len):
        alpha[t] = (alpha[t - 1] @ a) * b[t]
        scales[t] = max(float(alpha[t].sum()), 1e-300)
        alpha[t] /= scales[t]
        log_lik += math.log(scales[t]) + float(np.max(log_b[t]))

    # Viterbi in log space
    log_a = np.log(np.maximum(a, 1e-300))
    v = np.log(np.maximum(pi, 1e-300)) + log_b[0]
    back = np.zeros((t_len, k), dtype=int)
    for t in range(1, t_len):
        scores = v[:, None] + log_a
        back[t] = np.argmax(scores, axis=0)
        v = np.max(scores, axis=0) + log_b[t]
    path = [0] * t_len
    path[-1] = int(np.argmax(v))
    for t in range(t_len - 1, 0, -1):
        path[t - 1] = int(back[t, path[t]])

    return {
        "log_likelihood": log_lik,
        "filtered_state_probs": alpha.tolist(),
        "viterbi_states": path,
    }


def simulate_advanced_process(process: str, horizon: float = 1.0, steps: int = 100,
                              paths: int = 500, seed: int = 0, **params) -> dict:
    """Seeded simulation for Merton Jump-Diffusion, Heston SV, Hawkes, fBM, or general SDE."""
    t_h = positive(horizon, "Horizon")
    steps = integer(steps, 1, 2000, "Steps")
    paths = integer(paths, 1, 5000, "Paths")
    rng = np.random.default_rng(integer(seed, 0, 2**32 - 1, "Seed"))
    dt = t_h / steps

    if process == "merton_jump_diffusion":
        s0 = positive(params.get("spot", 100.0), "Initial spot")
        mu = number(params.get("drift", 0.05), "Drift")
        sigma = number(params.get("volatility", 0.2), "Volatility")
        lam = number(params.get("jump_intensity", 1.0), "Jump intensity")
        jm = number(params.get("jump_mean", -0.05), "Log-jump mean")
        js = number(params.get("jump_sd", 0.1), "Log-jump SD")
        if sigma < 0 or lam < 0 or js < 0:
            raise ValueError("Volatility, jump intensity and jump SD must be non-negative.")
        kappa = math.exp(jm + 0.5 * js * js) - 1.0
        log_s = np.full(paths, math.log(s0), dtype=float)
        drift_step = (mu - lam * kappa - 0.5 * sigma * sigma) * dt
        diff_scale = sigma * math.sqrt(dt)
        for _ in range(steps):
            n_j = rng.poisson(lam * dt, size=paths)
            jump_sum = np.where(n_j > 0, n_j * jm + np.sqrt(n_j) * js * rng.standard_normal(paths), 0.0)
            log_s += drift_step + diff_scale * rng.standard_normal(paths) + jump_sum
        terminal = np.exp(log_s)
        return {
            "process": process, "status": "synthetic", "seed": seed,
            "terminal_mean": float(terminal.mean()),
            "terminal_sd": float(terminal.std(ddof=1)) if paths > 1 else 0.0,
            "quantiles": {"q05": float(np.quantile(terminal, 0.05)), "q50": float(np.quantile(terminal, 0.5)), "q95": float(np.quantile(terminal, 0.95))},
        }

    if process == "heston":
        s0 = positive(params.get("spot", 100.0), "Spot")
        v0 = positive(params.get("v0", 0.04), "Initial variance")
        mu = number(params.get("drift", 0.05), "Drift")
        kappa = positive(params.get("kappa", 2.0), "Kappa")
        theta = positive(params.get("theta", 0.04), "Long-run variance theta")
        xi = positive(params.get("xi", 0.3), "Vol of vol xi")
        rho = number(params.get("rho", -0.7), "Correlation rho")
        if not -0.999 <= rho <= 0.999:
            raise ValueError("Heston correlation rho must lie in [-0.999, 0.999].")
        log_s = np.full(paths, math.log(s0), dtype=float)
        v = np.full(paths, v0, dtype=float)
        sq_dt = math.sqrt(dt)
        rho_c = math.sqrt(1.0 - rho * rho)
        for _ in range(steps):
            z1 = rng.standard_normal(paths)
            z2 = rho * z1 + rho_c * rng.standard_normal(paths)
            v_pos = np.maximum(v, 0.0)
            sq_v = np.sqrt(v_pos)
            log_s += (mu - 0.5 * v_pos) * dt + sq_v * sq_dt * z1
            v = np.maximum(0.0, v + kappa * (theta - v_pos) * dt + xi * sq_v * sq_dt * z2)
        terminal = np.exp(log_s)
        return {
            "process": process, "status": "synthetic", "seed": seed,
            "feller_satisfied": 2.0 * kappa * theta > xi * xi,
            "terminal_mean": float(terminal.mean()),
            "terminal_variance_mean": float(v.mean()),
            "quantiles": {"q05": float(np.quantile(terminal, 0.05)), "q50": float(np.quantile(terminal, 0.5)), "q95": float(np.quantile(terminal, 0.95))},
        }

    if process == "hawkes":
        mu0 = positive(params.get("baseline_mu", 1.0), "Baseline intensity")
        alpha = number(params.get("alpha", 0.5), "Excitation alpha")
        beta = positive(params.get("beta", 1.5), "Decay beta")
        if alpha < 0 or alpha >= beta:
            raise ValueError("Stationary Hawkes requires 0 <= alpha < beta.")
        counts = []
        sample_times = []
        for p_idx in range(min(paths, 500)):
            t_cur = 0.0
            events = []
            lam_cur = mu0
            while t_cur < t_h and len(events) < 2000:
                u = rng.uniform()
                t_cur -= math.log(max(u, 1e-12)) / max(lam_cur, 1e-12)
                if t_cur >= t_h:
                    break
                lam_new = mu0 + sum(alpha * math.exp(-beta * (t_cur - te)) for te in events)
                if rng.uniform() * lam_cur <= lam_new:
                    events.append(t_cur)
                    lam_cur = lam_new + alpha
                else:
                    lam_cur = lam_new
            counts.append(len(events))
            if p_idx == 0:
                sample_times = events[:50]
        return {
            "process": process, "status": "synthetic", "seed": seed,
            "branching_ratio": alpha / beta,
            "theoretical_mean_count": t_h * mu0 / (1.0 - alpha / beta),
            "simulated_mean_count": float(np.mean(counts)),
            "first_path_events": sample_times,
        }

    if process == "fbm":
        hurst = number(params.get("hurst", 0.7), "Hurst exponent H")
        if not 0.05 <= hurst <= 0.95:
            raise ValueError("Hurst exponent must lie in [0.05, 0.95].")
        n = min(steps, 256)
        grid = np.linspace(t_h / n, t_h, n)
        cov = 0.5 * (grid[:, None] ** (2 * hurst) + grid[None, :] ** (2 * hurst) - np.abs(grid[:, None] - grid[None, :]) ** (2 * hurst))
        cov += 1e-12 * np.eye(n)
        chol = np.linalg.cholesky(cov)
        samples = rng.standard_normal((paths, n)) @ chol.T
        terminal = samples[:, -1]
        return {
            "process": process, "status": "synthetic", "seed": seed, "hurst": hurst,
            "terminal_mean": float(terminal.mean()),
            "terminal_variance": float(terminal.var(ddof=1)) if paths > 1 else 0.0,
            "theoretical_terminal_variance": t_h ** (2 * hurst),
        }

    if process == "sde_solver":
        x0 = number(params.get("initial", 1.0), "Initial x0")
        drift_expr = str(params.get("drift_expr", "0"))
        diff_expr = str(params.get("diffusion_expr", "1"))
        scheme = str(params.get("scheme", "milstein"))
        d_node = _parse_expr(drift_expr)
        s_node = _parse_expr(diff_expr)
        x = np.full(paths, x0, dtype=float)
        sq_dt = math.sqrt(dt)
        for step_idx in range(steps):
            t_cur = step_idx * dt
            dw = rng.standard_normal(paths) * sq_dt
            a_vals = np.array([float(_eval_ast(d_node, {"t": t_cur, "x": float(xv)})) for xv in x])
            if scheme == "milstein":
                b_duals = [_eval_ast(s_node, {"t": _Dual(t_cur, 0.0), "x": _Dual(float(xv), 1.0)}) for xv in x]
                b_vals = np.array([float(r.val if isinstance(r, _Dual) else r) for r in b_duals])
                db_vals = np.array([float(r.der if isinstance(r, _Dual) else 0.0) for r in b_duals])
                x = x + a_vals * dt + b_vals * dw + 0.5 * b_vals * db_vals * (dw * dw - dt)
            elif scheme == "euler_maruyama":
                b_vals = np.array([float(_eval_ast(s_node, {"t": t_cur, "x": float(xv)})) for xv in x])
                x = x + a_vals * dt + b_vals * dw
            else:
                raise ValueError("SDE scheme must be 'milstein' or 'euler_maruyama'.")
        return {
            "process": f"sde_{scheme}", "status": "synthetic", "seed": seed,
            "terminal_mean": float(x.mean()),
            "terminal_sd": float(x.std(ddof=1)) if paths > 1 else 0.0,
        }

    if process == "compound_poisson":
        lam = positive(params.get("jump_intensity", 2.0), "Arrival rate lambda")
        j_mean = number(params.get("jump_mean", 0.0), "Jump mean")
        j_sd = positive(params.get("jump_sd", 1.0), "Jump SD")
        n_jumps = rng.poisson(lam * t_h, size=paths)
        totals = n_jumps * j_mean + np.sqrt(n_jumps) * j_sd * rng.standard_normal(paths)
        return {
            "process": process, "status": "synthetic", "seed": seed,
            "theoretical_mean": lam * t_h * j_mean,
            "theoretical_variance": lam * t_h * (j_mean * j_mean + j_sd * j_sd),
            "simulated_mean": float(totals.mean()),
            "simulated_variance": float(totals.var(ddof=1)) if paths > 1 else 0.0,
        }

    if process == "variance_gamma":
        s0 = positive(params.get("spot", 100.0), "Spot")
        r = number(params.get("drift", 0.05), "Drift")
        theta = number(params.get("theta", -0.1), "VG skew theta")
        sigma = positive(params.get("sigma", 0.2), "VG volatility sigma")
        nu = positive(params.get("nu", 0.25), "VG variance rate nu")
        omega = math.log(1.0 - theta * nu - 0.5 * sigma * sigma * nu) / nu
        g = rng.gamma(t_h / nu, nu, size=paths)
        z = rng.standard_normal(paths)
        log_s = math.log(s0) + (r + omega) * t_h + theta * g + sigma * np.sqrt(g) * z
        term = np.exp(log_s)
        return {
            "process": process, "status": "synthetic", "seed": seed,
            "terminal_mean": float(term.mean()),
            "terminal_sd": float(term.std(ddof=1)) if paths > 1 else 0.0,
        }

    if process == "cox_process":
        # Doubly stochastic Cox process driven by OU intensity floored at 0
        lam0 = positive(params.get("lam0", 2.0), "Initial intensity")
        kap = positive(params.get("kappa", 1.5), "Intensity mean reversion")
        th = positive(params.get("theta", 2.0), "Long-run intensity")
        sig = positive(params.get("sigma", 0.5), "Intensity vol")
        lam_cur = np.full(paths, lam0, dtype=float)
        counts = np.zeros(paths, dtype=float)
        sq_dt = math.sqrt(dt)
        for _ in range(steps):
            lam_pos = np.maximum(lam_cur, 0.0)
            counts += rng.poisson(lam_pos * dt)
            lam_cur = lam_cur + kap * (th - lam_cur) * dt + sig * sq_dt * rng.standard_normal(paths)
        return {
            "process": process, "status": "synthetic", "seed": seed,
            "simulated_mean_count": float(counts.mean()),
            "simulated_variance_count": float(counts.var(ddof=1)) if paths > 1 else 0.0,
        }

    raise ValueError("Process must be merton_jump_diffusion, heston, hawkes, fbm, sde_solver, compound_poisson, variance_gamma, or cox_process.")


def barrier_hitting_probability(
    spot: float,
    target: float,
    stop_loss: float,
    drift: float,
    volatility: float,
    horizon: float | None = None,
    steps: int = 252,
    paths: int = 5000,
    seed: int = 0,
) -> dict:
    """Analytical infinite-horizon & seeded finite-horizon probability of hitting target before stop-loss."""
    s0 = positive(spot, "Spot")
    u = positive(target, "Target")
    l = positive(stop_loss, "Stop-loss")
    if not l < s0 < u:
        raise ValueError("Require stop_loss < spot < target.")
    mu = number(drift, "Annual drift")
    sigma = positive(volatility, "Annual volatility")

    # Analytical continuous-monitoring formula on log-price Brownian motion with drift nu = mu - 0.5*sigma^2
    nu = mu - 0.5 * sigma * sigma
    if abs(nu) < 1e-10:
        p_target_inf = math.log(s0 / l) / math.log(u / l)
    else:
        alpha = 2.0 * nu / (sigma * sigma)
        ratio_sl = l / s0
        ratio_ul = l / u
        # P(hit U before L) = (1 - (L/S0)^alpha) / (1 - (L/U)^alpha)
        p_target_inf = (-math.expm1(alpha * math.log(ratio_sl))) / (-math.expm1(alpha * math.log(ratio_ul)))
    p_target_inf = min(1.0, max(0.0, p_target_inf))

    out: dict = {
        "spot": s0,
        "target": u,
        "stop_loss": l,
        "analytical_infinite_horizon_target_prob": p_target_inf,
        "analytical_infinite_horizon_stop_prob": 1.0 - p_target_inf,
        "assumptions": "Continuous GBM monitoring with constant drift/vol and no overnight gaps.",
    }
    if horizon is not None:
        t_h = positive(horizon, "Horizon (years)")
        steps = integer(steps, 1, 2000, "Steps")
        paths = integer(paths, 50, 20_000, "Paths")
        rng = np.random.default_rng(integer(seed, 0, 2**32 - 1, "Seed"))
        dt = t_h / steps
        drift_step = nu * dt
        vol_step = sigma * math.sqrt(dt)
        log_s = np.full(paths, math.log(s0), dtype=float)
        log_u, log_l = math.log(u), math.log(l)
        hit_target = np.zeros(paths, dtype=bool)
        hit_stop = np.zeros(paths, dtype=bool)
        active = np.ones(paths, dtype=bool)
        for _ in range(steps):
            if not np.any(active):
                break
            log_s[active] += drift_step + vol_step * rng.standard_normal(int(np.sum(active)))
            tu = active & (log_s >= log_u)
            tl = active & (log_s <= log_l)
            hit_target |= tu
            hit_stop |= tl
            active &= ~(tu | tl)
        pt = float(np.mean(hit_target))
        ps = float(np.mean(hit_stop))
        pe = max(0.0, 1.0 - pt - ps)
        out.update({
            "horizon_years": t_h,
            "mc_target_before_stop_prob": pt,
            "mc_stop_before_target_prob": ps,
            "mc_neither_hit_prob": pe,
            "mc_probability_sum": pt + ps + pe,
            "mc_standard_error": math.sqrt(pt * (1.0 - pt) / paths),
            "seed": seed,
        })
    return out


def ito_lemma_transform(drift_mu: float, vol_sigma: float, f_expr: str, spot: float) -> dict:
    """Compute Ito's lemma drift and diffusion of f(X_t) at spot for dX = mu dt + sigma dW."""
    x0 = number(spot, "State X_t")
    mu = number(drift_mu, "Drift mu")
    sigma = number(vol_sigma, "Volatility sigma")
    node = _parse_expr(f_expr)
    ad = _eval_ast(node, {"x": _Dual(x0, 1.0)})
    f0 = float(ad.val if isinstance(ad, _Dual) else ad)
    fx = float(ad.der if isinstance(ad, _Dual) else 0.0)
    h = 1e-5 * max(1.0, abs(x0))
    f_hi = float(_eval_ast(node, {"x": x0 + h}))
    f_lo = float(_eval_ast(node, {"x": x0 - h}))
    fxx = (f_hi - 2.0 * f0 + f_lo) / (h * h)
    transformed_drift = fx * mu + 0.5 * fxx * sigma * sigma
    transformed_diffusion = fx * sigma
    return {
        "f_value": f0,
        "df_dx": fx,
        "d2f_dx2": fxx,
        "transformed_drift": transformed_drift,
        "transformed_diffusion": transformed_diffusion,
    }


# ── Domain 21: Quasi-Monte Carlo, Variance Reduction & MCMC ───────────────────

def _halton_seq(dim: int, n: int, skip: int = 0) -> np.ndarray:
    out = np.empty((n, dim), dtype=float)
    for d in range(dim):
        base = _PRIMES[d]
        for idx in range(n):
            k = idx + 1 + skip
            f = 1.0
            r = 0.0
            while k > 0:
                f /= base
                r += f * (k % base)
                k //= base
            out[idx, d] = r
    return out


def _sobol_seq(dim: int, n: int, skip: int = 0) -> np.ndarray:
    if dim > 8:
        raise ValueError("Sobol sequence supports up to 8 dimensions.")
    bits = 30
    scale = float(1 << bits)
    v_dirs = np.zeros((dim, bits), dtype=np.uint64)
    for j in range(bits):
        v_dirs[0, j] = np.uint64(1 << (bits - 1 - j))
    for d in range(1, dim):
        s, a, m_init = _SOBOL_INIT[d - 1]
        m = list(m_init)
        for k in range(s, bits):
            val = m[k - s] ^ (m[k - s] << s)
            for i in range(1, s):
                if (a >> (s - 1 - i)) & 1:
                    val ^= (m[k - i] << i)
            m.append(val)
        for j in range(bits):
            v_dirs[d, j] = np.uint64(m[j] << (bits - 1 - j))
    out = np.empty((n, dim), dtype=float)
    x_state = np.zeros(dim, dtype=np.uint64)
    for idx in range(1, n + skip + 1):
        # Gray code LSB: position of rightmost zero bit of (idx - 1)
        c = ((idx - 1) ^ idx).bit_length() - 1
        x_state ^= v_dirs[:, c]
        if idx > skip:
            out[idx - skip - 1] = x_state / scale
    return out


def quasi_monte_carlo(kind: str, dim: int, n_points: int, skip: int = 0) -> dict:
    """Generate Halton or Sobol low-discrepancy points in [0, 1)^dim."""
    d = integer(dim, 1, 8, "Dimension")
    n = integer(n_points, 1, 4096, "Number of points")
    sk = integer(skip, 0, 4096, "Skip count")
    if kind == "halton":
        pts = _halton_seq(d, n, sk)
    elif kind == "sobol":
        pts = _sobol_seq(d, n, sk)
    else:
        raise ValueError("QMC kind must be 'halton' or 'sobol'.")
    return {"kind": kind, "dim": d, "n_points": n, "points": pts.tolist()}


def variance_reduced_mc(
    integrand_expr: str,
    dim: int = 1,
    samples: int = 2000,
    method: str = "antithetic",
    control_expr: str | None = None,
    control_mean: float | None = None,
    seed: int = 0,
) -> dict:
    """Estimate E[f(U)] for U ~ Uniform([0,1]^dim) using variance reduction."""
    d = integer(dim, 1, 8, "Dimension")
    n = integer(samples, 20, 20_000, "Samples")
    rng = np.random.default_rng(integer(seed, 0, 2**32 - 1, "Seed"))
    node = _parse_expr(integrand_expr)

    def eval_rows(u: np.ndarray) -> np.ndarray:
        vals = np.empty(u.shape[0], dtype=float)
        for i in range(u.shape[0]):
            env = {f"x{j + 1}": float(u[i, j]) for j in range(d)}
            if d == 1:
                env["x"] = float(u[i, 0])
            vals[i] = float(_eval_ast(node, env))
        return vals

    if method == "standard":
        u = rng.uniform(0.0, 1.0, size=(n, d))
        y = eval_rows(u)
    elif method == "antithetic":
        half = max(10, n // 2)
        u = rng.uniform(0.0, 1.0, size=(half, d))
        y = 0.5 * (eval_rows(u) + eval_rows(1.0 - u))
    elif method == "latin_hypercube":
        u = np.empty((n, d), dtype=float)
        for j in range(d):
            perm = rng.permutation(n)
            u[:, j] = (perm + rng.uniform(0.0, 1.0, size=n)) / n
        y = eval_rows(u)
    elif method == "stratified":
        if d != 1:
            raise ValueError("1D stratified sampler requires dim=1.")
        u = ((np.arange(n, dtype=float) + rng.uniform(0.0, 1.0, size=n)) / n)[:, None]
        y = eval_rows(u)
    elif method == "control_variate":
        if control_expr is None or control_mean is None:
            raise ValueError("Control variate method requires control_expr and control_mean.")
        c_node = _parse_expr(control_expr)
        c_mu = number(control_mean, "Known control mean")
        u = rng.uniform(0.0, 1.0, size=(n, d))
        y_raw = eval_rows(u)
        c_vals = np.empty(n, dtype=float)
        for i in range(n):
            env = {f"x{j + 1}": float(u[i, j]) for j in range(d)}
            if d == 1:
                env["x"] = float(u[i, 0])
            c_vals[i] = float(_eval_ast(c_node, env))
        var_c = float(np.var(c_vals, ddof=1))
        beta = float(np.cov(y_raw, c_vals, ddof=1)[0, 1] / var_c) if var_c > 0 else 0.0
        y = y_raw - beta * (c_vals - c_mu)
    else:
        raise ValueError("Method must be standard, antithetic, latin_hypercube, stratified, or control_variate.")

    est = float(np.mean(y))
    se = float(np.std(y, ddof=1) / math.sqrt(len(y)))
    return {
        "method": method,
        "estimate": est,
        "standard_error": se,
        "ci_95": [est - 1.959963984540054 * se, est + 1.959963984540054 * se],
        "effective_draws": len(y),
        "seed": seed,
    }


def mcmc_sample(
    log_target_expr: str,
    x0: list[float],
    steps: int = 2000,
    burn_in: int = 500,
    step_scale: float = 0.5,
    seed: int = 0,
) -> dict:
    """Random-walk Metropolis-Hastings MCMC with acceptance rate and ESS diagnostics."""
    cur = np.asarray(series(x0, "Initial state x0", 1), dtype=float)
    d = len(cur)
    if d > 8:
        raise ValueError("MCMC dimension bounded to 8.")
    n_steps = integer(steps, 100, 20_000, "Steps")
    burn = integer(burn_in, 0, n_steps - 50, "Burn-in")
    scale = positive(step_scale, "Proposal step scale")
    rng = np.random.default_rng(integer(seed, 0, 2**32 - 1, "Seed"))
    node = _parse_expr(log_target_expr)

    def log_p(vec: np.ndarray) -> float:
        env = {f"x{j + 1}": float(vec[j]) for j in range(d)}
        if d == 1:
            env["x"] = float(vec[0])
        return float(_eval_ast(node, env))

    cur_lp = log_p(cur)
    chain = np.empty((n_steps, d), dtype=float)
    accepted = 0
    for i in range(n_steps):
        prop = cur + scale * rng.standard_normal(d)
        try:
            prop_lp = log_p(prop)
        except ValueError:
            prop_lp = -math.inf
        if math.log(max(rng.uniform(), 1e-300)) < prop_lp - cur_lp:
            cur = prop
            cur_lp = prop_lp
            accepted += 1
        chain[i] = cur

    kept = chain[burn:]
    # Lag-1 autocorrelation ESS approximation per dimension
    ess = []
    for j in range(d):
        col = kept[:, j] - kept[:, j].mean()
        var = float(col @ col)
        rho1 = float(col[1:] @ col[:-1] / var) if var > 0 else 0.0
        rho1 = max(-0.99, min(0.99, rho1))
        ess.append(len(kept) * (1.0 - rho1) / (1.0 + rho1))

    return {
        "dimension": d,
        "retained_draws": len(kept),
        "acceptance_rate": accepted / n_steps,
        "posterior_mean": kept.mean(axis=0).tolist(),
        "posterior_sd": kept.std(axis=0, ddof=1).tolist(),
        "effective_sample_size": ess,
        "seed": seed,
    }


def fokker_planck_1d(drift_a: float, diffusion_b: float, x_min: float, x_max: float,
                     t_final: float, nx: int = 81, nt: int = 120, x0: float = 0.0) -> dict:
    """Solve 1D constant-coefficient Fokker-Planck density PDE dp/dt = -a dp/dx + 0.5 b^2 d2p/dx2."""
    a = number(drift_a, "Drift a")
    b = positive(diffusion_b, "Diffusion b")
    x_lo, x_hi = number(x_min, "x_min"), number(x_max, "x_max")
    if x_hi <= x_lo or not x_lo < x0 < x_hi:
        raise ValueError("Require x_min < x0 < x_max.")
    t_h = positive(t_final, "Final time")
    nx = integer(nx, 21, 301, "nx")
    nt = integer(nt, 20, 2000, "nt")
    xs = np.linspace(x_lo, x_hi, nx)
    dx = (x_hi - x_lo) / (nx - 1)
    dt = t_h / nt
    # Start with narrow Gaussian approximation of delta(x - x0)
    s0 = max(dx, 0.05 * (x_hi - x_lo))
    p = np.exp(-0.5 * ((xs - x0) / s0) ** 2)
    p /= float(np.trapezoid(p, xs) if hasattr(np, "trapezoid") else np.trapz(p, xs))
    from core.quant_core_math import _thomas_solve
    d_coef = 0.5 * b * b
    alpha = d_coef * dt / (dx * dx)
    beta = a * dt / (2.0 * dx)
    m = nx - 2
    sub = np.full(m - 1, -0.5 * (alpha + beta))
    diag = np.full(m, 1.0 + alpha)
    sup = np.full(m - 1, -0.5 * (alpha - beta))
    for _ in range(nt):
        rhs = 0.5 * (alpha + beta) * p[:-2] + (1.0 - alpha) * p[1:-1] + 0.5 * (alpha - beta) * p[2:]
        p[0] = p[-1] = 0.0
        p[1:-1] = np.maximum(0.0, _thomas_solve(sub, diag, sup, rhs))
    mass = float(np.trapezoid(p, xs) if hasattr(np, "trapezoid") else np.trapz(p, xs))
    mean_est = float(np.trapezoid(xs * p, xs) if hasattr(np, "trapezoid") else np.trapz(xs * p, xs)) / max(mass, 1e-12)
    return {"x": xs.tolist(), "density": p.tolist(), "total_mass": mass, "density_mean": mean_est}


def importance_sampling(integrand_expr: str, target_sd: float = 1.0, proposal_mean: float = 2.0,
                        proposal_sd: float = 1.0, samples: int = 2000, seed: int = 0) -> dict:
    """Estimate E_P[f(X)] for X ~ N(0, target_sd^2) via shifted Normal proposal N(proposal_mean, proposal_sd^2)."""
    s_t = positive(target_sd, "Target SD")
    mu_q = number(proposal_mean, "Proposal mean")
    s_q = positive(proposal_sd, "Proposal SD")
    n = integer(samples, 50, 20_000, "Samples")
    rng = np.random.default_rng(integer(seed, 0, 2**32 - 1, "Seed"))
    node = _parse_expr(integrand_expr)
    xs = mu_q + s_q * rng.standard_normal(n)
    log_w = (
        -0.5 * ((xs / s_t) ** 2) - math.log(s_t)
        + 0.5 * (((xs - mu_q) / s_q) ** 2) + math.log(s_q)
    )
    weights = np.exp(log_w)
    f_vals = np.array([float(_eval_ast(node, {"x": float(xv)})) for xv in xs])
    weighted = f_vals * weights
    est = float(np.mean(weighted))
    se = float(np.std(weighted, ddof=1) / math.sqrt(n))
    ess = float((np.sum(weights) ** 2) / np.sum(weights ** 2))
    return {"method": "importance_sampling", "estimate": est, "standard_error": se, "effective_sample_size": ess, "seed": seed}


def rejection_sampling(log_target_expr: str, low: float, high: float, max_log_density: float,
                       n_target: int = 500, seed: int = 0) -> dict:
    """Uniform-envelope rejection sampler over bounded [low, high]."""
    lo, hi = number(low, "low"), number(high, "high")
    if lo >= hi:
        raise ValueError("Require low < high.")
    m_log = number(max_log_density, "Upper log density bound")
    n_req = integer(n_target, 10, 5000, "Target samples")
    rng = np.random.default_rng(integer(seed, 0, 2**32 - 1, "Seed"))
    node = _parse_expr(log_target_expr)
    accepted = []
    attempts = 0
    while len(accepted) < n_req and attempts < n_req * 100:
        attempts += 1
        cand = float(rng.uniform(lo, hi))
        lp = float(_eval_ast(node, {"x": cand}))
        if math.log(max(float(rng.uniform()), 1e-300)) <= lp - m_log:
            accepted.append(cand)
    return {
        "method": "rejection_sampling",
        "accepted_count": len(accepted),
        "attempts": attempts,
        "acceptance_rate": len(accepted) / max(attempts, 1),
        "sample_mean": float(np.mean(accepted)) if accepted else None,
        "samples": accepted[:200],
        "seed": seed,
    }


def gibbs_bivariate_normal(rho: float, steps: int = 1500, burn_in: int = 300, seed: int = 0) -> dict:
    """Gibbs sampler for standard bivariate normal with correlation rho."""
    r = number(rho, "Correlation rho")
    if not -0.999 <= r <= 0.999:
        raise ValueError("rho must lie in [-0.999, 0.999].")
    n_steps = integer(steps, 100, 10_000, "Steps")
    burn = integer(burn_in, 0, n_steps - 50, "Burn-in")
    rng = np.random.default_rng(integer(seed, 0, 2**32 - 1, "Seed"))
    cond_sd = math.sqrt(1.0 - r * r)
    x = y = 0.0
    chain = np.empty((n_steps, 2), dtype=float)
    for i in range(n_steps):
        x = r * y + cond_sd * float(rng.standard_normal())
        y = r * x + cond_sd * float(rng.standard_normal())
        chain[i] = (x, y)
    kept = chain[burn:]
    return {
        "method": "gibbs_sampling",
        "sample_means": kept.mean(axis=0).tolist(),
        "sample_correlation": float(np.corrcoef(kept, rowvar=False)[0, 1]),
        "seed": seed,
    }


def hmc_sample(log_target_expr: str, x0: list[float], steps: int = 600, burn_in: int = 150,
               step_size: float = 0.2, leapfrog_steps: int = 10, seed: int = 0) -> dict:
    """Hamiltonian Monte Carlo (leapfrog integrator) using dual-number gradients."""
    cur = np.asarray(series(x0, "Initial x0", 1), dtype=float)
    d = len(cur)
    if d > 6:
        raise ValueError("HMC dimension bounded to 6.")
    n_steps = integer(steps, 50, 5000, "Steps")
    burn = integer(burn_in, 0, n_steps - 20, "Burn-in")
    eps = positive(step_size, "Leapfrog step size")
    n_lf = integer(leapfrog_steps, 2, 40, "Leapfrog steps")
    rng = np.random.default_rng(integer(seed, 0, 2**32 - 1, "Seed"))
    node = _parse_expr(log_target_expr)

    def lp_grad(vec: np.ndarray) -> tuple[float, np.ndarray]:
        base = {f"x{j + 1}": float(vec[j]) for j in range(d)}
        if d == 1:
            base["x"] = float(vec[0])
        lp = float(_eval_ast(node, base))
        grad = np.zeros(d, dtype=float)
        for j in range(d):
            env = {k: _Dual(v, 0.0) for k, v in base.items()}
            env[f"x{j + 1}"] = _Dual(float(vec[j]), 1.0)
            if d == 1:
                env["x"] = _Dual(float(vec[0]), 1.0)
            res = _eval_ast(node, env)
            grad[j] = float(res.der if isinstance(res, _Dual) else 0.0)
        return lp, grad

    chain = np.empty((n_steps, d), dtype=float)
    accepted = 0
    cur_lp, cur_g = lp_grad(cur)
    for i in range(n_steps):
        q = cur.copy()
        p0 = rng.standard_normal(d)
        p = p0 + 0.5 * eps * cur_g
        g = cur_g
        for lf in range(n_lf):
            q = q + eps * p
            prop_lp, g = lp_grad(q)
            if lf != n_lf - 1:
                p = p + eps * g
        p = p + 0.5 * eps * g
        cur_h = -cur_lp + 0.5 * float(p0 @ p0)
        prop_h = -prop_lp + 0.5 * float(p @ p)
        if math.log(max(float(rng.uniform()), 1e-300)) < cur_h - prop_h:
            cur, cur_lp, cur_g = q, prop_lp, g
            accepted += 1
        chain[i] = cur
    kept = chain[burn:]
    return {
        "method": "hmc",
        "acceptance_rate": accepted / n_steps,
        "posterior_mean": kept.mean(axis=0).tolist(),
        "posterior_sd": kept.std(axis=0, ddof=1).tolist(),
        "seed": seed,
    }


def particle_filter_1d(observations: list[float], process_sd: float = 0.2,
                       obs_sd: float = 0.5, phi: float = 0.95,
                       n_particles: int = 300, seed: int = 0) -> dict:
    """Sequential Monte Carlo bootstrap particle filter for latent AR(1) state with Gaussian observations."""
    obs = series(observations, "Observations", 4)
    q_sd = positive(process_sd, "Process SD")
    r_sd = positive(obs_sd, "Observation SD")
    ar = number(phi, "State persistence phi")
    n_p = integer(n_particles, 50, 2000, "Particles")
    rng = np.random.default_rng(integer(seed, 0, 2**32 - 1, "Seed"))

    particles = rng.normal(obs[0], r_sd, size=n_p)
    filtered_means = []
    filtered_sds = []
    log_lik = 0.0
    for y in obs:
        particles = ar * particles + q_sd * rng.standard_normal(n_p)
        log_w = -0.5 * (((y - particles) / r_sd) ** 2) - math.log(r_sd * math.sqrt(2.0 * math.pi))
        m_lw = float(np.max(log_w))
        w = np.exp(log_w - m_lw)
        w_sum = float(np.sum(w))
        log_lik += m_lw + math.log(w_sum / n_p)
        w /= w_sum
        mean = float(w @ particles)
        var = float(w @ ((particles - mean) ** 2))
        filtered_means.append(mean)
        filtered_sds.append(math.sqrt(max(0.0, var)))
        # Systematic resampling
        positions = (np.arange(n_p) + rng.uniform()) / n_p
        cumsum = np.cumsum(w)
        cumsum[-1] = 1.0
        idx = np.searchsorted(cumsum, positions)
        particles = particles[idx]

    return {
        "method": "bootstrap_particle_filter",
        "filtered_means": filtered_means,
        "filtered_sds": filtered_sds,
        "log_likelihood": log_lik,
        "seed": seed,
    }
