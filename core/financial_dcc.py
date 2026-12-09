"""Two-stage DCC(1,1) correlation research on supplied standardized residuals."""

import math

import numpy as np

from core.financial_analysis import number, series
from core.financial_volatility import _minimize

_MAX_ASSETS = 8
_MAX_OBSERVATIONS = 2_000
_MIN_TRAINING = 40


def _panel(standardized_residuals, minimum, recent):
    if type(recent) is not int or not 0 <= recent <= 100:
        raise ValueError("recent must be an integer from 0 to 100.")
    if (not isinstance(standardized_residuals, list)
            or not minimum <= len(standardized_residuals) <= _MAX_OBSERVATIONS):
        raise ValueError(f"Supply {minimum}–{_MAX_OBSERVATIONS} aligned standardized residual rows.")
    first = standardized_residuals[0]
    if not isinstance(first, list) or not 2 <= len(first) <= _MAX_ASSETS:
        raise ValueError(f"Supply 2–{_MAX_ASSETS} asset columns.")
    columns = len(first)
    if any(not isinstance(row, list) or len(row) != columns for row in standardized_residuals):
        raise ValueError("Every standardized residual row must contain the same asset columns.")
    panel = np.array([series(row, "Standardized residuals", minimum=columns)
                      for row in standardized_residuals])
    if np.max(np.abs(panel)) > 1_000:
        raise ValueError("Absolute standardized residuals must be at most 1,000.")
    return panel


def _checked_target(target):
    if np.max(np.abs(target)) > 1e6:
        raise ValueError("Absolute DCC target entries must be at most 1e6.")
    if not np.allclose(target, target.T, rtol=1e-10, atol=1e-12):
        raise ValueError("The DCC target must be symmetric.")
    target = (target + target.T) / 2
    if np.min(np.diag(target)) < 1e-12 or np.max(np.diag(target)) > 1e6:
        raise ValueError("DCC target diagonal entries must be in [1e-12, 1e6].")
    eigenvalues = np.linalg.eigvalsh(target)
    if eigenvalues[0] <= 1e-10 * eigenvalues[-1]:
        raise ValueError("The DCC target must be positive definite and numerically well conditioned.")
    return target


def _correlations(states):
    scales = np.sqrt(np.diagonal(states, axis1=-2, axis2=-1))
    return states / (scales[..., :, None] * scales[..., None, :])


def _losses(correlations, panel):
    factors = np.linalg.cholesky(correlations)
    normalized = np.linalg.solve(factors, panel[..., None])[..., 0]
    log_determinants = 2 * np.log(np.diagonal(factors, axis1=-2, axis2=-1)).sum(axis=-1)
    return log_determinants + np.sum(normalized ** 2, axis=-1)


def _scan(panel, outer, target, alpha, beta):
    states = np.empty_like(outer)
    state = target
    intercept = (1 - alpha - beta) * target
    for index, shock in enumerate(outer):
        states[index] = state
        state = intercept + alpha * shock + beta * state
    correlations = _correlations(states)
    forecast = _correlations(state)
    losses = _losses(correlations, panel)
    np.linalg.cholesky(forecast)
    return correlations, forecast, losses


def _run(panel, outer, target, alpha, beta, recent):
    try:
        correlations, forecast, losses = _scan(panel, outer, target, alpha, beta)
    except np.linalg.LinAlgError as exc:
        raise ValueError("DCC filtering produced a numerically non-positive-definite correlation.") from exc
    start = max(len(panel) - recent, 0)
    return {
        "model": "dcc_garch_1_1",
        "alpha": alpha, "beta": beta, "persistence": alpha + beta,
        "observations": len(panel), "assets": panel.shape[1],
        "target": target.tolist(), "target_correlation": _correlations(target).tolist(),
        "correlation_forecast": forecast.tolist(),
        "correlation_path": correlations[start:].tolist(), "path_start_index": start,
        "gaussian_correlation_loss": float(losses.mean()),
        "assumption": (
            "Supplied aligned equal-interval residuals must already be standardized by "
            "causal univariate volatility forecasts. Matrices use the supplied column order. "
            "Each update uses past residuals. The forecast is one observation ahead."
        ),
    }, losses


def filter_dcc(standardized_residuals, target, alpha, beta, recent=20):
    """Filter pre-observation DCC correlations using fixed user-provided inputs."""
    panel = _panel(standardized_residuals, minimum=1, recent=recent)
    columns = panel.shape[1]
    if (not isinstance(target, list) or len(target) != columns
            or any(not isinstance(row, list) or len(row) != columns for row in target)):
        raise ValueError("Supply one square DCC target matrix matching the asset columns.")
    target = _checked_target(np.array([series(row, "Target matrix", minimum=columns) for row in target]))
    alpha, beta = number(alpha, "Alpha"), number(beta, "Beta")
    if not (min(alpha, beta) >= 0 and alpha + beta < 1):
        raise ValueError("DCC requires nonnegative alpha and beta with a sum below one.")
    outer = panel[:, :, None] * panel[:, None, :]
    result, _ = _run(panel, outer, target, alpha, beta, recent)
    return result


def fit_dcc(standardized_residuals, holdout=0, recent=20, max_iterations=100):
    """Fit the second-stage DCC correlation model using training observations only."""
    panel = _panel(standardized_residuals, minimum=_MIN_TRAINING, recent=recent)
    if type(holdout) is not int or not 0 <= holdout <= len(panel) - _MIN_TRAINING:
        raise ValueError(f"Holdout must leave at least {_MIN_TRAINING} training observations.")
    if type(max_iterations) is not int or not 1 <= max_iterations <= 160:
        raise ValueError("max_iterations must be an integer from 1 to 160 per start.")
    split = len(panel) - holdout
    training = panel[:split]
    target = _checked_target(training.T @ training / split)
    outer = panel[:, :, None] * panel[:, None, :]

    def coefficients(coordinates):
        persistence = 0.999 / (1 + math.exp(-coordinates[0]))
        alpha = persistence / (1 + math.exp(-coordinates[1]))
        return alpha, persistence - alpha

    def objective(coordinates):
        alpha, beta = coefficients(coordinates)
        try:
            _, _, losses = _scan(training, outer[:split], target, alpha, beta)
        except np.linalg.LinAlgError:
            return math.inf
        return float(losses.mean())

    starts = ((2.2, -2.2), (0.8, -0.5))
    fits = [_minimize(objective, np.array(start), max_iterations) for start in starts]
    coordinates, dynamic_loss, converged, iterations, _ = min(
        fits, key=lambda fit: (fit[1], not fit[2])
    )
    baseline = _losses(_correlations(target), panel)
    use_constant = float(baseline[:split].mean()) <= dynamic_loss + 1e-10
    alpha, beta = (0.0, 0.0) if use_constant else coefficients(coordinates)
    result, losses = _run(panel, outer, target, alpha, beta, recent)
    result["fit"] = {
        "dynamic_optimizer_converged": converged, "selected_start_iterations": iterations,
        "objective_evaluations": sum(fit[4] for fit in fits), "training_observations": split,
        "training_gaussian_correlation_loss": float(losses[:split].mean()),
        "constant_correlation_training_loss": float(baseline[:split].mean()),
        "selected_candidate": "constant_correlation" if use_constant else "dynamic_correlation",
        "target_method": "Uncentered training residual second moment.",
        "path_method": "Training matrices are in-sample fits. Holdout matrices are pre-observation forecasts.",
    }
    result["holdout"] = None
    if holdout:
        result["holdout"] = {
            "observations": holdout, "gaussian_correlation_loss": float(losses[split:].mean()),
            "constant_correlation_baseline_loss": float(baseline[split:].mean()),
            "method": (
                "One-step sequential correlation forecasts with the training target and "
                "coefficients fixed. Lower Gaussian correlation loss is better."
            ),
        }
    return result
