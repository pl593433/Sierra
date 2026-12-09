"""Deterministic calculations for Sierra's read-only financial research tool."""
import math
from statistics import fmean, stdev, NormalDist


def number(value, label):
    if type(value) not in (int, float):
        raise ValueError(f"{label} must be numeric.")
    try:
        finite = math.isfinite(value)
    except OverflowError:
        finite = False
    if not finite:
        raise ValueError(f"{label} must be finite.")
    return float(value)


def series(values, label, minimum=1):
    if not isinstance(values, list) or not minimum <= len(values) <= 5000:
        raise ValueError(f"{label} requires {minimum}–5,000 observations.")
    return [number(value, label) for value in values]


def present_value(cash_flows, rate):
    """NPV including the time-zero cash flow. Rate is per cash-flow interval."""
    cash_flows = series(cash_flows, "Cash flows")
    rate = number(rate, "Discount rate")
    if rate <= -1:
        raise ValueError("Discount rate must exceed -100%.")
    return math.fsum(value * math.exp(-i * math.log1p(rate))
                     for i, value in enumerate(cash_flows))


def beta_update(successes, failures, alpha=1, beta=1):
    """Conjugate Bernoulli update using explicitly supplied event counts."""
    if any(type(n) is not int or not 0 <= n <= 1_000_000 for n in (successes, failures)):
        raise ValueError("Counts must be integers between 0 and 1,000,000.")
    alpha, beta = number(alpha, "Alpha"), number(beta, "Beta")
    if not (0 < alpha <= 1e6 and 0 < beta <= 1e6):
        raise ValueError("Prior shapes must be positive and at most 1,000,000.")
    a, b = alpha + successes, beta + failures
    return {"posterior_alpha": a, "posterior_beta": b, "posterior_mean": a / (a + b),
            "assumption": "Exchangeable Bernoulli observations; posterior mean is conditional on the supplied model and prior."}


def european_option(spot, strike, years, rate, volatility, kind="call", dividend=0):
    """Black–Scholes–Merton European price and analytical Greeks."""
    s, k, t, r, v, q = (number(value, label) for value, label in zip(
        (spot, strike, years, rate, volatility, dividend),
        ("Spot", "Strike", "Years", "Rate", "Volatility", "Dividend yield")))
    if min(s, k, t, v) <= 0 or kind not in ("call", "put"):
        raise ValueError("Spot, strike, years and volatility must be positive; choose call or put.")
    distribution = NormalDist()
    root = math.sqrt(t)
    d1 = (math.log(s) - math.log(k) + (r - q + v * v / 2) * t) / (v * root)
    d2 = d1 - v * root
    ds, dk = math.exp(-q * t), math.exp(-r * t)
    sign = 1 if kind == "call" else -1
    prob1, prob2 = distribution.cdf(sign * d1), distribution.cdf(sign * d2)
    density = distribution.pdf(d1)
    return {
        "price": max(0.0, sign * (s * ds * prob1 - k * dk * prob2)),
        "delta": sign * ds * prob1,
        "gamma": ds * density / (s * v * root),
        "vega_per_unit_volatility": s * ds * density * root,
        "theta_per_year": -s * ds * density * v / (2 * root) - sign * r * k * dk * prob2 + sign * q * s * ds * prob1,
        "rho_per_unit_rate": sign * k * t * dk * prob2,
        "assumption": "European exercise, constant volatility, rate and continuous dividend yield. Model price, not a market quote.",
    }


def risk_summary(returns, periods=252, confidence=0.95):
    values = series(returns, "Returns", minimum=2)
    if any(value <= -1 for value in values):
        raise ValueError("Simple returns must exceed -100%.")
    if type(periods) is not int or not 1 <= periods <= 366 * 24:
        raise ValueError("Supply a positive number of observations per year.")
    confidence = number(confidence, "Confidence")
    if not 0.5 < confidence < 1:
        raise ValueError("Confidence must be between 0.5 and 1.")
    losses = sorted((-r for r in values), reverse=True)
    mass = (1 - confidence) * len(values)
    if math.isclose(mass, round(mass), abs_tol=1e-12, rel_tol=0):
        mass = float(round(mass))
    if mass < 1:
        raise ValueError("Too few observations at that confidence for historical tail estimates.")
    count = math.floor(mass)
    tail = math.fsum(losses[:count])
    if count < len(losses):
        tail += (mass - count) * losses[count]
    equity_log = peak = max_drawdown = 0.0
    for value in values:
        equity_log += math.log1p(value)
        peak = max(peak, equity_log)
        max_drawdown = max(max_drawdown, -math.expm1(equity_log - peak))
    return {
        "observations": len(values), "confidence": confidence,
        "annualized_volatility": stdev(values) * math.sqrt(periods),
        "historical_var_loss": losses[math.ceil(mass) - 1],
        "historical_expected_shortfall_loss": tail / mass,
        "positive_max_drawdown": max_drawdown,
        "assumption": "Ordered equal-interval simple returns. Historical tail losses can be negative when all observations are gains.",
    }


def moving_average_backtest(prices, fast, slow, cost_bps=0):
    """Long/cash close-to-close simulation with one bar of execution lag."""
    prices = series(prices, "Ordered closing prices", minimum=4)
    if min(prices) <= 0:
        raise ValueError("Closing prices must be positive.")
    if type(fast) is not int or type(slow) is not int or not 1 <= fast < slow <= len(prices) - 2:
        raise ValueError("Require 1 ≤ fast < slow and at least two subsequent bars.")
    cost = number(cost_bps, "Cost in basis points") / 10_000
    if not 0 <= cost < 1:
        raise ValueError("Cost must be between 0 and 10,000 basis points, excluding the upper bound.")
    position = fills = 0
    equity = peak = 1.0
    drawdown = 0.0
    for execution in range(slow, len(prices) - 1):
        # Data through the previous close only. Fill at the execution
        # close and start earning returns on the subsequent interval.
        fast_total = math.fsum(prices[execution-fast:execution])
        slow_total = math.fsum(prices[execution-slow:execution])
        signal = int(fast_total / fast > slow_total / slow)
        change = abs(signal - position)
        fills += change
        equity *= (1 - change * cost) * (prices[execution+1] / prices[execution] if signal else 1)
        peak = max(peak, equity)
        drawdown = max(drawdown, 1 - equity / peak)
        position = signal
    return {
        "status": "simulation", "observations": len(prices), "position_changes": fills,
        "strategy_return": equity - 1, "benchmark_return_before_costs": prices[-1] / prices[slow] - 1,
        "positive_max_drawdown": drawdown, "final_position": position,
        "assumption": "Single long/cash series; next-close fills, supplied one-way costs, marked to final close. No order book, liquidity, partial fills or forced final liquidation.",
    }


def conditional_probability(joint_count, condition_count):
    """Empirical P(A|B) from counts of A∩B and B, with a Wilson interval."""
    if (type(joint_count) is not int or type(condition_count) is not int
            or not 0 <= joint_count <= condition_count <= 1_000_000):
        raise ValueError("Supply integer joint and conditioning counts with 0 ≤ joint ≤ condition.")
    if not condition_count:
        return {"status": "PROBABILITY_UNAVAILABLE", "reason": "No observations of the conditioning event."}
    n = condition_count
    p = joint_count / n
    z = NormalDist().inv_cdf(.975)
    z2 = z * z
    denominator = 1 + z2 / n
    center = (p + z2 / (2 * n)) / denominator
    margin = z * math.sqrt((p * (1 - p) + z2 / (4 * n)) / n) / denominator
    return {"probability": p, "conditioning_count": n,
            "wilson_95_interval": [max(0, center - margin), min(1, center + margin)],
            "assumption": "Empirical conditional rate; interval assumes independent Bernoulli observations."}


def brier_score(probabilities, outcomes):
    predictions = series(probabilities, "Probabilities")
    actual = series(outcomes, "Outcomes")
    if len(predictions) != len(actual) or any(p < 0 or p > 1 for p in predictions) or any(y not in (0, 1) for y in actual):
        raise ValueError("Use matched probabilities in [0, 1] and binary outcomes.")
    base_rate = fmean(actual)
    score = fmean((p-y)**2 for p, y in zip(predictions, actual))
    return {"brier_score": score, "observations": len(actual), "observed_base_rate": base_rate,
            "assumption": "Evaluate matched forecasts issued before their outcomes. A Brier score alone is not calibration validation."}
