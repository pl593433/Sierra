"""Point-in-time validation of supplied financial research inputs."""

import json
import sqlite3

from core import financial_validation as validation
from core.financial_feature_panel import build_feature_panel

_COHORT = ("model", "version", "instrument", "event", "horizon_seconds")
_OPERATIONS = {
    "validation_splits": (
        validation.validation_splits, ("intervals",),
        ("folds", "mode", "test_folds", "embargo_seconds", "offset", "limit"),
    ),
    "conformal_interval": (
        validation.conformal_interval, ("calibration", "prediction", "inference_at"), ("alpha",),
    ),
    "feature_panel": (build_feature_panel, ("snapshots", "memberships", "observations", "features"),
                      ("forward_labels", "label_cutoff")),
    "log_forecast": (
        validation.log_forecast,
        ("forecast_id", *_COHORT, "origin_at", "data_as_of", "probability"), (),
    ),
    "log_outcome": (validation.log_outcome, ("forecast_id", "actual", "known_at"), ()),
    "forecast_audit": (validation.forecast_audit, _COHORT, ("as_of", "limit")),
    "evaluate_forecasts": (
        validation.evaluate_forecasts, _COHORT, ("as_of", "limit", "block_length", "repetitions", "seed"),
    ),
}


def run(parameters):
    if not isinstance(parameters, dict):
        return "Supply named inputs for one validation operation."
    arguments = dict(parameters)
    operation = arguments.pop("operation", None)
    if not isinstance(operation, str) or operation not in _OPERATIONS:
        return "Unsupported operation. This tool only validates and stores experimental research locally."
    function, required, optional = _OPERATIONS[operation]
    panel_page = None
    if operation == "feature_panel":
        offset, limit = arguments.pop("page_offset", 0), arguments.pop("page_limit", 40)
        if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 150:
            return "Use a nonnegative page_offset and page_limit from 1 to 150."
        panel_page = (offset, limit)
    if set(arguments) - set(required + optional):
        return "Unexpected parameters for the validation operation."
    if not all(field in arguments for field in required):
        return "Missing data: " + ", ".join(field for field in required if field not in arguments)
    try:
        result = function(**arguments)
        if panel_page is not None:
            offset, limit = panel_page
            total = len(result["panel"])
            rows = result["panel"][offset:offset + limit]
            keys = {(row["as_of"], row["instrument"]) for row in rows}
            result.update(panel=rows, panel_total=total, page_offset=offset,
                          next_page_offset=offset + limit if offset + limit < total else None,
                          forward_labels=[label for label in result["forward_labels"]
                                          if (label["as_of"], label["instrument"]) in keys])
        return json.dumps({"operation": operation, "result": result}, allow_nan=False)
    except (TypeError, ValueError, ArithmeticError) as exc:
        return f"Validation unavailable: {exc}"
    except (OSError, sqlite3.Error):
        return "Validation unavailable: could not read or write the local experimental forecast ledger."


_TIMESTAMP = {"type": "STRING", "description": "ISO timestamp with an explicit timezone."}
_INTERVALS = {
    "type": "ARRAY", "items": {
        "type": "OBJECT", "required": ["origin_at", "label_available_at"],
        "properties": {"origin_at": _TIMESTAMP, "label_available_at": _TIMESTAMP},
    },
}
_CALIBRATION = {
    "type": "ARRAY", "items": {
        "type": "OBJECT", "required": ["issued_at", "known_at", "prediction", "actual"],
        "properties": {
            "issued_at": _TIMESTAMP, "known_at": _TIMESTAMP, "prediction": {"type": "NUMBER"},
            "actual": {"type": "NUMBER"},
        },
    },
}
_TEXT = {"type": "STRING"}
_VALUE = {"type": "NUMBER", "nullable": True}
_BASE_PANEL_FIELDS = {"instrument": _TEXT, "known_at": _TIMESTAMP}


def _panel_records(required, optional=None):
    return {"type": "ARRAY", "items": {"type": "OBJECT", "required": list(required),
                                     "properties": {**required, **(optional or {})}}}


TOOL = {
    "name": "financial_validation",
    "description": (
        "Build a point-in-time cross-sectional feature panel from supplied dated memberships and observations, "
        "with optional separately scoped forward labels. Generate paged purged, combinatorial or chronological walk-forward split plans from dated labels; "
        "calculate experimental split-conformal intervals from prefit held-out forecasts and observed outcomes; "
        "audit or score an exact locally recorded forecast cohort as of a cutoff. "
        "Use log_forecast or log_outcome only when the user explicitly requests a local experimental research record. "
        "Forecasts can be registered only before their target, outcomes only at or after it. "
        "No forecast generation, production model approval, orders, brokerage accounts, or executions."
    ),
    "parameters": {"type": "OBJECT", "required": ["operation"], "properties": {
        "operation": {"type": "STRING", "enum": list(_OPERATIONS)},
        "mode": {"type": "STRING", "enum": ["purged", "combinatorial", "walk_forward"]},
        "intervals": _INTERVALS,
        "calibration": _CALIBRATION,
        "snapshots": {"type": "ARRAY", "items": _TIMESTAMP},
        "memberships": _panel_records({**_BASE_PANEL_FIELDS, "effective_from": _TIMESTAMP},
                                      {"effective_until": {**_TIMESTAMP, "nullable": True}}),
        "observations": _panel_records({**_BASE_PANEL_FIELDS, "feature": _TEXT, "unit": _TEXT,
                                        "observed_at": _TIMESTAMP, "value": _VALUE}, {"source": _TEXT}),
        "features": _panel_records({"feature": _TEXT, "unit": _TEXT}, {
            "transform": {"type": "STRING", "enum": ["raw", "rank", "zscore", "winsorize"]},
            "max_age_seconds": {"type": "INTEGER"}, "winsor_tail": {"type": "NUMBER"},
            "min_group_size": {"type": "INTEGER"},
        }),
        "forward_labels": _panel_records({**_BASE_PANEL_FIELDS, "label": _TEXT, "unit": _TEXT,
                                         "origin_at": _TIMESTAMP, "target_at": _TIMESTAMP, "value": _VALUE},
                                        {"source": _TEXT}),
        "label_cutoff": _TIMESTAMP,
        "page_offset": {"type": "INTEGER", "description": "Feature panel page start, default 0."},
        "page_limit": {"type": "INTEGER", "description": "Rows per feature panel page, default 40."},
        **{field: {"type": "STRING"} for field in
           ("model", "version", "instrument", "event", "forecast_id")},
        **{field: _TIMESTAMP for field in ("origin_at", "data_as_of", "inference_at", "known_at", "as_of")},
        **{field: {"type": "NUMBER"} for field in ("prediction", "alpha", "probability")},
        **{field: {"type": "INTEGER"} for field in ("folds", "test_folds", "embargo_seconds", "offset",
                                                    "limit", "horizon_seconds", "actual", "block_length",
                                                    "repetitions", "seed")},
    }},
    "handler": run,
}
