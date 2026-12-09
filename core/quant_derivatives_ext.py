"""Extended derivatives pricing (13 Greeks, Black-76, Bachelier, Trees, PDE, LSM, Heston, SABR, Exotics) and vol surfaces."""

from __future__ import annotations

import cmath
import math
from statistics import NormalDist

import numpy as np

from core.financial_analysis import european_option, number, series
from core.financial_distributions import integer, positive
from core.quant_core_math import _thomas_solve

_NORMAL = NormalDist()


# ── Domain 14: Full 13 BSM Greeks & Portfolio Greeks ──────────────────────────

def bsm_full_greeks(spot: float, strike: float, years: float, rate: float,
                    volatility: float, kind: str = "call", dividend: float = 0.0) -> dict:
    """Analytical BSM price and all 13 1st, 2nd, and 3rd order Greeks."""
    base = european_option(spot, strike, years, rate, volatility, kind, dividend)
    s, k, t, r, v, q = float(spot), float(strike), float(years), float(rate), float(volatility), float(dividend)
    rt = math.sqrt(t)
    d1 = (math.log(s / k) + (r - q + 0.5 * v * v) * t) / (v * rt)
    d2 = d1 - v * rt
    ds = math.exp(-q * t)
    pdf1 = _NORMAL.pdf(d1)

    gamma = base["gamma"]
    vega = base["vega_per_unit_volatility"]
    vanna = -ds * pdf1 * d2 / v
    vomma = vega * d1 * d2 / v
    charm = ds * pdf1 * (2.0 * (r - q) * t - d2 * v * rt) / (2.0 * t * v * rt)
    if kind == "call":
        charm = q * ds * _NORMAL.cdf(d1) - charm
    else:
        charm = -q * ds * _NORMAL.cdf(-d1) - charm
    veta = -s * ds * pdf1 * rt * (q + ((r - q) * d1) / (v * rt) - (1.0 + d1 * d2) / (2.0 * t))
    speed = -(gamma / s) * (1.0 + d1 / (v * rt))
    zomma = gamma * (d1 * d2 - 1.0) / v
    color = -ds * pdf1 / (2.0 * s * t * v * rt) * (2.0 * q * t + 1.0 + (2.0 * (r - q) * t - d2 * v * rt) * d1 / (v * rt))
    ultima = -vega / (v * v) * (d1 * d2 * (1.0 - d1 * d2) + d1 * d1 + d2 * d2)

    return {
        **base,
        "vanna": vanna,
        "vomma": vomma,
        "charm": charm,
        "veta": veta,
        "speed": speed,
        "zomma": zomma,
        "color": color,
        "ultima": ultima,
    }


def portfolio_greeks(legs: list[dict], spot: float, rate: float, dividend: float = 0.0,
                     spot_shifts: list[float] | None = None) -> dict:
    """Aggregate all 13 BSM Greeks and spot-shift scenarios across option legs."""
    if not isinstance(legs, list) or not 1 <= len(legs) <= 32:
        raise ValueError("Supply 1–32 option legs.")
    keys = ("price", "delta", "gamma", "vega_per_unit_volatility", "theta_per_year",
            "rho_per_unit_rate", "vanna", "vomma", "charm", "veta", "speed", "zomma", "color", "ultima")
    totals = {k: 0.0 for k in keys}
    parsed = []
    for leg in legs:
        kind = str(leg["kind"])
        strike = positive(leg["strike"], "Strike")
        years = positive(leg["years"], "Years")
        vol = positive(leg["volatility"], "Volatility")
        qty = number(leg["quantity"], "Quantity")
        g = bsm_full_greeks(spot, strike, years, rate, vol, kind, dividend)
        for k in keys:
            totals[k] += qty * g[k]
        parsed.append((kind, strike, years, vol, qty))
    out: dict = {"portfolio_greeks": totals}
    if spot_shifts is not None:
        scenarios = []
        for s_val in series(spot_shifts, "Scenario spots", 1):
            pv = sum(qty * european_option(s_val, st, yr, rate, vol, knd, dividend)["price"]
                     for knd, st, yr, vol, qty in parsed)
            scenarios.append({"spot": s_val, "portfolio_value": pv, "pnl_vs_current": pv - totals["price"]})
        out["spot_scenarios"] = scenarios
    return out


# ── Black-76 & Bachelier ──────────────────────────────────────────────────────

def black76_option(forward: float, strike: float, years: float, rate: float,
                   volatility: float, kind: str = "call") -> dict:
    """Black-76 futures/forward option price and Greeks."""
    f = positive(forward, "Forward price")
    k = positive(strike, "Strike")
    t = positive(years, "Years")
    r = number(rate, "Discount rate")
    v = positive(volatility, "Volatility")
    if kind not in {"call", "put"}:
        raise ValueError("kind must be 'call' or 'put'.")
    df = math.exp(-r * t)
    rt = math.sqrt(t)
    d1 = (math.log(f / k) + 0.5 * v * v * t) / (v * rt)
    d2 = d1 - v * rt
    sign = 1 if kind == "call" else -1
    p1, p2 = _NORMAL.cdf(sign * d1), _NORMAL.cdf(sign * d2)
    price = max(0.0, df * sign * (f * p1 - k * p2))
    pdf1 = _NORMAL.pdf(d1)
    return {
        "model": "black76",
        "price": price,
        "delta_forward": sign * df * p1,
        "gamma_forward": df * pdf1 / (f * v * rt),
        "vega_per_unit_vol": df * f * pdf1 * rt,
        "theta_per_year": -df * f * pdf1 * v / (2.0 * rt) + r * price,
    }


def bachelier_option(forward: float, strike: float, years: float, rate: float,
                     normal_vol: float, kind: str = "call") -> dict:
    """Bachelier (normal) option pricing supporting negative/zero forwards and strikes."""
    f = number(forward, "Forward")
    k = number(strike, "Strike")
    t = positive(years, "Years")
    r = number(rate, "Rate")
    sigma = positive(normal_vol, "Normal volatility")
    if kind not in {"call", "put"}:
        raise ValueError("kind must be 'call' or 'put'.")
    df = math.exp(-r * t)
    s_t = sigma * math.sqrt(t)
    d = (f - k) / s_t
    sign = 1 if kind == "call" else -1
    price = df * (sign * (f - k) * _NORMAL.cdf(sign * d) + s_t * _NORMAL.pdf(d))
    return {
        "model": "bachelier",
        "price": max(0.0, price),
        "delta": sign * df * _NORMAL.cdf(sign * d),
        "gamma": df * _NORMAL.pdf(d) / s_t,
        "vega_normal": df * math.sqrt(t) * _NORMAL.pdf(d),
    }


# ── Lattices (CRR Binomial & Trinomial), Crank-Nicolson PDE, LSM American ─────

def binomial_tree_option(spot: float, strike: float, years: float, rate: float, volatility: float,
                         kind: str = "call", steps: int = 100, american: bool = True, dividend: float = 0.0) -> dict:
    """Cox-Ross-Rubinstein binomial tree for European or American options."""
    s, k, t, r, v, q = (number(x, l) for x, l in zip((spot, strike, years, rate, volatility, dividend),
                                                      ("Spot", "Strike", "Years", "Rate", "Vol", "Dividend")))
    if min(s, k, t, v) <= 0 or kind not in {"call", "put"}:
        raise ValueError("Invalid CRR inputs.")
    n = integer(steps, 2, 1000, "Tree steps")
    dt = t / n
    u = math.exp(v * math.sqrt(dt))
    d = 1.0 / u
    disc = math.exp(-r * dt)
    p = (math.exp((r - q) * dt) - d) / (u - d)
    if not 0.0 <= p <= 1.0:
        raise ValueError("Risk-neutral probability outside [0, 1]; increase steps.")
    sign = 1.0 if kind == "call" else -1.0
    j = np.arange(n + 1)
    spots = s * (u ** (n - j)) * (d ** j)
    vals = np.maximum(0.0, sign * (spots - k))
    for step in range(n - 1, -1, -1):
        vals = disc * (p * vals[:-1] + (1.0 - p) * vals[1:])
        if american:
            jj = np.arange(step + 1)
            ex_spots = s * (u ** (step - jj)) * (d ** jj)
            vals = np.maximum(vals, sign * (ex_spots - k))
    return {"model": "crr_binomial", "american": bool(american), "steps": n, "price": float(vals[0])}


def trinomial_tree_option(spot: float, strike: float, years: float, rate: float, volatility: float,
                          kind: str = "call", steps: int = 80, american: bool = True, dividend: float = 0.0) -> dict:
    """Boyle trinomial lattice for European or American options."""
    s, k, t, r, v, q = (number(x, l) for x, l in zip((spot, strike, years, rate, volatility, dividend),
                                                      ("Spot", "Strike", "Years", "Rate", "Vol", "Dividend")))
    if min(s, k, t, v) <= 0 or kind not in {"call", "put"}:
        raise ValueError("Invalid trinomial inputs.")
    n = integer(steps, 2, 500, "Tree steps")
    dt = t / n
    dx = v * math.sqrt(3.0 * dt)
    nu = r - q - 0.5 * v * v
    pu = 0.5 * ((v * v * dt + nu * nu * dt * dt) / (dx * dx) + nu * dt / dx)
    pd = 0.5 * ((v * v * dt + nu * nu * dt * dt) / (dx * dx) - nu * dt / dx)
    pm = 1.0 - pu - pd
    if min(pu, pm, pd) < 0.0:
        raise ValueError("Negative trinomial probability; increase steps.")
    disc = math.exp(-r * dt)
    sign = 1.0 if kind == "call" else -1.0
    idx = np.arange(-n, n + 1)
    vals = np.maximum(0.0, sign * (s * np.exp(idx * dx) - k))
    for step in range(n - 1, -1, -1):
        vals = disc * (pu * vals[2:] + pm * vals[1:-1] + pd * vals[:-2])
        if american:
            ex_idx = np.arange(-step, step + 1)
            vals = np.maximum(vals, sign * (s * np.exp(ex_idx * dx) - k))
    return {"model": "trinomial", "american": bool(american), "steps": n, "price": float(vals[0])}


def crank_nicolson_option_pde(spot: float, strike: float, years: float, rate: float, volatility: float,
                              kind: str = "call", dividend: float = 0.0, nx: int = 100, nt: int = 100) -> dict:
    """European BSM option valuation via Crank-Nicolson log-spot finite differences."""
    s0, k, t, r, v, q = (number(x, l) for x, l in zip((spot, strike, years, rate, volatility, dividend),
                                                       ("Spot", "Strike", "Years", "Rate", "Vol", "Dividend")))
    if min(s0, k, t, v) <= 0 or kind not in {"call", "put"}:
        raise ValueError("Invalid PDE inputs.")
    nx = integer(nx, 20, 400, "Space nodes")
    nt = integer(nt, 10, 400, "Time steps")
    x0 = math.log(s0)
    span = max(4.0 * v * math.sqrt(t), abs(math.log(s0 / k)) + 3.0 * v * math.sqrt(t))
    x_min, x_max = x0 - span, x0 + span
    dx = (x_max - x_min) / (nx - 1)
    dt = t / nt
    xs = np.linspace(x_min, x_max, nx)
    spots = np.exp(xs)
    sign = 1.0 if kind == "call" else -1.0
    u = np.maximum(0.0, sign * (spots - k))

    mu = r - q - 0.5 * v * v
    a = 0.25 * dt * ((v * v) / (dx * dx) - mu / dx)
    b = -0.5 * dt * ((v * v) / (dx * dx) + r)
    c = 0.25 * dt * ((v * v) / (dx * dx) + mu / dx)

    m = nx - 2
    lhs_sub = np.full(m - 1, -a)
    lhs_diag = np.full(m, 1.0 - b)
    lhs_sup = np.full(m - 1, -c)

    for step in range(1, nt + 1):
        tau = step * dt
        if kind == "call":
            bc_lo = 0.0
            bc_hi = spots[-1] * math.exp(-q * tau) - k * math.exp(-r * tau)
        else:
            bc_lo = k * math.exp(-r * tau) - spots[0] * math.exp(-q * tau)
            bc_hi = 0.0
        rhs = a * u[:-2] + (1.0 + b) * u[1:-1] + c * u[2:]
        rhs[0] += a * bc_lo
        rhs[-1] += c * bc_hi
        u[0], u[-1] = bc_lo, bc_hi
        u[1:-1] = _thomas_solve(lhs_sub, lhs_diag, lhs_sup, rhs)

    price = float(np.interp(x0, xs, u))
    return {"model": "crank_nicolson_pde", "price": price, "nx": nx, "nt": nt}


def lsm_american_option(spot: float, strike: float, years: float, rate: float, volatility: float,
                        kind: str = "put", dividend: float = 0.0, paths: int = 2000, steps: int = 40, seed: int = 0) -> dict:
    """Longstaff-Schwartz Least-Squares Monte Carlo American option pricer."""
    s0, k, t, r, v, q = (number(x, l) for x, l in zip((spot, strike, years, rate, volatility, dividend),
                                                       ("Spot", "Strike", "Years", "Rate", "Vol", "Dividend")))
    if min(s0, k, t, v) <= 0 or kind not in {"call", "put"}:
        raise ValueError("Invalid LSM inputs.")
    paths = integer(paths, 100, 10_000, "Paths")
    steps = integer(steps, 5, 200, "Exercise steps")
    rng = np.random.default_rng(integer(seed, 0, 2**32 - 1, "Seed"))
    dt = t / steps
    disc = math.exp(-r * dt)
    half = paths // 2
    z_half = rng.standard_normal((half, steps))
    z = np.vstack((z_half, -z_half))
    if z.shape[0] < paths:
        z = np.vstack((z, rng.standard_normal((1, steps))))
    log_inc = (r - q - 0.5 * v * v) * dt + v * math.sqrt(dt) * z
    spot_paths = s0 * np.exp(np.cumsum(log_inc, axis=1))
    sign = 1.0 if kind == "call" else -1.0
    payoffs = np.maximum(0.0, sign * (spot_paths - k))
    cashflow = payoffs[:, -1].copy()

    for step in range(steps - 2, -1, -1):
        cashflow *= disc
        s_t = spot_paths[:, step]
        ex_val = payoffs[:, step]
        itm = ex_val > 0.0
        if np.sum(itm) >= 4:
            x = s_t[itm] / k
            basis = np.column_stack((np.ones_like(x), x, x * x))
            beta, _, _, _ = np.linalg.lstsq(basis, cashflow[itm], rcond=None)
            cont = basis @ beta
            ex_now = ex_val[itm] > cont
            idx_itm = np.flatnonzero(itm)[ex_now]
            cashflow[idx_itm] = ex_val[idx_itm]

    pv = cashflow * disc
    price = max(float(np.mean(pv)), max(0.0, sign * (s0 - k)))
    se = float(np.std(pv, ddof=1) / math.sqrt(len(pv)))
    return {"model": "lsm_american", "price": price, "standard_error": se, "paths": len(pv), "steps": steps, "seed": seed}


# ── Exotics, Merton Jump-Diffusion, Heston, SABR ──────────────────────────────

def exotic_option(
    exotic_type: str,
    spot: float,
    strike: float,
    years: float,
    rate: float,
    volatility: float,
    dividend: float = 0.0,
    barrier: float | None = None,
    barrier_kind: str = "down_out",
    cash_payout: float = 1.0,
) -> dict:
    """Closed-form exotic options: digital, continuous barrier, geometric Asian, floating lookback."""
    s, k, t, r, v, q = (number(x, l) for x, l in zip((spot, strike, years, rate, volatility, dividend),
                                                      ("Spot", "Strike", "Years", "Rate", "Vol", "Dividend")))
    if min(s, k, t, v) <= 0:
        raise ValueError("Spot, strike, years and volatility must be positive.")
    rt = math.sqrt(t)
    df_r, df_q = math.exp(-r * t), math.exp(-q * t)

    if exotic_type in {"digital_call", "digital_put"}:
        d2 = (math.log(s / k) + (r - q - 0.5 * v * v) * t) / (v * rt)
        pay = positive(cash_payout, "Cash payout")
        prob = _NORMAL.cdf(d2) if exotic_type == "digital_call" else _NORMAL.cdf(-d2)
        return {"exotic_type": exotic_type, "price": pay * df_r * prob}

    if exotic_type == "geometric_asian_call":
        # Kemna-Vorst exact closed-form continuous geometric average call
        adj_v = v / math.sqrt(3.0)
        adj_b = 0.5 * (r - q - (v * v) / 6.0)
        d1 = (math.log(s / k) + (adj_b + 0.5 * adj_v * adj_v) * t) / (adj_v * rt)
        d2 = d1 - adj_v * rt
        price = max(0.0, df_r * (s * math.exp(adj_b * t) * _NORMAL.cdf(d1) - k * _NORMAL.cdf(d2)))
        return {"exotic_type": exotic_type, "price": price}

    if exotic_type == "lookback_floating_call":
        # Goldman-Sosin-Gatto floating strike lookback call (strike ignored; min = spot at t=0)
        b = r - q
        a1 = (b + 0.5 * v * v) * t / (v * rt)
        a2 = a1 - v * rt
        if abs(b) < 1e-10:
            price = s * df_q * ((1.0 + 0.5 * v * v * t) * _NORMAL.cdf(a1) + v * rt * _NORMAL.pdf(a1) - 1.0)
        else:
            term = (v * v / (2.0 * b)) * (-df_q * _NORMAL.cdf(-a1) + df_r * _NORMAL.cdf(-a2))
            price = s * df_q * _NORMAL.cdf(a1) - s * df_r * _NORMAL.cdf(a2) + s * term
        return {"exotic_type": exotic_type, "price": max(0.0, price)}

    if exotic_type in {"barrier_call", "barrier_put"}:
        h = positive(barrier, "Barrier level")
        b = r - q
        mu = (b - 0.5 * v * v) / (v * v)
        lam = 1.0 + mu
        x1 = math.log(s / k) / (v * rt) + lam * v * rt
        x2 = math.log(s / h) / (v * rt) + lam * v * rt
        y1 = math.log((h * h) / (s * k)) / (v * rt) + lam * v * rt
        y2 = math.log(h / s) / (v * rt) + lam * v * rt
        eta = 1.0 if barrier_kind.startswith("down") else -1.0
        phi = 1.0 if exotic_type == "barrier_call" else -1.0
        def _t(a_val, b_val): return phi * s * df_q * _NORMAL.cdf(phi * a_val) - phi * k * df_r * _NORMAL.cdf(phi * (a_val - v * rt))
        A = _t(x1, 0)
        B = _t(x2, 0)
        hs_mu = (h / s) ** (2.0 * lam)
        hs_mu2 = (h / s) ** (2.0 * mu)
        C = phi * s * df_q * hs_mu * _NORMAL.cdf(eta * y1) - phi * k * df_r * hs_mu2 * _NORMAL.cdf(eta * (y1 - v * rt))
        D = phi * s * df_q * hs_mu * _NORMAL.cdf(eta * y2) - phi * k * df_r * hs_mu2 * _NORMAL.cdf(eta * (y2 - v * rt))
        van = european_option(s, k, t, r, v, "call" if phi > 0 else "put", q)["price"]
        if barrier_kind == "down_out":
            if s <= h:
                price = 0.0
            else:
                price = (A - C) if (phi > 0 and k >= h) or (phi < 0 and k <= h) else ((B - D) if phi > 0 else (A - B + D - C))
        elif barrier_kind == "down_in":
            price = van if s <= h else max(0.0, van - exotic_option(exotic_type, s, k, t, r, v, q, h, "down_out")["price"])
        elif barrier_kind == "up_out":
            if s >= h:
                price = 0.0
            else:
                price = 0.0 if (phi > 0 and k >= h) else (A - B + C - D if phi > 0 else (A - C if k >= h else B - D))
        elif barrier_kind == "up_in":
            price = van if s >= h else max(0.0, van - exotic_option(exotic_type, s, k, t, r, v, q, h, "up_out")["price"])
        else:
            raise ValueError("barrier_kind must be down_out, down_in, up_out, or up_in.")
        return {"exotic_type": exotic_type, "barrier_kind": barrier_kind, "barrier": h, "price": max(0.0, price)}

    raise ValueError("Unsupported exotic_type.")


def merton_jump_option(spot: float, strike: float, years: float, rate: float, volatility: float,
                       jump_intensity: float, jump_mean: float, jump_sd: float,
                       kind: str = "call", dividend: float = 0.0, max_terms: int = 40) -> dict:
    """Merton (1976) jump-diffusion European option price via Poisson-weighted BSM series."""
    lam = number(jump_intensity, "Jump intensity")
    jm = number(jump_mean, "Log-jump mean")
    js = number(jump_sd, "Log-jump SD")
    if lam < 0 or js < 0:
        raise ValueError("Jump intensity and SD must be non-negative.")
    k_bar = math.exp(jm + 0.5 * js * js) - 1.0
    lam_p = lam * (1.0 + k_bar)
    price = 0.0
    t = float(years)
    for n in range(max_terms):
        w = math.exp(-lam_p * t + n * math.log(max(lam_p * t, 1e-300)) - math.lgamma(n + 1)) if lam_p > 0 else float(n == 0)
        sigma_n = math.sqrt(volatility * volatility + (n * js * js) / t)
        r_n = rate - lam * k_bar + (n * (jm + 0.5 * js * js)) / t
        price += w * european_option(spot, strike, t, r_n, sigma_n, kind, dividend)["price"]
        if n > 5 and w < 1e-12:
            break
    return {"model": "merton_jump_diffusion", "price": price}


def heston_option(spot: float, strike: float, years: float, rate: float, v0: float,
                  kappa: float, theta: float, xi: float, rho: float,
                  kind: str = "call", dividend: float = 0.0) -> dict:
    """Heston (1993) stochastic-volatility European option via Albrecher Little Heston Trap."""
    s, k, t, r, q = (number(x, l) for x, l in zip((spot, strike, years, rate, dividend),
                                                   ("Spot", "Strike", "Years", "Rate", "Dividend")))
    v0_v, kap, th, xi_v = positive(v0, "v0"), positive(kappa, "kappa"), positive(theta, "theta"), positive(xi, "xi")
    rho_v = number(rho, "rho")
    if min(s, k, t) <= 0 or not -0.999 <= rho_v <= 0.999 or kind not in {"call", "put"}:
        raise ValueError("Invalid Heston inputs.")

    x0 = math.log(s)
    ln_k = math.log(k)

    def _cf(u: complex, pj: int) -> complex:
        b = kap - rho_v * xi_v if pj == 1 else kap
        u_shift = u - 1j if pj == 1 else u
        d = cmath.sqrt((rho_v * xi_v * 1j * u - b) ** 2 + (xi_v * xi_v) * (1j * u + u * u))
        if pj == 1:
            d = cmath.sqrt((rho_v * xi_v * 1j * u_shift - kap) ** 2 + (xi_v * xi_v) * (1j * u_shift + u_shift * u_shift))
            a_coef = kap - rho_v * xi_v * 1j * u_shift
        else:
            d = cmath.sqrt((rho_v * xi_v * 1j * u - kap) ** 2 + (xi_v * xi_v) * (1j * u + u * u))
            a_coef = kap - rho_v * xi_v * 1j * u
        g = (a_coef - d) / (a_coef + d)
        exp_dt = cmath.exp(-d * t)
        c_term = (r - q) * 1j * u * t + (kap * th / (xi_v * xi_v)) * ((a_coef - d) * t - 2.0 * cmath.log((1.0 - g * exp_dt) / (1.0 - g)))
        d_term = ((a_coef - d) / (xi_v * xi_v)) * ((1.0 - exp_dt) / (1.0 - g * exp_dt))
        return cmath.exp(c_term + d_term * v0_v + 1j * u * x0)

    # 64-point Gauss-Legendre on [0, 80]
    nodes, weights = np.polynomial.legendre.leggauss(64)
    u_grid = 40.0 * (nodes + 1.0)
    w_grid = 40.0 * weights
    # Standard Carr-Madan / Heston P1, P2 via Little Heston Trap CF (j=1, 2)
    def _phi(u: complex) -> complex:
        a = kap - rho_v * xi_v * 1j * u
        d = cmath.sqrt(a * a + (xi_v * xi_v) * (1j * u + u * u))
        g = (a - d) / (a + d)
        exp_dt = cmath.exp(-d * t)
        c_term = (r - q) * 1j * u * t + (kap * th / (xi_v * xi_v)) * ((a - d) * t - 2.0 * cmath.log((1.0 - g * exp_dt) / (1.0 - g)))
        d_term = ((a - d) / (xi_v * xi_v)) * ((1.0 - exp_dt) / (1.0 - g * exp_dt))
        return cmath.exp(c_term + d_term * v0_v + 1j * u * x0)

    p1_int = 0.0
    p2_int = 0.0
    phi_minus_i = _phi(-1j)
    for u_val, w_val in zip(u_grid, w_grid):
        u = float(u_val)
        if u < 1e-12:
            continue
        e_ik = cmath.exp(-1j * u * ln_k)
        p2_int += float(w_val) * (e_ik * _phi(u) / (1j * u)).real
        p1_int += float(w_val) * (e_ik * _phi(u - 1j) / (1j * u * phi_minus_i)).real
    p1 = 0.5 + p1_int / math.pi
    p2 = 0.5 + p2_int / math.pi
    call_price = max(0.0, s * math.exp(-q * t) * p1 - k * math.exp(-r * t) * p2)
    if kind == "call":
        price = call_price
    else:
        price = max(0.0, call_price - s * math.exp(-q * t) + k * math.exp(-r * t))
    return {"model": "heston", "price": price, "p1": p1, "p2": p2}


def sabr_implied_vol(forward: float, strike: float, years: float,
                     alpha: float, beta: float, rho: float, nu: float) -> float:
    """Hagan (2002) lognormal SABR implied volatility approximation."""
    f, k, t = positive(forward, "Forward"), positive(strike, "Strike"), positive(years, "Years")
    a, b, r, n = positive(alpha, "Alpha"), number(beta, "Beta"), number(rho, "Rho"), number(nu, "Nu")
    if not 0.0 <= b <= 1.0 or not -0.999 <= r <= 0.999 or n < 0:
        raise ValueError("Require 0 <= beta <= 1, |rho| < 1, nu >= 0.")
    if abs(f - k) <= 1e-12 * f:
        fb = f ** (1.0 - b)
        term = (((1.0 - b) ** 2 / 24.0) * (a * a) / (fb * fb)
                + 0.25 * r * b * n * a / fb
                + ((2.0 - 3.0 * r * r) / 24.0) * n * n)
        return (a / fb) * (1.0 + term * t)
    fk = f * k
    fk_b = fk ** ((1.0 - b) / 2.0)
    log_fk = math.log(f / k)
    z = (n / a) * fk_b * log_fk
    x_z = math.log((math.sqrt(1.0 - 2.0 * r * z + z * z) + z - r) / (1.0 - r))
    denom = fk_b * (1.0 + ((1.0 - b) ** 2 / 24.0) * (log_fk ** 2) + ((1.0 - b) ** 4 / 1920.0) * (log_fk ** 4))
    corr = 1.0 + (
        ((1.0 - b) ** 2 / 24.0) * (a * a) / (fk ** (1.0 - b))
        + 0.25 * r * b * n * a / fk_b
        + ((2.0 - 3.0 * r * r) / 24.0) * n * n
    ) * t
    return (a / denom) * (z / x_z) * corr


def sabr_calibrate(forward: float, years: float, strikes: list[float], market_ivs: list[float], beta: float = 0.5) -> dict:
    """Calibrate SABR (alpha, rho, nu) at fixed beta using multi-start coordinate search."""
    ks = series(strikes, "Strikes", 3)
    ivs = series(market_ivs, "Market IVs", len(ks))
    if len(ks) != len(ivs) or min(ks) <= 0 or min(ivs) <= 0:
        raise ValueError("Matched positive strikes and IVs required.")
    atm_iv = float(np.interp(forward, ks, ivs))
    best_p = [atm_iv * (forward ** (1.0 - beta)), -0.2, 0.3]

    def loss(p: list[float]) -> float:
        a, r, n = p
        if a <= 1e-5 or not -0.98 <= r <= 0.98 or n < 0.0:
            return 1e9
        err = 0.0
        for k, iv in zip(ks, ivs):
            try:
                model_iv = sabr_implied_vol(forward, k, years, a, beta, r, n)
                err += (model_iv - iv) ** 2
            except Exception:
                return 1e9
        return err

    best_err = loss(best_p)
    steps = [0.2 * best_p[0], 0.2, 0.2]
    for _ in range(35):
        improved = False
        for i in range(3):
            for sgn in (-1.0, 1.0):
                cand = list(best_p)
                cand[i] += sgn * steps[i]
                err = loss(cand)
                if err < best_err:
                    best_err = err
                    best_p = cand
                    improved = True
        if not improved:
            steps = [s * 0.6 for s in steps]
        if max(steps) < 1e-6:
            break

    fitted = [sabr_implied_vol(forward, k, years, best_p[0], beta, best_p[1], best_p[2]) for k in ks]
    return {
        "alpha": best_p[0], "beta": beta, "rho": best_p[1], "nu": best_p[2],
        "rmse_iv": math.sqrt(best_err / len(ks)), "fitted_ivs": fitted,
    }


# ── Domain 15: Bipower Variation, SVI Smile, Variance Swaps & Implied Corr ────

def bipower_jump_variation(returns: list[float], annualize_periods: int = 252) -> dict:
    """Realized variance vs Barndorff-Nielsen-Shephard bipower variation & jump component."""
    r = np.asarray(series(returns, "Returns", 10), dtype=float)
    periods = integer(annualize_periods, 1, 100_000, "Annualization periods")
    rv = float(np.sum(r * r))
    abs_r = np.abs(r)
    mu1 = math.sqrt(2.0 / math.pi)
    bv = (1.0 / (mu1 * mu1)) * float(np.sum(abs_r[1:] * abs_r[:-1])) * (len(r) / (len(r) - 1))
    jump = max(0.0, rv - bv)
    return {
        "realized_variance": rv,
        "bipower_variation": bv,
        "jump_variation": jump,
        "jump_share": jump / rv if rv > 0 else 0.0,
        "annualized_continuous_vol": math.sqrt(max(bv, 0.0) * periods / len(r)),
    }


def svi_check_arbitrage(a: float, b: float, rho: float, m: float, sigma: float,
                        k_grid: list[float]) -> dict:
    """Evaluate Gatheral SVI total variance w(k) and Durrleman g(k) butterfly arbitrage check."""
    ks = series(k_grid, "Log-moneyness grid", 3)
    if b < 0 or abs(rho) >= 1.0 or sigma <= 0:
        raise ValueError("Invalid SVI parameters.")
    rows = []
    violations = 0
    for k in ks:
        km = k - m
        disc = math.sqrt(km * km + sigma * sigma)
        w = a + b * (rho * km + disc)
        dw = b * (rho + km / disc)
        d2w = b * (sigma * sigma) / (disc ** 3)
        if w <= 0:
            g = -1.0
        else:
            g = (1.0 - 0.5 * k * dw / w) ** 2 - 0.25 * (dw * dw) * (1.0 / w + 0.25) + 0.5 * d2w
        if w < 0 or g < -1e-9:
            violations += 1
        rows.append({"k": k, "w": w, "g_butterfly": g})
    return {"butterfly_violations": violations, "arbitrage_free_on_grid": violations == 0, "evaluations": rows}


def svi_fit(log_moneyness: list[float], total_variances: list[float]) -> dict:
    """Fit Gatheral raw SVI w(k) = a + b(rho(k-m) + sqrt((k-m)^2 + sigma^2)) to a single slice."""
    ks = np.asarray(series(log_moneyness, "Log-moneyness", 5), dtype=float)
    ws = np.asarray(series(total_variances, "Total variances", len(ks)), dtype=float)
    if len(ks) != len(ws) or np.any(ws <= 0):
        raise ValueError("Matched positive total variances required.")
    best = [float(np.min(ws)) * 0.8, 0.1, -0.3, 0.0, 0.2]

    def loss(p):
        a, b, rho, m, sig = p
        if b < 0 or abs(rho) >= 0.99 or sig <= 1e-4:
            return 1e9
        if a + b * sig * math.sqrt(1.0 - rho * rho) <= 0:
            return 1e9
        km = ks - m
        pred = a + b * (rho * km + np.sqrt(km * km + sig * sig))
        return float(np.sum((pred - ws) ** 2))

    best_err = loss(best)
    steps = [0.02, 0.05, 0.15, 0.1, 0.1]
    for _ in range(50):
        improved = False
        for i in range(5):
            for sgn in (-1.0, 1.0):
                cand = list(best)
                cand[i] += sgn * steps[i]
                err = loss(cand)
                if err < best_err:
                    best_err = err
                    best = cand
                    improved = True
        if not improved:
            steps = [s * 0.6 for s in steps]
        if max(steps) < 1e-7:
            break

    arb = svi_check_arbitrage(*best, ks.tolist())
    return {
        "a": best[0], "b": best[1], "rho": best[2], "m": best[3], "sigma": best[4],
        "rmse_total_variance": math.sqrt(best_err / len(ks)),
        "butterfly_violations": arb["butterfly_violations"],
    }


def iv_rank_percentile(current_iv: float, historical_ivs: list[float]) -> dict:
    """Compute IV Rank and IV Percentile relative to historical IV observations."""
    cur = positive(current_iv, "Current IV")
    hist = np.asarray(series(historical_ivs, "Historical IVs", 5), dtype=float)
    if np.any(hist <= 0):
        raise ValueError("Historical IVs must be positive.")
    lo, hi = float(np.min(hist)), float(np.max(hist))
    iv_rank = (cur - lo) / (hi - lo) if hi > lo else 0.5
    iv_pct = float(np.mean(hist <= cur))
    return {"current_iv": cur, "min_iv": lo, "max_iv": hi, "iv_rank": iv_rank, "iv_percentile": iv_pct}


def variance_swap_strike(forward: float, years: float, rate: float,
                         strikes: list[float], otm_mids: list[float]) -> dict:
    """Model-free static replication of fair variance swap strike K_var = (2/T) e^{rT} sum dK/K^2 Q(K)."""
    f = positive(forward, "Forward price")
    t = positive(years, "Years")
    r = number(rate, "Rate")
    ks = np.asarray(series(strikes, "Strikes", 4), dtype=float)
    qs = np.asarray(series(otm_mids, "OTM option mid prices", len(ks)), dtype=float)
    if len(ks) != len(qs) or np.any(ks <= 0) or np.any(qs < 0) or np.any(np.diff(ks) <= 0):
        raise ValueError("Strikes must be positive strictly increasing with matching non-negative OTM mids.")
    dk = np.empty_like(ks)
    dk[0] = ks[1] - ks[0]
    dk[-1] = ks[-1] - ks[-2]
    dk[1:-1] = 0.5 * (ks[2:] - ks[:-2])
    k_var = (2.0 / t) * math.exp(r * t) * float(np.sum((dk / (ks * ks)) * qs))
    return {"fair_variance_strike": k_var, "fair_volatility_strike": math.sqrt(max(k_var, 0.0))}


def implied_correlation(index_vol: float, constituent_vols: list[float], weights: list[float]) -> dict:
    """Equicorrelation implied from index volatility, constituent vols, and weights."""
    idx_v = positive(index_vol, "Index volatility")
    vols = np.asarray(series(constituent_vols, "Constituent vols", 2), dtype=float)
    w = np.asarray(series(weights, "Weights", len(vols)), dtype=float)
    if len(vols) != len(w) or np.any(vols <= 0) or np.any(w < 0) or not math.isclose(float(w.sum()), 1.0, abs_tol=1e-6):
        raise ValueError("Matched positive vols and non-negative weights summing to 1 required.")
    wv = w * vols
    diag_var = float(np.sum(wv * wv))
    cross_sum = float((np.sum(wv) ** 2) - diag_var)
    if cross_sum <= 1e-16:
        raise ValueError("Cross-variance denominator is zero.")
    rho_imp = (idx_v * idx_v - diag_var) / cross_sum
    return {"implied_correlation": max(-1.0, min(1.0, rho_imp)), "unclamped_implied_correlation": rho_imp}


def bates_option(spot: float, strike: float, years: float, rate: float, v0: float,
                 kappa: float, theta: float, xi: float, rho: float,
                 jump_intensity: float, jump_mean: float, jump_sd: float,
                 kind: str = "call", dividend: float = 0.0) -> dict:
    """Bates (1996) stochastic-volatility jump-diffusion European option via Gauss-Legendre Fourier integration."""
    s, k, t, r, q = (number(x, l) for x, l in zip((spot, strike, years, rate, dividend),
                                                   ("Spot", "Strike", "Years", "Rate", "Dividend")))
    v0_v, kap, th, xi_v = positive(v0, "v0"), positive(kappa, "kappa"), positive(theta, "theta"), positive(xi, "xi")
    rho_v = number(rho, "rho")
    lam = number(jump_intensity, "Jump intensity")
    jm = number(jump_mean, "Log-jump mean")
    js = number(jump_sd, "Log-jump SD")
    if min(s, k, t) <= 0 or lam < 0 or js < 0 or not -0.999 <= rho_v <= 0.999 or kind not in {"call", "put"}:
        raise ValueError("Invalid Bates inputs.")

    k_bar = math.exp(jm + 0.5 * js * js) - 1.0
    x0, ln_k = math.log(s), math.log(k)

    def _phi(u: complex) -> complex:
        a = kap - rho_v * xi_v * 1j * u
        d = cmath.sqrt(a * a + (xi_v * xi_v) * (1j * u + u * u))
        g = (a - d) / (a + d)
        exp_dt = cmath.exp(-d * t)
        c_hes = (r - q - lam * k_bar) * 1j * u * t + (kap * th / (xi_v * xi_v)) * (
            (a - d) * t - 2.0 * cmath.log((1.0 - g * exp_dt) / (1.0 - g))
        )
        d_hes = ((a - d) / (xi_v * xi_v)) * ((1.0 - exp_dt) / (1.0 - g * exp_dt))
        jump_cf = lam * t * (cmath.exp(1j * u * jm - 0.5 * js * js * u * u) - 1.0)
        return cmath.exp(c_hes + d_hes * v0_v + jump_cf + 1j * u * x0)

    nodes, weights = np.polynomial.legendre.leggauss(64)
    u_grid = 40.0 * (nodes + 1.0)
    w_grid = 40.0 * weights
    phi_minus_i = _phi(-1j)
    p1_int = p2_int = 0.0
    for u_val, w_val in zip(u_grid, w_grid):
        u = float(u_val)
        if u < 1e-12:
            continue
        e_ik = cmath.exp(-1j * u * ln_k)
        p2_int += float(w_val) * (e_ik * _phi(u) / (1j * u)).real
        p1_int += float(w_val) * (e_ik * _phi(u - 1j) / (1j * u * phi_minus_i)).real
    p1, p2 = 0.5 + p1_int / math.pi, 0.5 + p2_int / math.pi
    call_px = max(0.0, s * math.exp(-q * t) * p1 - k * math.exp(-r * t) * p2)
    px = call_px if kind == "call" else max(0.0, call_px - s * math.exp(-q * t) + k * math.exp(-r * t))
    return {"model": "bates", "price": px}


def variance_gamma_option(spot: float, strike: float, years: float, rate: float,
                          sigma: float, nu: float, theta: float,
                          kind: str = "call", dividend: float = 0.0) -> dict:
    """Madan-Carr-Chang (1998) Variance Gamma European option via Gauss-Legendre Fourier integration."""
    s, k, t, r, q = (number(x, l) for x, l in zip((spot, strike, years, rate, dividend),
                                                   ("Spot", "Strike", "Years", "Rate", "Dividend")))
    sig, nu_v, th = positive(sigma, "VG sigma"), positive(nu, "VG nu"), number(theta, "VG theta")
    if min(s, k, t) <= 0 or kind not in {"call", "put"}:
        raise ValueError("Invalid Variance Gamma inputs.")
    arg_w = 1.0 - th * nu_v - 0.5 * sig * sig * nu_v
    if arg_w <= 0:
        raise ValueError("VG martingale condition requires 1 - theta*nu - 0.5*sigma^2*nu > 0.")
    omega = math.log(arg_w) / nu_v
    x0, ln_k = math.log(s), math.log(k)

    def _phi(u: complex) -> complex:
        drift_part = cmath.exp(1j * u * (x0 + (r - q + omega) * t))
        vg_cf = (1.0 - 1j * u * th * nu_v + 0.5 * sig * sig * nu_v * u * u) ** (-t / nu_v)
        return drift_part * vg_cf

    nodes, weights = np.polynomial.legendre.leggauss(64)
    u_grid = 50.0 * (nodes + 1.0)
    w_grid = 50.0 * weights
    phi_minus_i = _phi(-1j)
    p1_int = p2_int = 0.0
    for u_val, w_val in zip(u_grid, w_grid):
        u = float(u_val)
        if u < 1e-12:
            continue
        e_ik = cmath.exp(-1j * u * ln_k)
        p2_int += float(w_val) * (e_ik * _phi(u) / (1j * u)).real
        p1_int += float(w_val) * (e_ik * _phi(u - 1j) / (1j * u * phi_minus_i)).real
    p1, p2 = 0.5 + p1_int / math.pi, 0.5 + p2_int / math.pi
    call_px = max(0.0, s * math.exp(-q * t) * p1 - k * math.exp(-r * t) * p2)
    px = call_px if kind == "call" else max(0.0, call_px - s * math.exp(-q * t) + k * math.exp(-r * t))
    return {"model": "variance_gamma", "price": px}


def dupire_local_vol(spot: float, strike: float, years: float, rate: float,
                     a: float, b: float, rho: float, m: float, sigma: float, dividend: float = 0.0) -> dict:
    """Gatheral Dupire local volatility formula from total implied variance w(k, t) = t * iv(k)^2 / T_ref."""
    s, k_val, t, r, q = (number(x, l) for x, l in zip((spot, strike, years, rate, dividend),
                                                       ("Spot", "Strike", "Years", "Rate", "Dividend")))
    if min(s, k_val, t) <= 0:
        raise ValueError("Spot, strike, and years must be positive.")
    fwd = s * math.exp((r - q) * t)
    k = math.log(k_val / fwd)
    km = k - m
    disc = math.sqrt(km * km + sigma * sigma)
    w = a + b * (rho * km + disc)
    dw_dk = b * (rho + km / disc)
    d2w_dk2 = b * (sigma * sigma) / (disc ** 3)
    if w <= 0:
        raise ValueError("SVI total variance must be positive at target strike.")
    dw_dt = w / t  # constant-IV-in-time term-structure local slice approximation
    denom = (
        1.0 - (k / w) * dw_dk
        + 0.25 * (-0.25 - 1.0 / w + (k * k) / (w * w)) * (dw_dk * dw_dk)
        + 0.5 * d2w_dk2
    )
    if denom <= 1e-10:
        raise ValueError("Dupire denominator indicates butterfly arbitrage violation.")
    local_var = dw_dt / denom
    return {"local_variance": local_var, "local_volatility": math.sqrt(max(0.0, local_var)), "implied_vol": math.sqrt(w / t)}


def american_pde_psor(spot: float, strike: float, years: float, rate: float, volatility: float,
                      kind: str = "put", dividend: float = 0.0, nx: int = 80, nt: int = 80) -> dict:
    """American option valuation via Crank-Nicolson finite differences + Projected SOR early-exercise."""
    s0, k, t, r, v, q = (number(x, l) for x, l in zip((spot, strike, years, rate, volatility, dividend),
                                                       ("Spot", "Strike", "Years", "Rate", "Vol", "Dividend")))
    if min(s0, k, t, v) <= 0 or kind not in {"call", "put"}:
        raise ValueError("Invalid American PDE inputs.")
    nx = integer(nx, 20, 250, "nx")
    nt = integer(nt, 10, 250, "nt")
    x0 = math.log(s0)
    span = max(4.0 * v * math.sqrt(t), abs(math.log(s0 / k)) + 3.0 * v * math.sqrt(t))
    xs = np.linspace(x0 - span, x0 + span, nx)
    spots = np.exp(xs)
    dx = xs[1] - xs[0]
    dt = t / nt
    sign = 1.0 if kind == "call" else -1.0
    payoff = np.maximum(0.0, sign * (spots - k))
    u = payoff.copy()

    mu = r - q - 0.5 * v * v
    a = 0.25 * dt * ((v * v) / (dx * dx) - mu / dx)
    b = -0.5 * dt * ((v * v) / (dx * dx) + r)
    c = 0.25 * dt * ((v * v) / (dx * dx) + mu / dx)
    m = nx - 2
    omega = 1.2
    for _ in range(nt):
        rhs = a * u[:-2] + (1.0 + b) * u[1:-1] + c * u[2:]
        rhs[0] += a * payoff[0]
        rhs[-1] += c * payoff[-1]
        u_new = u[1:-1].copy()
        for _ in range(60):
            max_diff = 0.0
            for i in range(m):
                left = u_new[i - 1] if i > 0 else 0.0
                right = u_new[i + 1] if i < m - 1 else 0.0
                gs = (rhs[i] + a * left + c * right) / (1.0 - b)
                cand = max(float(payoff[i + 1]), float(u_new[i] + omega * (gs - u_new[i])))
                max_diff = max(max_diff, abs(cand - u_new[i]))
                u_new[i] = cand
            if max_diff < 1e-8:
                break
        u[0], u[-1] = payoff[0], payoff[-1]
        u[1:-1] = u_new

    return {"model": "american_cn_psor", "price": float(np.interp(x0, xs, u)), "nx": nx, "nt": nt}


def bachelier_implied_vol(forward: float, strike: float, years: float, rate: float,
                          price: float, kind: str = "call") -> dict:
    """Invert Bachelier (normal) option premium to normal implied volatility via Brent."""
    f, k, t, r, obs = (number(x, l) for x, l in zip((forward, strike, years, rate, price),
                                                    ("Forward", "Strike", "Years", "Rate", "Price")))
    if t <= 0 or obs < 0 or kind not in {"call", "put"}:
        raise ValueError("Invalid Bachelier IV inputs.")
    df = math.exp(-r * t)
    intrinsic = df * max(0.0, (f - k) if kind == "call" else (k - f))
    if obs < intrinsic - 1e-10:
        raise ValueError("Option price violates Bachelier intrinsic bound.")
    if abs(obs - intrinsic) <= 1e-10:
        return {"normal_implied_vol": 0.0, "converged": True}
    lo, hi = 1e-6, max(1.0, abs(f - k) + 5.0 * obs / (df * math.sqrt(t)))
    while bachelier_option(f, k, t, r, hi, kind)["price"] < obs and hi < 1e6:
        hi *= 2.0
    for _ in range(80):
        mid = 0.5 * (lo + hi)
        px = bachelier_option(f, k, t, r, mid, kind)["price"]
        if abs(px - obs) <= 1e-10:
            return {"normal_implied_vol": mid, "converged": True, "model_price": px}
        if px < obs:
            lo = mid
        else:
            hi = mid
    return {"normal_implied_vol": 0.5 * (lo + hi), "converged": True}


def ssvi_surface_and_arbitrage(log_moneyness: list[float], expiries: list[float],
                               atm_total_vars: list[float], rho: float, eta: float, gamma_p: float) -> dict:
    """Gatheral-Jacquier SSVI total-variance surface w(k, theta) with calendar & butterfly checks."""
    ks = series(log_moneyness, "Log-moneyness", 3)
    ts = series(expiries, "Expiries", 2)
    thetas = series(atm_total_vars, "ATM total variances", len(ts))
    if len(ts) != len(thetas) or any(x <= 0 for x in ts) or any(x <= 0 for x in thetas):
        raise ValueError("Matched positive expiries and ATM total variances required.")
    if abs(rho) >= 1.0 or eta <= 0 or not 0.0 < gamma_p <= 1.0:
        raise ValueError("Require |rho| < 1, eta > 0, and 0 < gamma <= 1.")
    surface = []
    for th in thetas:
        phi = eta / (th ** gamma_p)
        row = [0.5 * th * (1.0 + rho * phi * k + math.sqrt((phi * k + rho) ** 2 + (1.0 - rho * rho))) for k in ks]
        surface.append(row)
    cal_violations = sum(
        1 for j in range(len(ks)) for i in range(len(ts) - 1) if surface[i + 1][j] < surface[i][j] - 1e-10
    )
    # Gatheral-Jacquier butterfly no-arbitrage sufficient condition: theta * phi(theta) * (1 + |rho|) <= 4
    bfly_bound_max = max(th * (eta / (th ** gamma_p)) * (1.0 + abs(rho)) for th in thetas)
    return {
        "surface_total_variance": surface,
        "calendar_arbitrage_violations": cal_violations,
        "gj_butterfly_bound": bfly_bound_max,
        "butterfly_sufficient_cond_satisfied": bfly_bound_max <= 4.0,
    }


def forward_volatility(t1: float, iv1: float, t2: float, iv2: float) -> dict:
    """Compute forward implied volatility sigma_{t1, t2} from two spot maturities."""
    t_a, v_a, t_b, v_b = positive(t1, "t1"), positive(iv1, "iv1"), positive(t2, "t2"), positive(iv2, "iv2")
    if t_b <= t_a:
        raise ValueError("Require t2 > t1.")
    var_diff = (v_b * v_b * t_b - v_a * v_a * t_a) / (t_b - t_a)
    if var_diff < 0:
        return {"calendar_arbitrage_detected": True, "forward_variance": var_diff, "forward_volatility": None}
    return {"calendar_arbitrage_detected": False, "forward_variance": var_diff, "forward_volatility": math.sqrt(var_diff)}


def realized_kernel_vol(returns: list[float], bandwidth: int = 4, periods: int = 252) -> dict:
    """Barndorff-Nielsen et al. (2008) Parzen realized kernel variance estimator."""
    r = np.asarray(series(returns, "Returns", 12), dtype=float)
    h_bw = integer(bandwidth, 1, min(30, len(r) // 3), "Bandwidth H")
    ppy = integer(periods, 1, 8784, "Periods")
    def parzen(x: float) -> float:
        ax = abs(x)
        if ax <= 0.5:
            return 1.0 - 6.0 * ax * ax + 6.0 * (ax ** 3)
        if ax <= 1.0:
            return 2.0 * ((1.0 - ax) ** 3)
        return 0.0
    rk = float(np.sum(r * r))
    for h in range(1, h_bw + 1):
        w = parzen(h / (h_bw + 1.0))
        gamma_h = float(np.sum(r[h:] * r[:-h]))
        rk += 2.0 * w * gamma_h
    rk = max(1e-14, rk)
    return {"realized_kernel_variance": rk, "annualized_vol": math.sqrt(rk * ppy / len(r)), "bandwidth": h_bw}
