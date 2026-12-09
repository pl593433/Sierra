"""Expose bounded read-only financial calculations on supplied observations."""
import json

from core import financial_allocation as allocation
from core import financial_rates as rates
from core import financial_risk as risk

_OPERATIONS = {
    "performance": (risk.performance, ("returns",), ("periods", "risk_free_rate", "benchmark")),
    "trade_metrics": (risk.trade_metrics, ("trade_pnl",), ()),
    "portfolio": (risk.portfolio, ("asset_returns", "weights"), ("periods", "shrinkage", "confidence")),
    "risk_budgeting": (allocation.risk_budgeting, ("covariance",), ("budgets", "shrinkage")),
    "hierarchical_risk_parity": (allocation.hierarchical_risk_parity, ("covariance",), ("shrinkage",)),
    "portfolio_stress": (risk.portfolio_stress, ("weights", "scenario_shocks"), ()),
    "portfolio_tail": (risk.portfolio_tail, ("returns", "method"), ("confidence", "horizon", "simulations", "seed")),
    "compounding": (risk.compounding, ("principal", "rate", "years"), ("frequency",)),
    "internal_rate": (risk.internal_rate, ("cash_flows",), ("dates",)),
    "bond": (risk.bond, ("face", "coupon_rate", "years"), ("payments_per_year", "yield_rate", "market_price")),
    "spot_curve": (risk.spot_curve, ("maturities", "spot_rates"), ()),
    "bootstrap_curve": (rates.bootstrap_curve, ("instruments",), ()),
    "curve_price": (rates.curve_price, ("maturities", "discount_factors", "cashflows"), ("shift_bps", "full_price")),
    "fit_zero_curve": (rates.fit_zero_curve, ("maturities", "zero_rates", "decay_years"),
                       ("secondary_decay_years", "evaluate_maturities")),
    "wacc": (risk.cost_of_capital, ("equity_cost", "debt_cost", "equity_value", "debt_value", "tax_rate"), ()),
    "dcf": (risk.dcf, ("cash_flows", "rate"), ("terminal_growth", "cash", "debt", "shares")),
    "binary_forecast": (risk.binary_forecast, ("probabilities", "outcomes"), ("threshold", "bins")),
    "point_forecast": (risk.point_forecast, ("predictions", "actual"), ("prior_values", "benchmark_predictions")),
    "quantile_forecast": (risk.quantile_forecast, ("predictions", "actual", "quantile"), ()),
    "interval_forecast": (risk.interval_forecast, ("lower_bounds", "upper_bounds", "actual"), ("confidence",)),
}


def run(parameters):
    if not isinstance(parameters, dict):
        return "Supply named parameters for one read-only research operation."
    arguments = dict(parameters)
    operation = arguments.pop("operation", None)
    if not isinstance(operation, str) or operation not in _OPERATIONS:
        return "Unsupported operation. This tool evaluates supplied data only."
    function, required, optional = _OPERATIONS[operation]
    if set(arguments) - set(required + optional):
        return "Unexpected parameters. Only calculation inputs are accepted."
    if not all(field in arguments for field in required):
        return "Missing data: " + ", ".join(field for field in required if field not in arguments)
    try:
        result = function(**arguments)
        return json.dumps({
            "operation": operation, "input_source": "caller-supplied", "result": result,
        }, allow_nan=False)
    except (ValueError, ArithmeticError) as exc:
        return f"Calculation unavailable: {exc}"


_ARRAYS = {
    "returns": "Ordered equal-period decimal total returns.",
    "benchmark": "Ordered benchmark total returns aligned with returns.",
    "trade_pnl": "Realized P&L per closed trade in consistent units.",
    "budgets": "Optional nonnegative risk budgets summing to one, one per covariance row.",
    "weights": "Nonnegative asset weights summing to one.",
    "cash_flows": "Year 1 through N for DCF; include time-zero outflow for IRR or XIRR.",
    "maturities": "Increasing zero-rate maturities in years.",
    "discount_factors": "Positive zero-coupon discount factors matching maturities.",
    "zero_rates": "Continuously compounded decimal zero rates for fitting.",
    "evaluate_maturities": "Optional increasing maturities in years at which to evaluate the fit.",
    "spot_rates": "Annual effective zero rates as decimals.",
    "probabilities": "Forecast event probabilities in [0, 1].",
    "outcomes": "Realized binary outcomes aligned with probabilities.",
    "predictions": "Point or quantile forecasts aligned with actual outcomes.",
    "actual": "Actual observed values aligned in order with forecasts.",
    "prior_values": "Known levels at forecast time, used to score movement direction.",
    "benchmark_predictions": "Benchmark predictions aligned with actual values.",
    "lower_bounds": "Prediction intervals' lower bounds, aligned with actual outcomes.",
    "upper_bounds": "Prediction intervals' upper bounds, aligned with actual outcomes.",
}
_NUMBER = {"type": "NUMBER"}
_NUMERIC_ARRAY = {"type": "ARRAY", "items": _NUMBER}
TOOL = {
    "name": "financial_risk",
    "description": (
        "Read-only analysis on supplied data. Portfolio: covariance, long-only minimum variance, "
        "concentration and contributions. Risk_budgeting and hierarchical_risk_parity use supplied covariance. Portfolio_stress: static scenario exposures; "
        "portfolio_tail: Gaussian and bootstrap VaR and expected shortfall. "
        "Performance and trade_metrics compute risk-adjusted, benchmark and closed-trade metrics. "
        "Bond: fixed-coupon price or YTM, duration and convexity. Spot_curve: discount factors, "
        "inversion and forward rates. Bootstrap_curve, curve_price and fit_zero_curve support cash-flow and fixed-decay term-structure research. Wacc, dcf, compounding and internal_rate: valuation and "
        "cash-flow math. Binary_forecast, point_forecast, quantile_forecast and interval_forecast "
        "score past predictions against realized outcomes. Use rates and returns as decimals. "
        "Never treat results as orders, market quotes, or live forecasts."
    ),
    "parameters": {"type": "OBJECT", "required": ["operation"], "properties": {
        "operation": {"type": "STRING", "enum": list(_OPERATIONS)},
        **{name: {**_NUMERIC_ARRAY, "description": description} for name, description in _ARRAYS.items()},
        "cashflows": {"type": "ARRAY", "items": _NUMERIC_ARRAY, "description": "Rows [years, amount]."},
        "instruments": {"type": "ARRAY", "items": {"type": "OBJECT", "required": ["full_price", "cashflows"],
            "properties": {"full_price": _NUMBER, "cashflows": {"type": "ARRAY", "items": _NUMERIC_ARRAY}}}},
        "covariance": {"type": "ARRAY", "items": _NUMERIC_ARRAY, "description": "Aligned square covariance matrix."},
        "asset_returns": {"type": "ARRAY", "items": _NUMERIC_ARRAY, "description": "One row per asset. Columns are aligned ordered dates."},
        "scenario_shocks": {"type": "ARRAY", "items": _NUMERIC_ARRAY, "description": "One row per scenario with a decimal shock per asset."},
        "method": {"type": "STRING", "enum": ["gaussian", "bootstrap"]},
        "dates": {"type": "ARRAY", "items": {"type": "STRING"}, "description": "Strictly increasing ISO dates aligned with XIRR cash flows."},
        **{name: {"type": "INTEGER"} for name in ("periods", "frequency", "payments_per_year", "bins", "horizon", "simulations", "seed")},
        **{name: _NUMBER for name in ("risk_free_rate", "shrinkage", "confidence", "principal",
                                     "rate", "years", "face", "coupon_rate", "yield_rate", "market_price",
                                     "equity_cost", "debt_cost", "equity_value", "debt_value", "tax_rate",
                                     "terminal_growth", "cash", "debt", "shares", "threshold", "quantile",
                                     "shift_bps", "full_price", "decay_years", "secondary_decay_years")},
    }},
    "handler": run,
}
