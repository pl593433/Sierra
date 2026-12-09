"""Read-only portfolio, fixed-income, performance, and forecast evaluation."""
from datetime import date
from itertools import groupby
import math
from statistics import fmean, stdev, NormalDist

import numpy as np

from core.financial_analysis import brier_score, number, present_value, risk_summary, series


def _integer(value, label, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{label} must be an integer between {low} and {high}.")
    return value


def _returns(values, label, minimum=2):
    values = series(values, label, minimum)
    if any(value <= -1 or value > 1e6 for value in values):
        raise ValueError(f"{label} must contain decimal simple returns in (-1, 1,000,000].")
    return values


def _periods(value):
    return _integer(value, "Periods per year", 1, 366 * 24)


def _weights(values, size):
    weights = series(values, "Weights", size)
    total = math.fsum(weights)
    if len(weights) != size or min(weights) < 0 or not math.isclose(total, 1, abs_tol=1e-9):
        raise ValueError("Supply one nonnegative weight per asset, summing to 1.")
    return np.asarray(weights) / total


def _ratio(numerator, denominator):
    return numerator / denominator if denominator else None


def _drawdowns(returns):
    cumulative = peak = max_drawdown = squared_drawdowns = 0.0
    duration = longest = 0
    for value in returns:
        cumulative += math.log1p(value)
        if cumulative >= peak:
            peak, duration = cumulative, 0
        else:
            duration += 1
            longest = max(longest, duration)
        drawdown = -math.expm1(cumulative - peak)
        max_drawdown = max(max_drawdown, drawdown)
        squared_drawdowns += drawdown * drawdown
    return cumulative, max_drawdown, longest, math.sqrt(squared_drawdowns / len(returns))


def performance(returns, periods=252, risk_free_rate=0, benchmark=None):
    """Summarize an equal-period decimal total-return series."""
    values = _returns(returns, "Returns")
    periods = _periods(periods)
    risk_free_rate = number(risk_free_rate, "Annual effective risk-free rate")
    if risk_free_rate <= -1:
        raise ValueError("Annual effective risk-free rate must exceed -100%.")
    baseline = math.expm1(math.log1p(risk_free_rate) / periods)
    excess = [value - baseline for value in values]
    annual_excess = fmean(excess) * periods
    scale = math.sqrt(periods)
    volatility = stdev(values) * scale
    annual_downside = math.sqrt(fmean(min(value, 0) ** 2 for value in excess)) * scale
    total_log, drawdown, duration, ulcer = _drawdowns(values)
    total_return = math.expm1(total_log)
    annual = math.expm1(total_log * periods / len(values))
    result = {
        "observations": len(values), "periods_per_year": periods,
        "total_return": total_return, "annualized_geometric_return": annual,
        "annualized_volatility": volatility, "annualized_downside_deviation": annual_downside,
        "sharpe": _ratio(annual_excess, volatility),
        "sortino": _ratio(annual_excess, annual_downside),
        "calmar": _ratio(annual, drawdown),
        "omega": _ratio(math.fsum(max(value, 0) for value in excess),
                        -math.fsum(min(value, 0) for value in excess)),
        "max_drawdown_loss": drawdown, "longest_drawdown_periods": duration,
        "recovery_factor_on_returns": _ratio(total_return, drawdown), "ulcer_index": ulcer,
        "assumption": "Equal intervals, decimal total returns, constant effective annual risk-free rate. Ratios with undefined denominators are null. Drawdown duration includes any outstanding drawdown at the end.",
    }
    if benchmark is not None:
        reference = _returns(benchmark, "Benchmark returns")
        if len(reference) != len(values):
            raise ValueError("Benchmark and portfolio returns must have the same aligned observations.")
        active = [value - ref for value, ref in zip(values, reference)]
        tracking = stdev(active) * scale
        mean, reference_mean = fmean(values), fmean(reference)
        reference_variance_sum = math.fsum((value - reference_mean) ** 2 for value in reference)
        beta = _ratio(math.fsum((value - mean) * (ref - reference_mean)
                                for value, ref in zip(values, reference)), reference_variance_sum)
        result["benchmark"] = {
            "total_return": math.expm1(math.fsum(math.log1p(ref) for ref in reference)),
            "annualized_arithmetic_active_return": fmean(active) * periods,
            "annualized_tracking_error": tracking,
            "information_ratio": _ratio(fmean(active) * periods, tracking),
            "beta": beta,
            "jensen_alpha_annual_arithmetic": (
                (mean - baseline - beta * (reference_mean - baseline)) * periods
                if beta is not None else None
            ),
            "treynor_annual_arithmetic": _ratio(annual_excess, beta),
        }
    return result


def trade_metrics(trade_pnl):
    """Evaluate P&L per completed trade in a consistent currency or risk unit."""
    values = series(trade_pnl, "Trade P&L")
    wins = [value for value in values if value > 0]
    losses = [-value for value in values if value < 0]
    mean_win = fmean(wins) if wins else None
    mean_loss = fmean(losses) if losses else None
    return {
        "trades": len(values), "wins": len(wins), "losses": len(losses),
        "flat": len(values) - len(wins) - len(losses),
        "win_rate": len(wins) / len(values), "average_win": mean_win,
        "average_loss_magnitude": mean_loss,
        "profit_factor": _ratio(math.fsum(wins), math.fsum(losses)),
        "expectancy_per_trade": fmean(values),
        "payoff_ratio": _ratio(mean_win or 0, mean_loss) if mean_win is not None else None,
        "assumption": "Closed-trade P&L supplied by caller in consistent units, net of costs only if caller deducted them. Flat trades count in the win-rate denominator.",
    }


def _project_simplex(values):
    """Euclidean projection onto nonnegative weights summing to one."""
    ordered = np.sort(values)[::-1]
    n = np.arange(1, values.size + 1)
    thresholds = (np.cumsum(ordered) - 1) / n
    last = np.flatnonzero(ordered > thresholds)[-1]
    return np.maximum(values - thresholds[last], 0)


def _minimum_variance(covariance):
    size = covariance.shape[0]
    weights = np.full(size, 1 / size)
    lipschitz = float(np.linalg.eigvalsh(covariance)[-1])
    if lipschitz == 0:
        return weights, 0, 0.0
    for count in range(1, 3001):
        updated = _project_simplex(weights - covariance @ weights / lipschitz)
        delta = float(np.linalg.norm(updated - weights, np.inf))
        if delta <= 1e-9:
            return updated, count, delta
        weights = updated
    return weights, count, delta


def portfolio(asset_returns, weights, periods=252, shrinkage=0, confidence=None):
    """Analyze aligned, equal-period returns for a constant-weight portfolio."""
    if not isinstance(asset_returns, list) or not 2 <= len(asset_returns) <= 32:
        raise ValueError("Provide 2–32 asset series as one row per asset.")
    rows = [_returns(row, "Asset returns") for row in asset_returns]
    if len({len(row) for row in rows}) != 1:
        raise ValueError("Asset return series must have the same aligned observations.")
    weights = _weights(weights, len(rows))
    periods = _periods(periods)
    shrinkage = number(shrinkage, "Diagonal shrinkage weight")
    if not 0 <= shrinkage <= 1:
        raise ValueError("Shrinkage must be between 0 and 1.")
    samples = np.asarray(rows)
    sample_cov = np.cov(samples, ddof=1)
    cov = (1 - shrinkage) * sample_cov + shrinkage * np.diag(np.diag(sample_cov))
    variance = max(0.0, float(weights @ cov @ weights))
    component_var = weights * (cov @ weights)
    corr = np.zeros_like(sample_cov)
    std = np.sqrt(np.diag(sample_cov))
    std_outer = np.outer(std, std)
    np.divide(sample_cov, std_outer, out=corr, where=std_outer > 0)
    np.clip(corr, -1, 1, out=corr)
    correlations = [[float(corr[i, j]) if std_outer[i, j] > 0 else None
                     for j in range(len(rows))] for i in range(len(rows))]
    optimized, iterations, step_norm = _minimum_variance(cov)
    index_return = weights @ samples
    result = {
        "observations": len(index_return), "assets": len(rows),
        "weights": weights.tolist(), "weight_concentration_hhi": float(weights @ weights),
        "effective_asset_count": 1 / float(weights @ weights),
        "annual_covariance": (cov * periods).tolist(), "sample_correlations": correlations,
        "covariance_diagonal_shrinkage": shrinkage,
        "annualized_arithmetic_mean_return": fmean(index_return) * periods,
        "annualized_portfolio_volatility": math.sqrt(variance * periods),
        "variance_contributions": (component_var * periods).tolist(),
        "variance_contribution_fractions": (component_var / variance).tolist() if variance else None,
        "minimum_variance_research": {
            "weights": optimized.tolist(),
            "annualized_volatility": math.sqrt(max(0.0, float(optimized @ cov @ optimized)) * periods),
            "iterations": iterations, "converged": step_norm <= 1e-9,
            "simplex_projected_step_norm": step_norm,
        },
        "assumption": "Caller aligns dates and currency. Constant-weight rebalancing before each observed return, before costs. Covariance is sample covariance shrunk toward its diagonal by the supplied fraction. Minimum-variance weights use the same sample and are in-sample research, before turnover and other implementation constraints.",
    }
    if confidence is not None:
        result["empirical_portfolio_tail"] = risk_summary(index_return.tolist(), periods, confidence)
    return result


def portfolio_stress(weights, scenario_shocks):
    """Apply supplied simultaneous shocks to fixed initial portfolio weights."""
    if not isinstance(scenario_shocks, list) or not 1 <= len(scenario_shocks) <= 128:
        raise ValueError("Supply 1–128 scenarios as rows of simultaneous asset shocks.")
    if not isinstance(weights, list) or not 1 <= len(weights) <= 32:
        raise ValueError("Supply 1–32 portfolio weights.")
    exposure = _weights(weights, len(weights))
    scenarios = [series(row, "Scenario shocks", len(weights)) for row in scenario_shocks]
    if any(len(row) != len(weights) or min(row) < -1 or max(row) > 1e6 for row in scenarios):
        raise ValueError("Each scenario must contain one decimal shock per asset in [-1, 1,000,000].")
    contributions = np.asarray(scenarios) * exposure
    returns = contributions.sum(axis=1).tolist()
    return {
        "scenario_returns": returns, "asset_contributions_by_scenario": contributions.tolist(),
        "worst_scenario_index_zero_based": int(np.argmin(returns)),
        "worst_scenario_return": min(returns),
        "assumption": "Static linear asset exposures under caller-supplied scenarios. No event probabilities, option repricing, liquidity or second-order effects.",
    }



def portfolio_tail(returns, method, confidence=.95, horizon=1, simulations=10000, seed=0):
    """Estimate horizon loss under either a Gaussian or IID bootstrap model."""
    values = _returns(returns, "Returns")
    confidence = number(confidence, "Confidence")
    if not .5 < confidence < 1:
        raise ValueError("Confidence must be between 0.5 and 1.")
    horizon = _integer(horizon, "Horizon periods", 1, 252)
    if method == "gaussian":
        mu, sigma = fmean(values) * horizon, stdev(values) * math.sqrt(horizon)
        normal = NormalDist()
        z = normal.inv_cdf(confidence)
        return {"method": method, "confidence": confidence, "horizon_periods": horizon,
                "var_loss": -mu + sigma * z,
                "expected_shortfall_loss": -mu + sigma * normal.pdf(z) / (1 - confidence),
                "assumption": "Gaussian additive returns, independent periods, historical sample mean and variance. Additive approximation, no leverage, liquidity, or fat-tail model."}
    if method != "bootstrap":
        raise ValueError("Use gaussian or bootstrap.")
    simulations = _integer(simulations, "Simulations", 100, 50000)
    seed = _integer(seed, "Seed", 0, 2**32 - 1)
    if simulations * horizon > 2_000_000:
        raise ValueError("Use at most two million simulated periods.")
    mass = (1 - confidence) * simulations
    if math.isclose(mass, round(mass), rel_tol=0, abs_tol=1e-9):
        mass = float(round(mass))
    if mass < 5:
        raise ValueError("Use at least five simulated tail observations.")
    rng = np.random.default_rng(seed)
    per_period_log = np.log1p(values)
    losses = []
    for start in range(0, simulations, 2048):
        count = min(2048, simulations - start)
        rows = rng.choice(per_period_log, size=(count, horizon))
        with np.errstate(over="raise", invalid="raise"):
            losses.extend((-np.expm1(rows.sum(axis=1))).tolist())
    losses.sort(reverse=True)
    whole = math.floor(mass)
    truncated_tail = math.fsum(losses[:whole]) + (mass - whole) * losses[whole]
    return {"method": method, "confidence": confidence, "horizon_periods": horizon,
            "var_loss": losses[math.ceil(mass) - 1],
            "expected_shortfall_loss": truncated_tail / mass,
            "simulations": simulations, "seed": seed,
            "assumption": "Seeded IID resampling of caller observations with compounded growth. Conditional on supplied history. Does not preserve serial dependence or model new shocks."}


def compounding(principal, rate, years, frequency=1):
    principal = number(principal, "Principal")
    rate = number(rate, "Nominal annual rate")
    years = number(years, "Years")
    frequency = _integer(frequency, "Compounds per year", 1, 366)
    if not 0 <= years <= 1000 or principal < 0 or rate <= -frequency:
        raise ValueError("Provide a nonnegative principal, years in [0, 1000], and rate greater than minus frequency.")
    simple = 1 + rate * years
    periodic = math.exp(years * frequency * math.log1p(rate / frequency))
    continuous = math.exp(rate * years)
    if min(periodic, continuous) == 0:
        raise ValueError("Discount factors are outside the representable range.")
    return {
        "simple_future_value": principal * simple,
        "periodic_future_value": principal * periodic,
        "continuous_future_value": principal * continuous,
        "periodic_discount_factor": 1 / periodic,
        "continuous_discount_factor": 1 / continuous,
        "periodic_present_value_of_principal": principal / periodic,
        "continuous_present_value_of_principal": principal / continuous,
        "assumption": "Nominal annual rate, fixed through the horizon. Simple interest is linear and can yield negative terminal values under sufficiently negative rates.",
    }


def _solve_decreasing(function, low, high):
    if function(low) < 0 or function(high) > 0:
        raise ValueError("Root is outside the supported rate range.")
    for _ in range(100):
        mid = (low + high) / 2
        if function(mid) > 0:
            low = mid
        else:
            high = mid
    return (low + high) / 2


def _positive_cash_flow_pv(flows, offsets, log_rate):
    """Stable positive-flow calculation for use in monotone yield solves."""
    terms = [math.log(value) - log_rate * offset
             for value, offset in zip(flows, offsets) if value > 0]
    largest = max(terms)
    log_total = largest + math.log(math.fsum(math.exp(term - largest) for term in terms))
    return math.exp(log_total) if log_total < 709 else math.inf


def internal_rate(cash_flows, dates=None):
    """Unique periodic IRR or annual ACT/365 XIRR for conventional cash flows."""
    values = series(cash_flows, "Cash flows", 2)
    if values[0] >= 0 or min(values[1:]) < 0 or max(values[1:]) <= 0:
        raise ValueError("Requires a negative initial cash flow followed by nonnegative flows and at least one receipt.")
    if dates is None:
        offsets = list(range(len(values)))
    else:
        if not isinstance(dates, list) or len(dates) != len(values):
            raise ValueError("Dates must align with all cash flows.")
        try:
            stamps = [date.fromisoformat(value) for value in dates]
        except (ValueError, TypeError) as exc:
            raise ValueError("Use ISO dates YYYY-MM-DD.") from exc
        if any(stamp.isoformat() != value for stamp, value in zip(stamps, dates)):
            raise ValueError("Use ISO dates YYYY-MM-DD.")
        if any(b <= a for a, b in zip(stamps, stamps[1:])):
            raise ValueError("Cash-flow dates must be strictly increasing.")
        offsets = [(stamp - stamps[0]).days / 365 for stamp in stamps]
    log_rate = _solve_decreasing(
        lambda rate: _positive_cash_flow_pv(values[1:], offsets[1:], rate) + values[0], -30, 30
    )
    return {"xirr_annual_effective" if dates is not None else "irr_per_period": math.expm1(log_rate),
            "assumption": "Conventional cash flows with one sign change. XIRR uses ACT/365; periodic IRR uses equal intervals. Neither measures a guaranteed return."}


def bond(face, coupon_rate, years, payments_per_year=2, yield_rate=None, market_price=None):
    """Price a regular fixed-coupon bullet bond, or solve its yield from price."""
    face, coupon_rate, years = (number(value, label) for value, label in (
        (face, "Face value"), (coupon_rate, "Annual coupon rate"), (years, "Years")))
    frequency = _integer(payments_per_year, "Payments per year", 1, 12)
    count = round(years * frequency) if 0 < years <= 100 else 0
    if face <= 0 or coupon_rate < 0 or not 1 <= count <= 1200 or not math.isclose(
            count, years * frequency, rel_tol=0, abs_tol=1e-9):
        raise ValueError("Use positive face value, nonnegative coupon, and a maturity on a coupon boundary within 100 years.")
    if (yield_rate is None) == (market_price is None):
        raise ValueError("Provide exactly one of annual yield or market price.")
    coupon = face * coupon_rate / frequency
    flows = [coupon] * (count - 1) + [face + coupon]
    offsets = range(1, count + 1)
    if market_price is not None:
        market_price = number(market_price, "Market price")
        if market_price <= 0:
            raise ValueError("Market price must be positive.")
        log_periodic = _solve_decreasing(
            lambda rate: _positive_cash_flow_pv(flows, offsets, rate) - market_price, -25, 25
        )
        yield_rate = frequency * math.expm1(log_periodic)
    else:
        yield_rate = number(yield_rate, "Nominal annual yield")
        if yield_rate <= -frequency:
            raise ValueError("Annual yield must exceed minus the payment frequency.")
        log_periodic = math.log1p(yield_rate / frequency)
    discounted = [value * math.exp(-i * log_periodic) if value else 0
                  for i, value in zip(offsets, flows)]
    price = math.fsum(discounted)
    if price <= 0:
        raise ValueError("Discounted cash flows underflowed the price.")
    macaulay = math.fsum(i * value / frequency for i, value in zip(offsets, discounted)) / price
    periodic_base = math.exp(log_periodic)
    modified = macaulay / periodic_base
    convexity = (math.fsum(i * (i + 1) * value for i, value in zip(offsets, discounted))
                 / (price * (frequency * periodic_base) ** 2))
    return {
        "price": price, "nominal_annual_yield_to_maturity": yield_rate,
        "macaulay_duration_years": macaulay, "modified_duration_years": modified,
        "convexity_per_unit_annual_yield_squared": convexity,
        "dv01_first_order": price * modified * .0001,
        "assumption": "Fixed-rate bullet bond valued on a coupon boundary. Regular coupons, no accrued interest, default or optionality. Yield compounded at coupon frequency.",
    }


def spot_curve(maturities, spot_rates):
    """Compute discount factors and adjacent forwards from user-supplied zero rates."""
    maturities = series(maturities, "Maturities", 2)
    rates = series(spot_rates, "Spot rates", 2)
    if (len(maturities) != len(rates) or maturities[0] <= 0 or maturities[-1] > 100
            or min(rates) <= -1
            or any(b <= a for a, b in zip(maturities, maturities[1:]))):
        raise ValueError("Provide matching strictly increasing maturities within 100 years and rates above -100%.")
    log_discount = [-years * math.log1p(rate) for years, rate in zip(maturities, rates)]
    forwards = [
        {"start_years": start, "end_years": end,
         "forward_rate_annual_effective": math.expm1((left - right) / (end - start))}
        for start, end, left, right in zip(maturities, maturities[1:], log_discount, log_discount[1:])
    ]
    spread = rates[-1] - rates[0]
    return {
        "maturities_years": maturities, "spot_rates_annual_effective": rates,
        "discount_factors": [math.exp(x) for x in log_discount],
        "adjacent_forwards": forwards, "end_minus_front_spread": spread,
        "end_below_front": spread < 0,
        "assumption": "Caller-supplied annual effective zero rates. No curve fit, interpolation or forecast; inversion flag compares only the two ends.",
    }


def cost_of_capital(equity_cost, debt_cost, equity_value, debt_value, tax_rate):
    re, rd, equity, debt, tax = (number(value, label) for value, label in (
        (equity_cost, "Cost of equity"), (debt_cost, "Cost of debt"),
        (equity_value, "Equity market value"), (debt_value, "Debt market value"), (tax_rate, "Tax rate")))
    if min(equity, debt) < 0 or max(equity, debt) <= 0 or not 0 <= tax <= 1:
        raise ValueError("Use nonnegative market values with positive total capital and tax rate in [0, 1].")
    total = equity + debt
    if not math.isfinite(total):
        raise ValueError("Total capital exceeds the supported numeric range.")
    weight = equity / total
    return {"wacc": weight * re + (1 - weight) * rd * (1 - tax),
            "equity_weight": weight, "debt_weight": 1 - weight,
            "after_tax_debt_cost": rd * (1 - tax),
            "assumption": "Caller-supplied market-value weights and costs, with full specified tax shield."}


def dcf(cash_flows, rate, terminal_growth=None, cash=0, debt=0, shares=None):
    """Discount forecast years 1…N and optionally include Gordon growth value."""
    flows = series(cash_flows, "Forecast annual cash flows")
    rate, cash, debt = number(rate, "Annual discount rate"), number(cash, "Cash"), number(debt, "Debt")
    if rate <= -1 or min(cash, debt) < 0:
        raise ValueError("Use a rate above -100% and nonnegative cash and debt.")
    terminal = 0.0
    if terminal_growth is not None:
        grow = number(terminal_growth, "Terminal growth")
        if not -1 < grow < rate or flows[-1] <= 0:
            raise ValueError("Terminal growth must exceed -100%, be below the discount rate, and have a positive final cash flow.")
        terminal = flows[-1] * (1 + grow) / (rate - grow)
    present_flows = present_value(flows, rate) / (1 + rate)
    present_terminal = terminal * math.exp(-len(flows) * math.log1p(rate)) if terminal else 0.0
    enterprise = present_flows + present_terminal
    equity = enterprise + cash - debt
    if shares is not None:
        shares = number(shares, "Shares")
        if shares <= 0:
            raise ValueError("Shares must be positive.")
    return {"enterprise_value": enterprise, "equity_value": equity,
            "value_per_share": equity / shares if shares is not None else None,
            "pv_forecast_cash_flows": present_flows, "pv_terminal_value": present_terminal,
            "terminal_value_share_of_enterprise": _ratio(present_terminal, enterprise),
            "assumption": "Year-end unlevered forecasts from caller, constant discount rate, optional Gordon growth, and cash less debt equity bridge only. Scenario valuation, not a price forecast."}


def _matched(first, second, first_label, second_label):
    first = series(first, first_label)
    second = series(second, second_label)
    if len(first) != len(second):
        raise ValueError("Both series must cover the same observations in order.")
    return first, second


def _probability_ranking(pairs):
    """Tie-aware group integration for ROC and precision-recall curves."""
    total_positive = sum(outcome == 1 for _, outcome in pairs)
    total_negative = len(pairs) - total_positive
    if not total_positive or not total_negative:
        return None, None, None
    tp = fp = 0
    old_recall = old_fpr = 0.0
    old_precision = 1.0
    roc_area = pr_area = average_precision = 0.0
    for _, matched in groupby(sorted(pairs, reverse=True), key=lambda pair: pair[0]):
        labels = [outcome for _, outcome in matched]
        positives = sum(labels)
        tp += positives
        fp += len(labels) - positives
        recall, fpr, precision = tp / total_positive, fp / total_negative, tp / (tp + fp)
        roc_area += (fpr - old_fpr) * (recall + old_recall) / 2
        pr_area += (recall - old_recall) * (precision + old_precision) / 2
        average_precision += (recall - old_recall) * precision
        old_recall, old_fpr, old_precision = recall, fpr, precision
    return roc_area, pr_area, average_precision


def binary_forecast(probabilities, outcomes, threshold=.5, bins=10):
    """Evaluate aligned event probabilities against binary realized outcomes."""
    result = brier_score(probabilities, outcomes)
    threshold = number(threshold, "Classification threshold")
    if not 0 <= threshold <= 1:
        raise ValueError("Threshold must be between 0 and 1.")
    bins = _integer(bins, "Calibration bins", 2, 20)
    groups = [[] for _ in range(bins)]
    tp = fp = tn = fn = impossible = 0
    log_terms = []
    pairs = list(zip(probabilities, outcomes))
    for probability, outcome in pairs:
        groups[min(int(probability * bins), bins - 1)].append((probability, outcome))
        if probability >= threshold:
            tp += outcome
            fp += 1 - outcome
        else:
            tn += 1 - outcome
            fn += outcome
        selected_probability = probability if outcome else 1 - probability
        if selected_probability:
            log_terms.append(-math.log(probability) if outcome else -math.log1p(-probability))
        else:
            impossible += 1
    precision, recall = _ratio(tp, tp + fp), _ratio(tp, tp + fn)
    roc_auc, pr_auc, average_precision = _probability_ranking(pairs)
    reliability = [
        {"lower": index / bins, "upper": (index + 1) / bins, "count": len(group),
         "mean_probability": fmean(pair[0] for pair in group),
         "observed_frequency": fmean(pair[1] for pair in group)}
        for index, group in enumerate(groups) if group
    ]
    return {
        **result, "threshold": threshold, "accuracy": (tp + tn) / len(pairs),
        "precision": precision, "recall": recall, "f1": _ratio(2 * tp, 2 * tp + fp + fn),
        "false_positive_rate": _ratio(fp, fp + tn), "false_negative_rate": _ratio(fn, fn + tp),
        "confusion": {"true_positive": tp, "false_positive": fp, "true_negative": tn, "false_negative": fn},
        "log_loss": math.fsum(log_terms) / len(pairs) if not impossible else None,
        "log_loss_infinite": bool(impossible),
        "roc_auc": roc_auc, "precision_recall_auc_trapezoidal": pr_auc,
        "average_precision": average_precision, "reliability_bins": reliability,
        "assumption": "Evaluate forecasts issued before outcomes. Scores use supplied aligned data only. Empty calibration bins are omitted. Ranking AUC requires both classes. Trapezoidal PR-AUC and average precision use different integration conventions.",
    }


def point_forecast(predictions, actual, prior_values=None, benchmark_predictions=None):
    """Evaluate matched numeric forecasts and optional pre-forecast baselines."""
    predictions, actual = _matched(predictions, actual, "Predictions", "Actual outcomes")

    def scores(values):
        errors = [forecast - outcome for forecast, outcome in zip(values, actual)]
        return {"mean_absolute_error": fmean(abs(error) for error in errors),
                "root_mean_squared_error": math.sqrt(fmean(error ** 2 for error in errors)),
                "mean_forecast_minus_actual": fmean(errors)}

    result = {"observations": len(actual), **scores(predictions)}
    if prior_values is not None:
        priors = series(prior_values, "Prior values")
        if len(priors) != len(actual):
            raise ValueError("Supply one pre-forecast level per outcome.")
        result["directional_accuracy_with_flat_as_class"] = fmean(
            ((forecast > prior) - (forecast < prior)) == ((outcome > prior) - (outcome < prior))
            for forecast, outcome, prior in zip(predictions, actual, priors)
        )
    if benchmark_predictions is not None:
        benchmark = series(benchmark_predictions, "Benchmark forecasts")
        if len(benchmark) != len(actual):
            raise ValueError("Benchmark forecasts must align with all outcomes.")
        benchmark_scores = scores(benchmark)
        result["benchmark"] = benchmark_scores
        result["rmse_ratio_to_benchmark"] = _ratio(result["root_mean_squared_error"],
                                                    benchmark_scores["root_mean_squared_error"])
    result["assumption"] = "Use equal weighting and caller-aligned forecasts issued before outcomes, identical horizons and units, and pre-forecast levels for direction."
    return result


def quantile_forecast(predictions, actual, quantile):
    """Evaluate a given quantile forecast with asymmetric pinball loss."""
    predictions, actual = _matched(predictions, actual, "Predicted quantiles", "Actual outcomes")
    quantile = number(quantile, "Quantile")
    if not 0 < quantile < 1:
        raise ValueError("Quantile must lie strictly between 0 and 1.")
    residual = [outcome - forecast for forecast, outcome in zip(predictions, actual)]
    return {"quantile": quantile, "observations": len(actual),
            "mean_pinball_loss": fmean(max(quantile * error, (quantile - 1) * error)
                                       for error in residual),
            "empirical_fraction_at_or_below_quantile": fmean(error <= 0 for error in residual),
            "assumption": "Aligned forecasts and observations. An empirical fraction is sample coverage, not out-of-sample validation."}


def interval_forecast(lower_bounds, upper_bounds, actual, confidence=.95):
    """Evaluate interval coverage, width, and the Winkler interval score."""
    lower, upper = _matched(lower_bounds, upper_bounds, "Lower bounds", "Upper bounds")
    actual = series(actual, "Actual outcomes")
    confidence = number(confidence, "Nominal confidence")
    if len(actual) != len(lower) or any(left > right for left, right in zip(lower, upper)):
        raise ValueError("Intervals must be ordered and align with actual outcomes.")
    if not 0 < confidence < 1:
        raise ValueError("Nominal confidence must lie strictly between 0 and 1.")
    return {"observations": len(actual), "nominal_confidence": confidence,
            "empirical_coverage": fmean(left <= value <= right for left, right, value in zip(lower, upper, actual)),
            "mean_width": fmean(right - left for left, right in zip(lower, upper)),
            "mean_winkler_score": fmean(
                right - left + 2 * max(left - value, value - right, 0) / (1 - confidence)
                for left, right, value in zip(lower, upper, actual)
            ),
            "assumption": "Inclusive bounds, equally weighted aligned forecasts, and fixed nominal central coverage. Coverage alone does not verify a model."}
