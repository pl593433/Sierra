import json
from pathlib import Path

from core.financial_calendar import load_calendar
from core.financial_corporate_actions import adjust_supplied
from core.financial_history import daily
from core.local_data import user_file
from core.trading_alerts import AlertUnavailable


def run(parameters):
    try:
        if not isinstance(parameters, dict):
            raise ValueError("Supply named historical research inputs.")
        operation = parameters.get("operation", "daily")
        if operation == "daily":
            return json.dumps(daily(parameters.get("symbol"), parameters.get("start"), parameters.get("end"),
                                    refresh=parameters.get("refresh") is True, as_of=parameters.get("as_of"),
                                    calendar_file=parameters.get("calendar_file")))
        if operation == "adjust_supplied":
            fields = dict(parameters)
            fields.pop("operation")
            calendar_file = fields.pop("calendar_file", None)
            calendar = load_calendar(calendar_file) if calendar_file is not None else None
            if "inputs_file" in fields:
                if fields.keys() != {"as_of", "inputs_file"}:
                    raise ValueError("With inputs_file, provide only the cutoff and optional calendar.")
                fields = {**_load_assumptions(fields["inputs_file"]), "as_of": fields["as_of"]}
            return json.dumps(adjust_supplied(**fields, calendar=calendar), allow_nan=False)
        raise ValueError("Choose daily or adjust_supplied.")
    except (AlertUnavailable, ValueError, TypeError, OSError, ArithmeticError) as exc:
        return f"Historical data unavailable: {exc}"


def _load_assumptions(name):
    if not isinstance(name, str) or not 1 <= len(name) <= 400 or Path(name).suffix.casefold() != ".json":
        raise ValueError("Select a supplied adjustment JSON file from Given Data or My Files.")
    with user_file(name).open("rb") as handle:
        content = handle.read(1_500_001)
    if len(content) > 1_500_000:
        raise ValueError("Adjustment JSON exceeds the size limit.")
    try:
        data = json.loads(content)
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("Adjustment file is not valid UTF JSON.") from exc
    if not isinstance(data, dict) or data.keys() != {
        "instrument", "raw_source", "bar_price_basis", "bars", "action_log",
    }:
        raise ValueError("Adjustment file must contain instrument, raw_source, bar_price_basis, bars and action_log.")
    return data


_TEXT = {"type": "STRING"}
_BAR_FIELDS = {"session_date": _TEXT, "known_at": _TEXT,
               **{key: {"type": "NUMBER"} for key in ("open", "high", "low", "close", "volume")}}
_EVENT_FIELDS = {"event_id": _TEXT, "ex_date": _TEXT, "known_at": _TEXT, "source": _TEXT,
                 "type": {"type": "STRING", "enum": ["split", "cash_dividend"]},
                 "status": {"type": "STRING", "enum": ["active", "cancelled"]},
                 "value": {"type": "NUMBER", "description": "Split new shares per old share or cash per post-split share."}}
_LOG_FIELDS = {key: _TEXT for key in ("instrument_id", "symbol", "exchange", "currency", "source",
                                      "covered_from", "covered_through", "coverage_known_at")}
_INSTRUMENT_FIELDS = {key: _TEXT for key in ("instrument_id", "symbol", "exchange", "currency", "timezone")}
TOOL = {
    "name": "financial_history",
    "description": ("Daily read-only historical NSE/BSE cash candles from the FYERS cache. For daily supply symbol, "
                    "start and end ISO dates and set refresh=true only on explicit request. Use as_of for retained "
                    "vintages. For adjust_supplied use sourced raw equity bars and a matching point-in-time action log "
                    "to compute split prices and gross cash total returns. No orders or live prices."),
    "parameters": {"type": "OBJECT", "properties": {
        "operation": {"type": "STRING", "enum": ["daily", "adjust_supplied"]},
        "symbol": _TEXT, "start": _TEXT, "end": _TEXT,
        "refresh": {"type": "BOOLEAN"},
        "as_of": {"type": "STRING", "description": "Timezone-aware cutoff. Required for supplied adjustments."},
        "calendar_file": {"type": "STRING", "description": "Optional matching cash calendar JSON in Given Data or My Files."},
        "instrument": {"type": "OBJECT", "required": list(_INSTRUMENT_FIELDS), "properties": _INSTRUMENT_FIELDS},
        "raw_source": _TEXT,
        "bar_price_basis": {"type": "STRING", "enum": ["unadjusted"]},
        "inputs_file": {"type": "STRING", "description": "Optional supplied raw bars and event log JSON in Given Data or My Files."},
        "bars": {"type": "ARRAY", "items": {"type": "OBJECT", "required": list(_BAR_FIELDS), "properties": _BAR_FIELDS}},
        "action_log": {"type": "OBJECT", "required": [*_LOG_FIELDS, "events"], "properties": {
            **_LOG_FIELDS, "events": {"type": "ARRAY", "items": {"type": "OBJECT", "required": list(_EVENT_FIELDS),
                                                                   "properties": _EVENT_FIELDS}},
        }},
    }},
    "handler": run,
}
