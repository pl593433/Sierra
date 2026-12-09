"""Currency conversion using Frankfurter's public reference exchange rates."""

from datetime import date
from decimal import Decimal, InvalidOperation
import re

import requests

_BASE = "https://api.frankfurter.dev/v2"
_SOURCE = "https://frankfurter.dev/"


def _error(message):
    return {"status": "error", "message": message}


def convert(parameters):
    base = parameters.get("base", "")
    quote = parameters.get("quote", "")
    requested_date = parameters.get("date")
    if any(not isinstance(code, str) or not re.fullmatch(r"[A-Za-z]{3}", code.strip())
           for code in (base, quote)):
        return _error("Enter two three-letter currency codes, such as USD and INR.")
    base, quote = base.strip().upper(), quote.strip().upper()
    try:
        amount = Decimal(str(parameters.get("amount", 1)))
        if not amount.is_finite() or not 0 <= amount <= 10**15 or amount.as_tuple().exponent < -12:
            return _error("Enter a non-negative amount with up to 12 decimal places.")
        if requested_date is not None and date.fromisoformat(requested_date).isoformat() != requested_date:
            return _error("Enter the date as YYYY-MM-DD.")
    except (InvalidOperation, ValueError, TypeError):
        return _error("Enter a valid amount and, if needed, a date in YYYY-MM-DD format.")

    if base == quote:
        return {"status": "ok", "base": base, "quote": quote, "amount": format(amount, "f"),
                "rate": "1", "converted": format(amount, "f"), "rate_date": None, "source": _SOURCE}

    try:
        response = requests.get(f"{_BASE}/rate/{base}/{quote}",
                                params={"date": requested_date} if requested_date else None,
                                timeout=(5, 15), allow_redirects=False)
        if response.status_code in {400, 404, 422}:
            return _error("Frankfurter has no rate for this currency pair or date.")
        if response.status_code == 429:
            return _error("Frankfurter is rate limiting requests. Try again later.")
        if response.status_code != 200:
            return _error(f"Frankfurter returned HTTP {response.status_code}.")
        data = response.json(parse_float=Decimal)
        rate = Decimal(str(data["rate"]))
        if not rate.is_finite() or rate <= 0:
            return _error("Frankfurter returned an invalid exchange rate.")
        return {"status": "ok", "base": base, "quote": quote, "amount": format(amount, "f"),
                "rate": format(rate, "f"), "converted": format(amount * rate, "f"), "rate_date": data["date"],
                "requested_date": requested_date, "source": _SOURCE}
    except (requests.RequestException, KeyError, TypeError, ValueError, InvalidOperation):
        return _error("Could not retrieve Frankfurter rates. Try again shortly.")


TOOL = {
    "name": "frankfurter",
    "description": (
        "Convert currencies or get a reference exchange rate from Frankfurter. "
        "Use for explicit Frankfurter requests. Report the actual rate date returned by the service. "
        "These are reference rates, so an exchange provider's quote may differ."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "base": {"type": "STRING", "description": "Source currency code, such as USD."},
            "quote": {"type": "STRING", "description": "Target currency code, such as INR."},
            "amount": {"type": "NUMBER", "description": "Amount in the source currency. Defaults to 1."},
            "date": {"type": "STRING", "description": "Optional historical date in YYYY-MM-DD."},
        },
        "required": ["base", "quote"],
    },
    "handler": convert,
}
