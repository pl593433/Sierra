"""Extended financial mathematics: Kelly sizing, utility/certainty equivalent, and leverage drag."""

from __future__ import annotations

import math

import numpy as np

from core.financial_analysis import number, series
from core.financial_distributions import positive
from core.quant_core_math import _rect_matrix


def kelly_criterion(
    mode: str = "continuous",
    expected_return: float | None = None,
    volatility: float | None = None,
    risk_free_rate: float = 0.0,
    win_prob: float | None = None,
    win_return: float | None = None,
    loss_return: float = 1.0,
    expected_returns: list[float] | None = None,
    covariance: list[list[float]] | None = None,
    fraction: float = 1.0,
    max_leverage: float | None = None,
) -> dict:
    """Kelly and fractional Kelly research position sizing (single or multi-asset)."""
    frac = number(fraction, "Kelly fraction")
    if not 0.0 < frac <= 1.0:
        raise ValueError("Kelly fraction must lie in (0, 1].")
    rf = number(risk_free_rate, "Risk-free rate")

    if mode == "continuous":
        mu = number(expected_return, "Expected return")
        sd = positive(volatility, "Volatility")
        full = (mu - rf) / (sd * sd)
        used = frac * full
        if max_leverage is not None:
            cap = positive(max_leverage, "Max leverage")
            used = max(-cap, min(cap, used))
        growth = rf + used * (mu - rf) - 0.5 * (used * sd) ** 2
        return {
            "mode": mode,
            "full_kelly": full,
            "fractional_kelly": used,
            "fraction": frac,
            "expected_log_growth": growth,
            "status": "research_only",
        }

    if mode == "binary":
        p = number(win_prob, "Win probability")
        if not 0.0 < p < 1.0:
            raise ValueError("Win probability must lie in (0, 1).")
        b = positive(win_return, "Win payoff ratio b")
        a = positive(loss_return, "Loss fraction a")
        full = p / a - (1.0 - p) / b
        used = max(0.0, frac * full)
        if max_leverage is not None:
            used = min(positive(max_leverage, "Max leverage"), used)
        growth = p * math.log1p(used * b) + (1.0 - p) * math.log1p(-used * a) if used * a < 1.0 else -math.inf
        return {
            "mode": mode,
            "full_kelly": full,
            "fractional_kelly": used,
            "fraction": frac,
            "expected_log_growth": growth,
            "status": "research_only",
        }

    if mode == "multi_asset":
        mu_vec = np.asarray(series(expected_returns, "Expected returns", 2), dtype=float)
        cov = _rect_matrix(covariance, "Covariance", max_rows=len(mu_vec), max_cols=len(mu_vec))
        if cov.shape != (len(mu_vec), len(mu_vec)):
            raise ValueError("Covariance shape must match expected_returns.")
        cov = 0.5 * (cov + cov.T)
        if np.min(np.linalg.eigvalsh(cov)) <= 0:
            raise ValueError("Covariance matrix must be positive definite.")
        excess = mu_vec - rf
        full = np.linalg.solve(cov, excess)
        used = frac * full
        gross = float(np.sum(np.abs(used)))
        if max_leverage is not None:
            cap = positive(max_leverage, "Max leverage")
            if gross > cap and gross > 0:
                used = used * (cap / gross)
        growth = rf + float(used @ excess) - 0.5 * float(used @ cov @ used)
        return {
            "mode": mode,
            "full_kelly_weights": full.tolist(),
            "fractional_kelly_weights": used.tolist(),
            "gross_leverage": float(np.sum(np.abs(used))),
            "expected_log_growth": growth,
            "status": "research_only",
        }

    raise ValueError("Kelly mode must be continuous, binary, or multi_asset.")


def utility_certainty_equivalent(
    wealth_outcomes: list[float],
    probabilities: list[float] | None = None,
    utility: str = "crra",
    risk_aversion: float = 2.0,
) -> dict:
    """Expected utility, certainty equivalent, and risk premium under CRRA/CARA/log."""
    w = np.asarray(series(wealth_outcomes, "Wealth outcomes", 2), dtype=float)
    if probabilities is None:
        p = np.full(len(w), 1.0 / len(w))
    else:
        p = np.asarray(series(probabilities, "Probabilities", len(w)), dtype=float)
        if len(p) != len(w) or np.any(p < 0) or not math.isclose(float(p.sum()), 1.0, abs_tol=1e-8):
            raise ValueError("Probabilities must match wealth outcomes and sum to 1.")
    gamma = positive(risk_aversion, "Risk aversion")
    ew = float(p @ w)

    if utility == "log":
        if np.any(w <= 0):
            raise ValueError("Log utility requires strictly positive wealth.")
        eu = float(p @ np.log(w))
        ce = math.exp(eu)
    elif utility == "crra":
        if np.any(w <= 0):
            raise ValueError("CRRA utility requires strictly positive wealth.")
        if abs(gamma - 1.0) < 1e-10:
            eu = float(p @ np.log(w))
            ce = math.exp(eu)
        else:
            u_vals = (w ** (1.0 - gamma)) / (1.0 - gamma)
            eu = float(p @ u_vals)
            ce = ((1.0 - gamma) * eu) ** (1.0 / (1.0 - gamma))
    elif utility == "cara":
        arg = -gamma * w
        shift = float(np.max(arg))
        eu = -math.exp(shift) * float(p @ np.exp(arg - shift))
        ce = -(shift + math.log(float(p @ np.exp(arg - shift)))) / gamma
    else:
        raise ValueError("Utility must be crra, log, or cara.")

    return {
        "utility": utility,
        "expected_wealth": ew,
        "expected_utility": eu,
        "certainty_equivalent": ce,
        "risk_premium": ew - ce,
    }


def drawdown_leverage_analysis(
    expected_return: float,
    volatility: float,
    leverage_factors: list[float],
    drawdown_pct: float | None = None,
) -> dict:
    """Volatility drag, leveraged geometric compound growth, and drawdown recovery math."""
    mu = number(expected_return, "Expected return")
    sd = positive(volatility, "Volatility")
    levs = series(leverage_factors, "Leverage factors", 1)
    rows = []
    for l in levs:
        geom = l * mu - 0.5 * (l * sd) ** 2
        rows.append({
            "leverage": l,
            "arithmetic_mean": l * mu,
            "volatility": abs(l) * sd,
            "volatility_drag": 0.5 * (l * sd) ** 2,
            "geometric_growth_approx": geom,
        })
    out: dict = {
        "optimal_continuous_leverage": mu / (sd * sd),
        "leverage_profiles": rows,
    }
    if drawdown_pct is not None:
        dd = number(drawdown_pct, "Drawdown fraction")
        if not 0.0 <= dd < 1.0:
            raise ValueError("Drawdown fraction must lie in [0, 1).")
        out["drawdown_fraction"] = dd
        out["required_recovery_gain"] = dd / (1.0 - dd)
    return out
