"""Route supplied time-series data to bounded research calculations."""
import json

from core import financial_dcc as dcc
from core import financial_timeseries as ts
from core import financial_volatility as volatility

_OPERATIONS = {
    "fit_dcc": (dcc.fit_dcc, ("standardized_residuals",), ("holdout", "recent", "max_iterations")),
    "filter_dcc": (dcc.filter_dcc, ("standardized_residuals", "target", "alpha", "beta"), ("recent",)),
    "range_volatility": (ts.range_volatility, ("bars",), ("periods",)),
    "descriptive_regime": (ts.descriptive_regime, ("returns",), ("window", "calibration", "trend_threshold")),
    "profile": (ts.time_series_profile, ("values",), ("max_lag",)),
    "ewma": (ts.ewma_volatility, ("returns",), ("decay", "periods", "initialization")),
    "fit_volatility": (volatility.fit_volatility, ("returns",),
                       ("model", "holdout", "horizon", "estimate_mean", "max_iterations")),
    "filter_volatility": (volatility.filter_volatility, ("returns", "model", "parameters", "initial_variance"),
                          ("mean", "horizon")),
    "walk_forward_ar": (ts.walk_forward_ar, ("values",), ("lags", "training_window", "holdout")),
    "simulate": (ts.simulate_process, ("process", "initial", "horizon"),
                 ("steps", "paths", "seed", "drift", "volatility", "mean_reversion", "long_run_mean", "threshold")),
}


def run(parameters):
    args = dict(parameters or {})
    operation = args.pop("operation", None)
    if not isinstance(operation, str) or operation not in _OPERATIONS:
        return "Unsupported time-series research operation."
    fn, required, optional = _OPERATIONS[operation]
    conditional_limit = None
    if operation in ("fit_volatility", "filter_volatility"):
        conditional_limit = args.pop("conditional_limit", 100)
        if type(conditional_limit) is not int or not 0 <= conditional_limit <= 5_000:
            return "Use a conditional_limit from 0 to 5,000."
        horizon = args.get("horizon")
        if type(horizon) is float and horizon.is_integer():
            args["horizon"] = int(horizon)
    if any(name not in required + optional for name in args) or not all(name in args for name in required):
        return "Supply only the required and optional inputs for the selected operation."
    try:
        result = fn(**args)
        if conditional_limit is not None:
            path = result["conditional_variances"]
            result["conditional_variances"] = path[-conditional_limit:] if conditional_limit else []
            result["omitted_oldest_conditional_variances"] = max(0, len(path) - conditional_limit)
        return json.dumps({"operation": operation, "result": result}, allow_nan=False)
    except (ValueError, ArithmeticError) as exc:
        return f"Time-series calculation unavailable: {exc}"


TOOL = {
    "name": "financial_timeseries",
    "description": "Read-only time-series diagnostics, EWMA volatility, rolling fixed-order AR versus naive holdout evaluation, range volatility, GARCH-family filtering and fitting with optional holdout, descriptive trailing regimes, and seeded Brownian, GBM, or OU Monte Carlo on supplied inputs. Fit_dcc and filter_dcc estimate time-varying correlations from aligned standardized residuals. Decimal volatility/drift/horizon units must match. Historical baselines and synthetic simulations are never live forecasts.",
    "parameters": {"type": "OBJECT", "required": ["operation"], "properties": {
        "operation": {"type": "STRING", "enum": list(_OPERATIONS)},
        **{name: {"type": "ARRAY", "items": {"type": "ARRAY", "items": {"type": "NUMBER"}}}
           for name in ("standardized_residuals", "target")},
        "model": {"type": "STRING", "enum": ["garch", "egarch", "gjr_garch"]},
        "parameters": {"type": "OBJECT", "required": ["omega", "alpha", "beta"], "properties": {
            name: {"type": "NUMBER"} for name in ("omega", "alpha", "beta", "gamma")
        }},
        "estimate_mean": {"type": "BOOLEAN"},
        "conditional_limit": {"type": "INTEGER", "description": "Latest conditional variances to return for GARCH-family operations, default 100."},
        "process": {"type": "STRING", "enum": ["gbm", "brownian", "ornstein_uhlenbeck"]},
        **{k: {"type": "ARRAY", "items": {"type": "NUMBER"}} for k in ("values","returns")},
        "bars": {"type": "ARRAY", "items":{"type":"ARRAY", "items":{"type":"NUMBER"}}, "description":"Rows of open, high, low, close."},
        **{k: {"type": "INTEGER"} for k in ("max_lag","periods","initialization","window","calibration","lags","training_window","holdout","steps","paths","seed","max_iterations","recent")},
        **{k: {"type": "NUMBER"} for k in ("decay","trend_threshold","initial","horizon","drift","volatility","mean_reversion","long_run_mean","threshold","initial_variance","mean","alpha","beta")},
    }},
    "handler": run,
}
