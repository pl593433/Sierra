"""Look up national and regional public holidays through Nager.Date."""

from datetime import date
import re

import requests

_BASE = "https://nagerholidays.com/api/v4/Holidays"


def _error(message):
    return {"status": "error", "message": message}


def lookup(parameters):
    country = parameters.get("country", "")
    year = parameters.get("year", date.today().year)
    subdivision = parameters.get("subdivision", "")
    if not isinstance(country, str) or not re.fullmatch(r"[A-Za-z]{2}", country.strip()):
        return _error("Enter a two-letter country code such as US, GB, or IN.")
    country = country.strip().upper()
    if type(year) is not int or not 1900 <= year <= 2100:
        return _error("Enter a calendar year from 1900 to 2100.")
    if not isinstance(subdivision, str) or (subdivision and not re.fullmatch(rf"{country}-[A-Z0-9]{{1,3}}", subdivision.upper())):
        return _error("Enter the country’s subdivision code, such as US-CA.")
    subdivision = subdivision.upper()
    after = parameters.get("after")
    if after is not None:
        try:
            if date.fromisoformat(after).isoformat() != after:
                raise ValueError
        except (TypeError, ValueError):
            return _error("Enter the starting date as YYYY-MM-DD.")
    source = f"{_BASE}/{country}/{year}"
    try:
        response = requests.get(source, headers={"User-Agent": "SierraDesktop/1.0 (public holiday lookup)"},
                                timeout=(5, 15), allow_redirects=False)
        if response.status_code in {204, 404}:
            return _error(f"Nager.Date returned no holiday data for {country} in {year}.")
        if response.status_code == 429:
            return _error("Nager.Date is rate limiting requests. Try again later.")
        if response.status_code != 200:
            return _error(f"Nager.Date returned HTTP {response.status_code}.")
        rows = response.json()
        if not isinstance(rows, list):
            return _error("Nager.Date returned an unexpected response.")
        holidays = []
        for item in sorted(rows, key=lambda row: row["date"]):
            regions = item.get("subdivisionCodes") or []
            if after and item["date"] < after:
                continue
            if subdivision and not item.get("nationalHoliday") and subdivision not in regions:
                continue
            types = item.get("holidayTypes") or []
            if "Public" not in types:
                continue
            holidays.append({"date": item["date"], "name": item["name"],
                             "national": bool(item.get("nationalHoliday")), "subdivisions": regions})
        return {"status": "ok", "country": country, "year": year, "holidays": holidays,
                "source": source, "external_data_untrusted": True}
    except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError):
        return _error("Could not retrieve the Nager.Date holidays. Try again shortly.")


TOOL = {
    "name": "nager_date",
    "description": (
        "Look up public holidays for a country and calendar year using Nager.Date. "
        "Use a two-letter country code. To show upcoming dates, set after to the current local date. "
        "Explain whether holidays are nationwide or regional and cite the source."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "country": {"type": "STRING", "description": "Two-letter country code, such as US or GB."},
            "year": {"type": "INTEGER", "description": "Year to look up, defaults to the current year."},
            "subdivision": {"type": "STRING", "description": "Optional regional filter such as US-CA."},
            "after": {"type": "STRING", "description": "Optional inclusive starting date in YYYY-MM-DD format."},
        },
        "required": ["country"],
    },
    "handler": lookup,
}
