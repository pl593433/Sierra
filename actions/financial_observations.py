"""Read-only normalized snapshot over Sierra's existing provider actions."""
from core.financial_fx_panel import translate_panel
from core.financial_instruments import resolve_metadata
from core.financial_observations import capabilities, snapshot


def run(parameters):
    args = dict(parameters or {})
    operation = args.pop("operation", None)
    try:
        if operation == "providers" and not args:
            return {"providers": capabilities()}
        if operation == "snapshot" and "instruments" in args and set(args) <= {"instruments","max_age_seconds"}:
            return snapshot(**args)
        if operation == "translate_fx_panel" and {"assets", "fx_series", "target_currency"} <= args.keys() <= {
            "assets", "fx_series", "target_currency", "max_age_seconds", "recent",
        }:
            args["assets"] = _panel_series(args["assets"], ("symbol", "currency"), ("mark_time", "price"))
            args["fx_series"] = _panel_series(args["fx_series"], ("base", "quote"), ("observed_at", "available_at", "rate"))
            return translate_panel(**args)
        if operation == "resolve_metadata" and set(args) == {"lookup", "records", "effective_date", "as_of"}:
            return resolve_metadata(**args)
    except (TypeError, ValueError, ArithmeticError) as exc:
        return f"Observations unavailable: {exc}"
    return "Choose providers, snapshot with explicit instruments, resolve_metadata with supplied dated instrument records, or translate_fx_panel with supplied FX versions."


def _panel_series(rows, keys, fields):
    if not isinstance(rows, list):
        raise ValueError("Supply a list of labelled observation series.")
    result = []
    for row in rows:
        if not isinstance(row, dict) or row.keys() != {*keys, "observations"} or not isinstance(row["observations"], list):
            raise ValueError("Supply series labels and observation rows.")
        observations = []
        for item in row["observations"]:
            if not isinstance(item, dict) or item.keys() != set(fields):
                raise ValueError("An observation has missing or unexpected fields.")
            observations.append([item[key] for key in fields])
        result.append({**row, "observations": observations})
    return result


def _panel_schema(keys, timestamps, value):
    fields = {**{key: _TEXT for key in timestamps}, value: {"type": "NUMBER"}}
    return {"type": "ARRAY", "items": {"type": "OBJECT", "required": [*keys, "observations"], "properties": {
        **{key: _TEXT for key in keys}, "observations": {"type": "ARRAY", "items": {
            "type": "OBJECT", "required": list(fields), "properties": fields,
        }},
    }}}


_TEXT = {"type": "STRING"}
_LOOKUP = {key: _TEXT for key in ("provider", "exchange", "symbol")}
_REQUIRED = {**_LOOKUP, **{key: _TEXT for key in ("mapping_id", "instrument_id", "asset_class", "currency",
                                                "source", "known_at", "effective_from")}}
_METADATA = {**_REQUIRED, **{key: _TEXT for key in ("effective_through", "contract_type", "expiry", "option_type")},
             **{key: {"type": "NUMBER"} for key in ("strike", "contract_multiplier", "tick_size")}}
TOOL = {
    "name":"financial_observations",
    "description":"Normalized sourced stock, crypto, and FX observations using existing read-only adapters. Choose up to six explicit provider instruments. Compare only matching timestamps, currency and identities; date-only values do not establish current tradability. Providers mode does not test credentials. Resolve_metadata matches an exact provider, venue and symbol in supplied point-in-time mappings; it cannot verify a provider listing. Translate_fx_panel uses supplied as-of direct or inverse FX versions for mark and return translation.",
    "parameters":{"type":"OBJECT","required":["operation"],"properties":{
        "operation":{"type":"STRING","enum":["providers", "snapshot", "resolve_metadata", "translate_fx_panel"]},
        "assets": _panel_schema(("symbol", "currency"), ("mark_time",), "price"),
        "fx_series": _panel_schema(("base", "quote"), ("observed_at", "available_at"), "rate"),
        "target_currency": _TEXT,
        "recent": {"type": "INTEGER"},
        "lookup": {"type": "OBJECT", "required": list(_LOOKUP), "properties": _LOOKUP},
        "records": {"type": "ARRAY", "items": {"type": "OBJECT", "required": list(_REQUIRED), "properties": _METADATA}},
        "effective_date": _TEXT, "as_of": _TEXT,
        "instruments":{"type":"ARRAY","items":{"type":"OBJECT","required":["provider"],"properties":{
            "provider":{"type":"STRING","enum":["finnhub","alpha_vantage","coingecko","frankfurter"]},
            "symbol":{"type":"STRING","description":"Exact provider ticker or CoinGecko coin ID."},
            "base":{"type":"STRING","description":"Three-letter FX base."},
            "currency":{"type":"STRING","description":"Requested currency, required for FX and optional for crypto."},
            "date":{"type":"STRING","description":"Optional FX reference date YYYY-MM-DD."},
            "exchange":{"type":"STRING","description":"Caller-supplied exchange label, not provider-verified."},
        }}},
        "max_age_seconds":{"type":"INTEGER","description":"Freshness threshold for observations that include a time of day."},
    }},
    "handler":run,
}
