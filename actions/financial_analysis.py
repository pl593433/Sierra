"""Read-only deterministic finance research for the existing action registry."""
import json

from core import financial_analysis as finance

_OPERATIONS = {
    "conditional_probability": (finance.conditional_probability, ("joint_count", "condition_count"), ()),
    "brier_score": (finance.brier_score, ("probabilities", "outcomes"), ()),
    "npv": (finance.present_value, ("cash_flows", "rate"), ()),
    "beta_update": (finance.beta_update, ("successes", "failures"), ("alpha", "beta")),
    "european_option": (finance.european_option, ("spot", "strike", "years", "rate", "volatility"), ("kind", "dividend")),
    "historical_risk": (finance.risk_summary, ("returns",), ("periods", "confidence")),
    "moving_average_backtest": (finance.moving_average_backtest, ("prices", "fast", "slow"), ("cost_bps",)),
}


def run(parameters):
    arguments = dict(parameters or {})
    operation = arguments.pop("operation", None)
    if not isinstance(operation, str) or operation not in _OPERATIONS:
        return "Unsupported operation. This tool only calculates or simulates using supplied data."
    fn, required, optional = _OPERATIONS[operation]
    if set(arguments) - set(required + optional):
        return "Unexpected parameters. Only research calculation inputs are accepted."
    if not all(field in arguments for field in required):
        return "Missing data: " + ", ".join(field for field in required if field not in arguments)
    try:
        result = fn(*(arguments[field] for field in required),
                    **{field: arguments[field] for field in optional if field in arguments})
        return json.dumps({"operation": operation, "input_source": "caller-supplied; verify provenance", "result": result},
                          allow_nan=False)
    except (ValueError, ArithmeticError) as exc:
        return f"Calculation unavailable: {exc}"


_NUMBERS = ("rate", "alpha", "beta", "spot", "strike", "years", "volatility",
            "dividend", "confidence", "cost_bps")
_INTEGERS = ("successes", "failures", "periods", "fast", "slow", "joint_count", "condition_count")

TOOL = {
    "name": "financial_analysis",
    "description": "Deterministic read-only finance research. Use npv for time-zero cash flows and per-period decimal rate; beta_update for Bernoulli event counts; european_option for theoretical BSM valuation and Greeks on decimal inputs; historical_risk for ordered equal-period decimal returns; moving_average_backtest for a next-close long/cash simulation on ordered prices. Use conditional_probability for empirical event counts and brier_score for binary forecast evaluation. Supply verified data and explain assumptions; outputs are not trades or forecasts.",
    "parameters": {"type": "OBJECT", "required": ["operation"], "properties": {
        "operation": {"type": "STRING", "enum": list(_OPERATIONS)},
        **{field: {"type": "NUMBER"} for field in _NUMBERS},
        **{field: {"type": "INTEGER"} for field in _INTEGERS},
        **{field: {"type": "ARRAY", "items": {"type": "NUMBER"}} for field in ("cash_flows", "returns", "prices", "probabilities", "outcomes")},
        "kind": {"type": "STRING", "enum": ["call", "put"]},
    }},
    "handler": run,
}
