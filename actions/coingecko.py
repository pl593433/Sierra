"""Look up cryptocurrency prices and coin IDs using a saved CoinGecko Demo key."""

from datetime import datetime, timezone
import re

import requests

from core.integration_tokens import get_token

ACCOUNT = "coingecko"
_BASE = "https://api.coingecko.com/api/v3"


def _error(message):
    return {"status": "error", "message": message}


def lookup(parameters):
    mode = parameters.get("mode", "quote")
    query = parameters.get("query", "")
    currency = parameters.get("currency", "usd")
    if not isinstance(query, str) or not 0 < len(query.strip()) <= 100:
        return _error("Enter a crypto coin name, symbol, or CoinGecko coin ID.")
    query = query.strip().lower()
    if mode == "quote":
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,99}", query):
            return _error("Enter a CoinGecko coin ID such as bitcoin. Use coin search to find it.")
        if not isinstance(currency, str) or not re.fullmatch(r"[a-zA-Z]{2,8}", currency):
            return _error("Enter a currency code such as USD or INR.")
        currency = currency.lower()
        path = "/simple/price"
        params = {"ids": query, "vs_currencies": currency, "include_24hr_change": "true",
                  "include_last_updated_at": "true"}
    elif mode == "search":
        path, params = "/search", {"query": query}
    else:
        return _error("Choose quote or coin search.")
    try:
        key = get_token(ACCOUNT)
    except Exception:
        return _error("Could not read the system credential vault.")
    if not key:
        return _error("Save your CoinGecko Demo API key in Settings → Integrations → CoinGecko first.")

    try:
        response = requests.get(_BASE + path, params=params, headers={"x-cg-demo-api-key": key},
                                timeout=(5, 15), allow_redirects=False)
        if response.status_code == 429:
            return _error("CoinGecko rate limit reached. Try again later.")
        if response.status_code in {401, 403}:
            return _error("CoinGecko denied access. Check whether the saved key is a valid Demo API key.")
        if response.status_code != 200:
            return _error(f"CoinGecko returned HTTP {response.status_code}.")
        data = response.json()
        result = {"status": "ok", "source": "CoinGecko", "external_data_untrusted": True}
        if mode == "search":
            return {**result, "matches": [
                {"id": item["id"], "name": item.get("name"), "symbol": item.get("symbol"),
                 "market_cap_rank": item.get("market_cap_rank")}
                for item in data["coins"][:8] if item.get("id")
            ]}
        coin = data.get(query, {})
        if coin.get(currency) is None:
            return _error("CoinGecko returned no price. Check the coin ID and currency.")
        timestamp = coin.get("last_updated_at")
        updated = datetime.fromtimestamp(timestamp, timezone.utc).isoformat(timespec="seconds") if timestamp else None
        return {**result, "quote": {
            "symbol": query, "price": coin[currency], "currency": currency.upper(), "as_of_utc": updated,
            "change_24h_percent": coin.get(f"{currency}_24h_change"),
            "url": f"https://www.coingecko.com/en/coins/{query}",
        }}
    except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError, OverflowError, OSError):
        return _error("Could not retrieve CoinGecko data. Try again shortly.")


def check_connection():
    result = lookup({"mode": "quote", "query": "bitcoin"})
    return result["status"] == "ok", result.get("message", "CoinGecko connection verified.")


TOOL = {
    "name": "coingecko",
    "description": (
        "Use for explicit CoinGecko requests. Search for coins by name or symbol and use the chosen CoinGecko ID "
        "for price lookup. Include the quote currency, timestamp, and source. Never ask for an API key in chat."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "mode": {"type": "STRING", "enum": ["quote", "search"]},
            "query": {"type": "STRING", "description": "CoinGecko coin ID for quote, name or symbol for search."},
            "currency": {"type": "STRING", "description": "Quote currency such as USD or INR. Defaults to USD."},
        },
        "required": ["mode", "query"],
    },
    "handler": lookup,
}
