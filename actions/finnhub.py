"""Read Finnhub stock quotes and symbol matches using a saved API key."""

from datetime import datetime, timezone
import re

import requests

from core.integration_tokens import get_token

ACCOUNT = "finnhub"
_BASE = "https://finnhub.io/api/v1"


def _error(message):
    return {"status": "error", "message": message}


def lookup(parameters):
    mode = parameters.get("mode", "quote")
    query = parameters.get("query", "")
    if not isinstance(query, str) or not 0 < len(query.strip()) <= 100:
        return _error("Enter a ticker or company name.")
    query = query.strip()
    if mode == "quote":
        if not re.fullmatch(r"[A-Za-z0-9^][A-Za-z0-9.^_:/-]{0,39}", query):
            return _error("Enter a stock ticker. Use symbol search for a company name.")
        path, params = "/quote", {"symbol": query.upper()}
    elif mode == "search":
        path, params = "/search", {"q": query}
    else:
        return _error("Choose quote or symbol search.")
    try:
        key = get_token(ACCOUNT)
    except Exception:
        return _error("Could not read the system credential vault.")
    if not key:
        return _error("Save your API key in Settings → Integrations → Finnhub first.")

    try:
        response = requests.get(
            _BASE + path, params=params, headers={"X-Finnhub-Token": key},
            timeout=(5, 15), allow_redirects=False,
        )
        if response.status_code == 429:
            return _error("Finnhub rate limit reached. Try again later.")
        if response.status_code in {401, 403}:
            return _error("Finnhub denied access. Check the saved API key and plan permissions.")
        if response.status_code != 200:
            return _error(f"Finnhub returned HTTP {response.status_code}.")
        data = response.json()
        if not isinstance(data, dict) or "error" in data:
            return _error("Finnhub did not return data. Check the saved key and API plan.")
        result = {"status": "ok", "source": "Finnhub", "external_data_untrusted": True}
        if mode == "search":
            return {**result, "matches": [
                {"symbol": item["symbol"], "name": item.get("description"), "type": item.get("type")}
                for item in data["result"][:8] if item.get("symbol")
            ]}
        price, timestamp = data.get("c"), data.get("t")
        if not price or not timestamp:
            return _error("Finnhub returned no quote. Confirm the ticker and exchange coverage.")
        quote_time = datetime.fromtimestamp(timestamp, timezone.utc).isoformat(timespec="seconds")
        return {**result, "quote": {
            "symbol": query.upper(), "price": price, "as_of_utc": quote_time,
            "previous_close": data.get("pc"), "change_percent": data.get("dp"),
            "open": data.get("o"), "high": data.get("h"), "low": data.get("l"),
        }}
    except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError, OverflowError, OSError):
        return _error("Could not retrieve Finnhub data. Try again shortly.")


def check_connection():
    result = lookup({"mode": "quote", "query": "AAPL"})
    return result["status"] == "ok", result.get("message", "Finnhub connection verified.")


TOOL = {
    "name": "finnhub",
    "description": (
        "Use for explicit Finnhub requests. Search symbols by company name or get the latest available stock quote "
        "by ticker. Report Finnhub as the source and include its quote timestamp. Never assume a quote is real-time, "
        "and never request an API key in chat."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "mode": {"type": "STRING", "enum": ["quote", "search"]},
            "query": {"type": "STRING", "description": "Ticker for quote, company name for symbol search."},
        },
        "required": ["mode", "query"],
    },
    "handler": lookup,
}
