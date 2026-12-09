"""Long-only covariance research with explicit risk attribution."""

import math

import numpy as np

from core.financial_analysis import number, series


def _covariance(values, shrinkage):
    """Validate in correlation units, then apply explicit diagonal shrinkage."""
    if not isinstance(values, list) or not 1 <= len(values) <= 64:
        raise ValueError("Supply a square covariance matrix for 1–64 assets.")
    n = len(values)
    if any(not isinstance(row, list) or len(row) != n for row in values):
        raise ValueError("The covariance matrix must be square.")
    matrix = np.array([[number(x, "Covariance") for x in row] for row in values])
    variances = np.diag(matrix)
    if np.any(variances < 1e-24) or np.any(variances > 1e12):
        raise ValueError("Covariance diagonals must be in [1e-24, 1e12]. Exclude constant assets.")
    scale = np.sqrt(variances)
    if np.any(np.abs(matrix) > 1e12):
        raise ValueError("Covariance values must be bounded by 1e12 in absolute value.")
    corr = matrix / np.outer(scale, scale)
    if not np.allclose(corr, corr.T, rtol=0, atol=1e-10):
        raise ValueError("The covariance matrix must be symmetric.")
    corr = (corr + corr.T) * .5
    if np.any(np.abs(corr) > 1 + 1e-10) or np.linalg.eigvalsh(corr)[0] < -1e-10:
        raise ValueError("The supplied covariance is not positive semidefinite.")
    shrinkage = number(shrinkage, "Diagonal shrinkage")
    if not 0 <= shrinkage <= 1:
        raise ValueError("Diagonal shrinkage must be between zero and one.")
    corr = (1 - shrinkage) * corr + shrinkage * np.eye(n)
    if np.linalg.eigvalsh(corr)[0] <= 1e-10:
        raise ValueError("The covariance is singular or ill-conditioned. Supply explicit positive diagonal shrinkage.")
    return corr, scale, shrinkage


def _budgets(budgets, count):
    if budgets is None:
        return np.full(count, 1 / count)
    values = series(budgets, "Risk budgets", count)
    if len(values) != count or min(values) < 0 or max(values) > 1:
        raise ValueError("Supply a nonnegative decimal risk budget per asset, summing to one.")
    total = math.fsum(values)
    if not math.isclose(total, 1.0, rel_tol=0, abs_tol=1e-9):
        raise ValueError("Risk budgets must sum to one.")
    return np.array(values) / total


def _risk_scaled_weights(correlation, budget):
    """Solve the positive convex risk-budgeting objective with damped Newton."""
    active = np.flatnonzero(budget)
    corr = correlation[np.ix_(active, active)]
    fractions = budget[active]

    def objective(scaled):
        return float(.5 * scaled @ corr @ scaled - fractions @ np.log(scaled))

    scaled = np.sqrt(fractions)
    scaled /= math.sqrt(float(scaled @ corr @ scaled))
    tolerance = 5e-9
    for iteration in range(101):
        marginal = corr @ scaled
        error = float(np.max(np.abs(scaled * marginal - fractions)))
        if error <= tolerance:
            all_assets = np.zeros(len(budget))
            all_assets[active] = scaled
            return all_assets, iteration
        gradient = marginal - fractions / scaled
        hessian = corr + np.diag((fractions / scaled) / scaled)
        try:
            step = np.linalg.solve(hessian, -gradient)
        except np.linalg.LinAlgError as exc:
            raise ValueError("Risk-budget solver could not resolve this covariance.") from exc
        negative = step < 0
        length = min(1.0, float(np.min(-.99 * scaled[negative] / step[negative]))) if negative.any() else 1.0
        initial = objective(scaled)
        directional = float(gradient @ step)
        for _ in range(40):
            candidate = scaled + length * step
            if np.all(candidate > 0) and objective(candidate) <= initial + .0001 * length * directional:
                scaled = candidate
                break
            length *= .5
        else:
            raise ValueError("Risk-budget solver did not find a stable descending step.")
    raise ValueError("Risk-budget solver did not converge within its iteration limit.")


def _attribution(weights, correlation, scale):
    weighted_scale = weights * scale
    marginal_in_correlation_units = correlation @ weighted_scale
    contributions = weighted_scale * marginal_in_correlation_units
    variance = float(contributions.sum())
    if not variance > 0:
        raise ValueError("The specified portfolio has no numerically positive variance.")
    volatility = math.sqrt(variance)
    return {
        "weights": weights.tolist(),
        "portfolio_variance": variance,
        "portfolio_volatility": volatility,
        "variance_contributions": contributions.tolist(),
        "volatility_contributions": (contributions / volatility).tolist(),
        "risk_shares": (contributions / variance).tolist(),
    }


def risk_budgeting(covariance, budgets=None, shrinkage=0):
    """Compute long-only equal or user-budgeted covariance risk shares."""
    correlation, scale, shrinkage = _covariance(covariance, shrinkage)
    target = _budgets(budgets, len(scale))
    scaled, iterations = _risk_scaled_weights(correlation, target)
    weights = scaled / scale
    weights /= weights.sum()
    result = _attribution(weights, correlation, scale)
    error = float(np.max(np.abs(np.array(result["risk_shares"]) - target)))
    if error > 1e-8:
        raise ValueError("The computed portfolio did not meet the risk-share tolerance.")
    return {
        **result, "method": "long_only_risk_budgeting", "target_risk_shares": target.tolist(),
        "max_risk_share_error": error, "iterations": iterations, "diagonal_shrinkage": shrinkage,
        "assumption": (
            "Covariance risk shares use supplied aligned-return covariance and its original time units. "
            "Zero budgets exclude the corresponding assets. No costs, turnover, or weight limits beyond long-only "
            "and full investment. Covariance risk has no implied return forecast."
        ),
    }


def _single_linkage(correlation):
    """Return a stable leaf order using single linkage on correlation distance."""
    count = len(correlation)
    active = {i: (i,) for i in range(count)}
    distances = {
        (i, j): math.sqrt(max(0.0, (1 - float(correlation[i, j])) / 2))
        for i in range(count) for j in range(i + 1, count)
    }
    merges = []
    for next_id in range(count, 2 * count - 1):
        left, right = min(distances, key=lambda pair: (distances[pair], *pair))
        merged = active.pop(left) + active.pop(right)
        merges.append({"left": left, "right": right, "distance": distances.pop((left, right)),
                       "size": len(merged)})
        for node in active:
            left_distance = distances.pop(tuple(sorted((left, node))))
            right_distance = distances.pop(tuple(sorted((right, node))))
            distances[(node, next_id)] = min(left_distance, right_distance)
        active[next_id] = merged
    return list(next(iter(active.values()))), merges


def _cluster_variance(members, correlation, scale):
    subset_scale = scale[members]
    inverse_variance = 1 / np.square(subset_scale)
    cluster_weights = inverse_variance / inverse_variance.sum()
    weighted_scale = cluster_weights * subset_scale
    return float(weighted_scale @ correlation[np.ix_(members, members)] @ weighted_scale)


def hierarchical_risk_parity(covariance, shrinkage=0):
    """Single-linkage hierarchy followed by standard inverse-variance bisection."""
    correlation, scale, shrinkage = _covariance(covariance, shrinkage)
    leaves, merges = _single_linkage(correlation)
    weights = np.ones(len(scale))
    clusters = [leaves]
    while clusters:
        cluster = clusters.pop()
        if len(cluster) < 2:
            continue
        midpoint = len(cluster) // 2
        left, right = cluster[:midpoint], cluster[midpoint:]
        left_variance = _cluster_variance(left, correlation, scale)
        right_variance = _cluster_variance(right, correlation, scale)
        left_weight = right_variance / (left_variance + right_variance)
        weights[left] *= left_weight
        weights[right] *= 1 - left_weight
        clusters.extend((left, right))
    weights /= weights.sum()
    return {
        **_attribution(weights, correlation, scale),
        "method": "hierarchical_risk_parity", "leaf_order": leaves, "merges": merges,
        "diagonal_shrinkage": shrinkage,
        "assumption": (
            "Single linkage uses sqrt((1 - correlation)/2) with deterministic asset-index tie breaks. "
            "Recursive bisection of the ordered leaves uses inverse-variance cluster subportfolios. "
            "Covariance and volatility retain the input time units. Hierarchical weights need not have "
            "equal asset risk contributions. No expected returns, market data validation, or costs."
        ),
    }
