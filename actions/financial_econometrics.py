"""Route bounded local econometric diagnostics from the finance registry."""
import json

from core import financial_econometrics as e
from core.financial_event_study import event_study


_OPERATIONS = {
    "event_study": (event_study, ("event_returns", "events", "as_of"),
                    ("estimation_periods", "pre_event_periods", "post_event_periods", "gap_periods", "adjustment")),
    "markov_transitions": (e.markov_transitions, ("states",), ("horizon", "smoothing", "start")),
    "stationarity": (e.stationarity, ("values",), ("adf_lags", "kpss_lags", "deterministic")),
    "cointegration": (e.cointegration, ("dependent", "explanatory"), ("lags", "deterministic")),
    "serial_dependence": (e.serial_dependence, ("values",), ("max_lag", "model_degrees")),
    "regression_diagnostics": (e.regression_diagnostics, ("target", "features"), ("covariance", "max_lag")),
    "arch_diagnostic": (e.arch_diagnostic, ("returns",), ("lags",)),
    "var": (e.vector_autoregression, ("first", "second"), ("lags",)),
    "level_changes": (e.level_changes, ("values", "penalty"), ("min_segment", "max_breaks")),
    "kalman_filter": (e.kalman_filter, ("values", "observation_variance"),
                      ("initial_level", "initial_variance", "level_variance", "trend_variance",
                       "initial_trend", "missing_indices", "recent")),
}


def run(parameters):
    if not isinstance(parameters, dict):
        return "Provide named econometric operation inputs."
    args = dict(parameters)
    operation = args.pop("operation", None)
    if not isinstance(operation, str) or operation not in _OPERATIONS:
        return "Unsupported econometric operation."
    fn, required, optional = _OPERATIONS[operation]
    if set(args) - set(required + optional):
        return "Unexpected parameters or unsupported options for this econometric operation."
    if not set(required) <= args.keys():
        return "Supply the required inputs for this econometric operation."
    try:
        if operation == "event_study":
            args["returns"] = args.pop("event_returns")
        return json.dumps({"operation": operation, "result": fn(**args)}, allow_nan=False)
    except (ValueError, ArithmeticError) as exc:
        return f"Econometric calculation unavailable: {exc}"


_TEXT = {"type": "STRING"}
_EVENT_RETURNS = {**{key: _TEXT for key in ("period_start", "period_end", "known_at")},
                  **{key: {"type": "NUMBER"} for key in ("asset_return", "benchmark_return")}}
_ARRAY = {"type": "ARRAY", "items": {"type": "NUMBER"}}

TOOL = {
    "name": "financial_econometrics",
    "description": (
        "Read-only econometrics on supplied aligned historical inputs. "
        "stationarity compares fixed-lag ADF and KPSS for levels or trend; cointegration runs pairwise Engle–Granger; "
        "serial_dependence measures PACF and Ljung–Box; regression_diagnostics provides HC3 or HAC uncertainty; "
        "arch_diagnostic checks squared innovation dependence; var fits a bivariate model with Granger F diagnostics; "
        "level_changes finds penalized retrospective mean breaks; kalman_filter estimates causal local states from supplied model variances. "
        "event_study measures descriptive abnormal returns around timestamped releases from supplied returns. "
        "markov_transitions estimates a discrete transition matrix from ordered labels. "
        "Report the assumptions. These tools do not trade, establish causality, or validate live forecasts."
    ),
    "parameters": {"type": "OBJECT", "required": ["operation"], "properties": {
        "operation": {"type": "STRING", "enum": list(_OPERATIONS)},
        "event_returns": {"type": "ARRAY", "items": {"type": "OBJECT", "required": list(_EVENT_RETURNS),
                                                        "properties": _EVENT_RETURNS}},
        "events": {"type": "ARRAY", "items": {"type": "OBJECT", "required": ["event_id", "event_at"],
                     "properties": {"event_id": _TEXT, "event_at": _TEXT,
                                    "kind": {"type": "STRING", "enum": ["event", "earnings", "economic_release"]}}}},
        "as_of": _TEXT,
        "adjustment": {"type": "STRING", "enum": ["market_model", "market_adjusted", "mean_adjusted"]},
        "states": {"type": "ARRAY", "items": {"type": "STRING"}, "description": "Ordered categorical states at equal intervals."},
        "start": {"type": "STRING", "description": "Optional Markov starting state. Defaults to the final provided state."},
        "deterministic": {"type":"STRING", "enum":["constant","trend"]},
        "covariance": {"type":"STRING", "enum":["hc3","hac"]},
        **{name: _ARRAY for name in ("values","dependent","explanatory","target","returns","first","second")},
        "features": {"type":"ARRAY", "items":_ARRAY, "description":"One row of numeric regressors per target observation."},
        "missing_indices": {"type":"ARRAY", "items":{"type":"INTEGER"}, "description":"Zero-based positions skipped by the Kalman filter."},
        **{name: {"type":"INTEGER"} for name in ("adf_lags", "kpss_lags", "lags", "max_lag", "model_degrees",
                                                         "min_segment", "max_breaks", "recent", "horizon", "estimation_periods",
                                                         "pre_event_periods", "post_event_periods", "gap_periods")},
        **{name: {"type":"NUMBER"} for name in ("penalty", "observation_variance", "initial_level",
                                                        "initial_variance", "level_variance", "trend_variance", "initial_trend", "smoothing")},
    }},
    "handler": run,
}
