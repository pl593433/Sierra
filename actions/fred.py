"""Search Federal Reserve Economic Data and read series observations."""

from datetime import date
import re

import requests

from core.integration_tokens import get_token

ACCOUNT = "fred"
_BASE = "https://api.stlouisfed.org/fred"


def _error(message):
    return {"status": "error", "message": message}


def _get(key, path, **params):
    response = requests.get(_BASE + path, params={**params, "api_key": key, "file_type": "json"},
                            timeout=(5, 15), allow_redirects=False)
    if response.status_code in {401, 403}:
        return _error("FRED rejected the API key.")
    if response.status_code == 429:
        return _error("FRED rate limit reached. Try again later.")
    if response.status_code == 400:
        return _error("FRED rejected the API key or request. Check the saved key and series ID.")
    if response.status_code != 200:
        return _error(f"FRED returned HTTP {response.status_code}.")
    data = response.json()
    if not isinstance(data, dict) or "error_code" in data:
        return _error("FRED returned an error. Check the saved key and series ID.")
    return data


def lookup(parameters):
    mode = parameters.get("mode", "observations")
    query = parameters.get("query", "")
    if not isinstance(query, str) or not 0 < len(query.strip()) <= 150:
        return _error("Enter an economic topic or FRED series ID.")
    query = query.strip()
    as_of = parameters.get("as_of")
    vintage = {}
    if as_of is not None:
        try:
            if (mode != "observations" or not isinstance(as_of, str)
                    or date.fromisoformat(as_of).isoformat() != as_of):
                raise ValueError
        except ValueError:
            return _error("Use as_of as a YYYY-MM-DD vintage date in observations mode.")
        vintage = {"realtime_start": as_of, "realtime_end": as_of}
    if mode == "observations":
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", query):
            return _error("Enter a FRED series ID such as CPIAUCSL. Use series search for a topic.")
        count = parameters.get("count", 8)
        if type(count) is not int or not 1 <= count <= 50:
            return _error("Choose between 1 and 50 observations.")
        params = {"series_id": query.upper(), "limit": count, "sort_order": "desc"}
        for field in ("observation_start", "observation_end"):
            if field in parameters:
                try:
                    value = parameters[field]
                    if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
                        raise ValueError
                except ValueError:
                    return _error("Enter dates in YYYY-MM-DD format.")
                params[field] = value
        if params.get("observation_start", "") > params.get("observation_end", "9999-12-31"):
            return _error("The start date must be on or before the end date.")
    elif mode != "search":
        return _error("Choose series search or observations.")
    try:
        key = get_token(ACCOUNT)
    except Exception:
        return _error("Could not read the system credential vault.")
    if not key:
        return _error("Save your FRED API key in Settings → Integrations → FRED first.")

    try:
        summary = {"status": "ok", "source": "FRED", "external_data_untrusted": True}
        if mode == "search":
            data = _get(key, "/series/search", search_text=query, limit=8)
            if data.get("status") == "error":
                return data
            return {**summary, "series": [_series(item) for item in data["seriess"]]}
        metadata = _get(key, "/series", series_id=params["series_id"], **vintage)
        if metadata.get("status") == "error":
            return metadata
        data = _get(key, "/series/observations", **params, **vintage)
        if data.get("status") == "error":
            return data
        observations = []
        for item in data["observations"]:
            # Missing data remains missing. For explicit vintages, refuse a
            # response that cannot attest to the requested real-time period.
            if as_of and not (item["realtime_start"] <= as_of <= item["realtime_end"]):
                return _error("FRED did not verify the requested vintage.")
            record = {"date": item["date"], "value": None if item["value"] == "." else item["value"]}
            if as_of:
                record.update(realtime_start=item["realtime_start"], realtime_end=item["realtime_end"])
            observations.append(record)
        return {**summary, "series": _series(metadata["seriess"][0]), "as_of": as_of,
                "observations": observations}
    except (requests.RequestException, ValueError, TypeError, KeyError, IndexError, AttributeError):
        return _error("Could not retrieve FRED data. Try again shortly.")


def _series(item):
    identifier = item["id"]
    return {"id": identifier, "title": item["title"], "units": item.get("units"),
            "frequency": item.get("frequency"), "url": f"https://fred.stlouisfed.org/series/{identifier}"}


def check_connection():
    try:
        key = get_token(ACCOUNT)
        if not key:
            return False, "Save your FRED API key first."
        result = _get(key, "/series", series_id="FEDFUNDS")
    except Exception:
        return False, "Could not verify the FRED connection."
    if result.get("status") == "error":
        return False, result["message"]
    if not result.get("seriess"):
        return False, "FRED did not return the test series."
    return True, "FRED connection verified."


TOOL = {
    "name": "fred",
    "description": (
        "Use Federal Reserve Economic Data (FRED) for economic series search and dated observations. "
        "Resolve topics to series IDs, then report observation dates, units, and the series URL. "
        "An observation date is its reference period. Never ask for an API key in chat."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "mode": {"type": "STRING", "enum": ["search", "observations"]},
            "query": {"type": "STRING", "description": "Search topic or exact series ID such as FEDFUNDS."},
            "count": {"type": "INTEGER", "description": "Maximum observations, 1–50, newest first."},
            "as_of": {"type": "STRING", "description": "Optional historical publication vintage date in YYYY-MM-DD, distinct from the observation dates."},
            "observation_start": {"type": "STRING", "description": "Optional start date YYYY-MM-DD."},
            "observation_end": {"type": "STRING", "description": "Optional end date YYYY-MM-DD."},
        },
        "required": ["mode", "query"],
    },
    "handler": lookup,
}
