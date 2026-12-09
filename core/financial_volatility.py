"""Bounded univariate volatility research with caller-supplied observations."""

import math

import numpy as np

from core.financial_analysis import number, series

_MODELS = ("garch", "egarch", "gjr_garch")
_MAX_HORIZON = 60
_MIN_VARIANCE = 1e-24
_MAX_VARIANCE = 1e12
_LOG_MIN_VARIANCE = math.log(_MIN_VARIANCE)
_LOG_MAX_VARIANCE = math.log(_MAX_VARIANCE)
_NORMAL_ABS_MEAN = math.sqrt(2 / math.pi)
_LOG_TWO_PI = math.log(2 * math.pi)


def _inputs(returns, model, horizon, minimum):
    if model not in _MODELS:
        raise ValueError("Choose garch, egarch, or gjr_garch.")
    if type(horizon) is not int or not 1 <= horizon <= _MAX_HORIZON:
        raise ValueError(f"Horizon must be an integer from 1 to {_MAX_HORIZON}.")
    values = series(returns, "Ordered returns", minimum=minimum)
    if any(not -1 < value <= 100 for value in values):
        raise ValueError("Decimal simple returns must exceed -100% and be at most 10,000%.")
    return values


def _parameters(model, parameters):
    keys = ("omega", "alpha", "beta") if model == "garch" else ("omega", "alpha", "beta", "gamma")
    if not isinstance(parameters, dict) or parameters.keys() != set(keys):
        raise ValueError(f"{model} requires exactly these parameters: {', '.join(keys)}.")
    parsed = {key: number(parameters[key], key) for key in keys}
    omega, alpha, beta = (parsed[key] for key in keys[:3])
    gamma = parsed.get("gamma", 0.0)
    if model == "egarch":
        if not (abs(beta) < 1 and abs(omega) <= 100 and max(abs(alpha), abs(gamma)) <= 5):
            raise ValueError("EGARCH requires |beta| < 1, |omega| ≤ 100, and |alpha| and |gamma| ≤ 5.")
    elif not (omega > 0 and min(alpha, alpha + gamma, beta) >= 0
              and alpha + gamma / 2 + beta < 1):
        raise ValueError("GARCH requires positive omega, nonnegative shock and lag coefficients, "
                         "and persistence below one.")
    return parsed


def _scan(residuals, model, parameters, initial_variance, collect=False):
    """Score each observation with the variance available before that observation."""
    omega, alpha, beta = (parameters[key] for key in ("omega", "alpha", "beta"))
    gamma = parameters.get("gamma", 0.0)
    variances = [] if collect else None
    likelihood_loss = 0.0
    exponential = model == "egarch"
    state = math.log(initial_variance) if exponential else initial_variance
    for shock in residuals:
        if exponential:
            if not _LOG_MIN_VARIANCE <= state <= _LOG_MAX_VARIANCE:
                return None
            variance = math.exp(state)
            standard_shock = shock / math.sqrt(variance)
            likelihood_loss += state + standard_shock * standard_shock
            state = omega + alpha * (abs(standard_shock) - _NORMAL_ABS_MEAN) + gamma * standard_shock + beta * state
        else:
            if not _MIN_VARIANCE <= state <= _MAX_VARIANCE:
                return None
            variance = state
            squared_shock = shock * shock
            likelihood_loss += math.log(variance) + squared_shock / variance
            shock_coefficient = alpha + gamma if shock < 0 else alpha
            state = omega + shock_coefficient * squared_shock + beta * state
        if collect:
            variances.append(variance)
    if exponential:
        if not _LOG_MIN_VARIANCE <= state <= _LOG_MAX_VARIANCE:
            return None
        state = math.exp(state)
    if not _MIN_VARIANCE <= state <= _MAX_VARIANCE:
        return None
    return likelihood_loss / len(residuals), state, variances


def _egarch_log_mgf(scale, alpha, gamma):
    """Log moment of exp(scale times the centered EGARCH innovation)."""
    positive = scale * (alpha + gamma)
    negative = scale * (alpha - gamma)

    def half_normal_moment(value):
        return math.exp(value * value / 2) * math.erfc(-value / math.sqrt(2)) / 2

    return (math.log(half_normal_moment(positive) + half_normal_moment(negative))
            - scale * alpha * _NORMAL_ABS_MEAN)


def _forecasts(model, parameters, next_variance, horizon):
    omega, alpha, beta = (parameters[key] for key in ("omega", "alpha", "beta"))
    gamma = parameters.get("gamma", 0.0)
    values = []
    if model == "egarch":
        log_state = math.log(next_variance)
        log_mgf_total = 0.0
        innovation_scale = 1.0
        for step in range(1, horizon + 1):
            log_expected_variance = log_state + log_mgf_total
            if not _LOG_MIN_VARIANCE <= log_expected_variance <= _LOG_MAX_VARIANCE:
                raise ValueError("The forecast variance left the supported numerical range.")
            expected_variance = next_variance if step == 1 else math.exp(log_expected_variance)
            values.append({
                "horizon": step, "expected_variance": expected_variance,
                "expected_log_variance": log_state,
            })
            log_state = omega + beta * log_state
            # Future innovations enter log variance independently at powers of beta.
            log_mgf_total += _egarch_log_mgf(innovation_scale, alpha, gamma)
            innovation_scale *= beta
        persistence = beta
    else:
        persistence = alpha + gamma / 2 + beta
        variance = next_variance
        for step in range(1, horizon + 1):
            if not _MIN_VARIANCE <= variance <= _MAX_VARIANCE:
                raise ValueError("The forecast variance left the supported numerical range.")
            values.append({"horizon": step, "expected_variance": variance})
            variance = omega + persistence * variance
    return persistence, values


def _diagnostics(residuals, variances):
    standardized = np.asarray(residuals) / np.sqrt(variances)
    squared = standardized ** 2
    centered = squared - squared.mean()
    denominator = float(centered @ centered)
    return {
        "standardized_residual_mean": float(standardized.mean()),
        "standardized_residual_second_moment": float(squared.mean()),
        "squared_standardized_residual_acf_lag1": (
            float(centered[1:] @ centered[:-1] / denominator)
            if len(standardized) > 1 and denominator else None
        ),
    }


def _result(model, parameters, mean, initial_variance, residuals, scan, horizon):
    qlike, next_variance, variances = scan
    persistence, forecasts = _forecasts(model, parameters, next_variance, horizon)
    return {
        "model": model, "parameters": parameters, "mean": mean,
        "initial_variance": initial_variance, "observations": len(residuals),
        "persistence": persistence, "conditional_variances": variances,
        "forecast": forecasts, "gaussian_qlike": qlike,
        "diagnostics": _diagnostics(residuals, variances),
        "assumption": (
            "Ordered equal-interval decimal simple returns. Forecasts assume independent "
            "standard Gaussian innovations and fixed fitted inputs. Variance is per observation."
        ),
    }


def filter_volatility(returns, model, parameters, initial_variance, mean=0.0, horizon=5):
    """Filter and forecast supplied observations with fixed model inputs."""
    values = _inputs(returns, model, horizon, minimum=1)
    parameters = _parameters(model, parameters)
    mean = number(mean, "Mean")
    initial_variance = number(initial_variance, "Initial variance")
    if not (-1 < mean <= 100 and _MIN_VARIANCE <= initial_variance <= _MAX_VARIANCE):
        raise ValueError("Mean must be in (-1, 100] and initial variance in [1e-24, 1e12].")
    residuals = [value - mean for value in values]
    scan = _scan(residuals, model, parameters, initial_variance, collect=True)
    if scan is None:
        raise ValueError("The variance recursion left the supported numerical range.")
    return _result(model, parameters, mean, initial_variance, residuals, scan, horizon)


def _fit_parameters(model, coordinates):
    def sigmoid(value):
        return 1 / (1 + math.exp(-value))

    if model == "egarch":
        beta = 0.995 * math.tanh(coordinates[0])
        return {
            "omega": (1 - beta) * float(coordinates[1]),
            "alpha": 1.5 * math.tanh(coordinates[2]),
            "beta": beta,
            "gamma": 2 * math.tanh(coordinates[3]),
        }

    persistence = 0.999 * sigmoid(coordinates[0])
    shock_share = persistence * sigmoid(coordinates[2])
    parameters = {
        "omega": (1 - persistence) * math.exp(coordinates[1]),
        "alpha": shock_share,
        "beta": persistence - shock_share,
    }
    if model == "gjr_garch":
        positive_shock = 2 * shock_share * sigmoid(coordinates[3])
        negative_shock = 2 * shock_share - positive_shock
        parameters.update(alpha=positive_shock, gamma=negative_shock - positive_shock)
    return parameters


def _minimize(objective, start, max_iterations):
    """Deterministic bounded Nelder–Mead with an explicit convergence status."""
    dimension = len(start)
    simplex = [start + offset for offset in np.vstack((np.zeros(dimension), np.eye(dimension) * 0.4))]
    scores = [objective(point) for point in simplex]
    evaluations = len(simplex)
    iterations = 0
    converged = False

    def candidate(point):
        nonlocal evaluations
        point = np.clip(point, -12, 12)
        evaluations += 1
        return point, objective(point)

    for iterations in range(1, max_iterations + 1):
        order = sorted(range(len(scores)), key=scores.__getitem__)
        simplex = [simplex[index] for index in order]
        scores = [scores[index] for index in order]
        if (scores[-1] - scores[0] <= 1e-9
                and max(np.max(np.abs(point - simplex[0])) for point in simplex) <= 1e-3):
            converged = True
            break
        centroid = np.mean(simplex[:-1], axis=0)
        reflected, reflection_score = candidate(centroid + (centroid - simplex[-1]))
        if reflection_score < scores[0]:
            expanded, expansion_score = candidate(centroid + 2 * (reflected - centroid))
            if expansion_score < reflection_score:
                reflected, reflection_score = expanded, expansion_score
        elif reflection_score >= scores[-2]:
            outside = reflection_score < scores[-1]
            edge = reflected if outside else simplex[-1]
            contracted, contraction_score = candidate(centroid + 0.5 * (edge - centroid))
            if contraction_score <= min(reflection_score, scores[-1]):
                reflected, reflection_score = contracted, contraction_score
            else:
                for index in range(1, dimension + 1):
                    simplex[index], scores[index] = candidate((simplex[0] + simplex[index]) / 2)
                continue
        simplex[-1], scores[-1] = reflected, reflection_score

    best = min(range(len(scores)), key=scores.__getitem__)
    return simplex[best], scores[best], converged, iterations, evaluations


def fit_volatility(returns, model="garch", holdout=0, horizon=5, estimate_mean=False,
                   max_iterations=180):
    """Fit bounded (1,1) quasi-likelihood models and optionally score a final holdout."""
    values = np.asarray(_inputs(returns, model, horizon, minimum=40))
    if type(holdout) is not int or not 0 <= holdout <= len(values) - 40:
        raise ValueError("Holdout must be a nonnegative count that leaves at least 40 training observations.")
    if type(estimate_mean) is not bool:
        raise ValueError("estimate_mean must be true or false.")
    if type(max_iterations) is not int or not 1 <= max_iterations <= 250:
        raise ValueError("max_iterations must be an integer from 1 to 250 per start.")

    split = len(values) - holdout
    training = values[:split]
    mean = float(training.mean()) if estimate_mean else 0.0
    residuals = (values - mean).tolist()
    initial_variance = float(np.mean((training - mean) ** 2))
    if float(training.var()) < 1e-16:
        raise ValueError("Training returns require variance of at least 1e-16.")
    normalized = ((training - mean) / math.sqrt(initial_variance)).tolist()

    def objective(coordinates):
        scan = _scan(normalized, model, _fit_parameters(model, coordinates), 1.0)
        return scan[0] if scan else math.inf

    starts = {
        "garch": ((2.2, 0.0, -2.1), (0.2, 0.0, -0.6)),
        "gjr_garch": ((2.2, 0.0, -2.1, -0.5), (0.2, 0.0, -0.6, 0.0)),
        "egarch": ((1.3, 0.0, 0.12, -0.08), (0.3, 0.0, 0.04, 0.08)),
    }[model]
    fits = [_minimize(objective, np.array(start), max_iterations) for start in starts]
    coordinates, _, converged, iterations, _ = min(fits, key=lambda fit: (fit[1], not fit[2]))
    parameters = _fit_parameters(model, coordinates)
    if model == "egarch":
        parameters["omega"] += (1 - parameters["beta"]) * math.log(initial_variance)
    else:
        parameters["omega"] *= initial_variance

    scan = _scan(residuals, model, parameters, initial_variance, collect=True)
    if scan is None:
        raise ValueError("The fitted variance recursion left the supported numerical range.")
    result = _result(model, parameters, mean, initial_variance, residuals, scan, horizon)
    variances = np.asarray(scan[2])
    losses = np.log(variances) + np.asarray(residuals) ** 2 / variances
    training_qlike = float(losses[:split].mean())
    result["fit"] = {
        "converged": converged, "starts": len(starts), "selected_start_iterations": iterations,
        "objective_evaluations": sum(fit[4] for fit in fits), "training_observations": split,
        "training_gaussian_log_likelihood": -0.5 * split * (_LOG_TWO_PI + training_qlike),
        "training_gaussian_qlike": training_qlike,
        "mean_method": "training sample mean" if estimate_mean else "fixed zero",
        "initial_variance_method": "training mean squared residual",
        "optimizer": "bounded deterministic two-start Nelder–Mead",
    }
    result["holdout"] = None
    if holdout:
        baseline = math.log(initial_variance) + np.asarray(residuals[split:]) ** 2 / initial_variance
        result["holdout"] = {
            "observations": holdout, "gaussian_qlike": float(losses[split:].mean()),
            "constant_variance_baseline_qlike": float(baseline.mean()),
            "method": "One-step forecasts with fixed training parameters and sequential state updates.",
        }
    return result
