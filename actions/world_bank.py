"""Read public country indicators from the World Bank Indicators API."""

import re

import requests

_BASE = "https://api.worldbank.org/v2"
INDICATORS = {
    "GDP (current US$)": "NY.GDP.MKTP.CD",
    "GDP growth (annual %)": "NY.GDP.MKTP.KD.ZG",
    "GDP per capita (current US$)": "NY.GDP.PCAP.CD",
    "Population, total": "SP.POP.TOTL",
    "Inflation, consumer prices (annual %)": "FP.CPI.TOTL.ZG",
    "Unemployment, total (%)": "SL.UEM.TOTL.ZS",
    "Life expectancy at birth (years)": "SP.DYN.LE00.IN",
}
_ALIASES = {name.casefold(): code for name, code in INDICATORS.items()}
_ALIASES.update({"gdp": INDICATORS["GDP (current US$)"], "population": INDICATORS["Population, total"],
                 "inflation": INDICATORS["Inflation, consumer prices (annual %)"]})


def _error(message):
    return {"status": "error", "message": message}


def lookup(parameters):
    country = parameters.get("country", "")
    indicator = parameters.get("indicator", "")
    count = parameters.get("count", 5)
    if not isinstance(country, str) or not re.fullmatch(r"[A-Za-z0-9]{2,3}", country.strip()):
        return _error("Enter a World Bank country or region code, such as IND, USA, or WLD.")
    if not isinstance(indicator, str):
        return _error("Enter a World Bank indicator code.")
    country = country.strip().upper()
    indicator = indicator.strip()
    indicator = _ALIASES.get(indicator.casefold(), indicator.upper())
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9._-]{1,79}", indicator):
        return _error("Enter an indicator code, such as NY.GDP.MKTP.CD for GDP.")
    if type(count) is not int or not 1 <= count <= 50:
        return _error("Choose between 1 and 50 observations.")

    start = parameters.get("start_year")
    end = parameters.get("end_year")
    params = {"format": "json", "source": 2, "per_page": count}
    if start is None and end is None:
        params["mrnev"] = count
    else:
        if start is None:
            start = end
        if end is None:
            end = start
        if (type(start) is not int or type(end) is not int
                or not 1900 <= start <= end <= 2100):
            return _error("Enter a valid year or year range, with the start before the end.")
        params["date"] = f"{start}:{end}"
    try:
        response = requests.get(f"{_BASE}/country/{country}/indicator/{indicator}",
                                params=params, timeout=(5, 15), allow_redirects=False)
        if response.status_code != 200:
            return _error(f"World Bank returned HTTP {response.status_code}.")
        data = response.json()
        if not isinstance(data, list) or len(data) < 2:
            return _error("World Bank could not find that country or indicator. Check the codes.")
        records = data[1] or []
        if not records:
            return _error("World Bank returned no observations for that country, indicator, and period.")
        first = records[0]
        return {
            "status": "ok", "source": "World Bank, World Development Indicators",
            "country": first["country"]["value"], "country_code": country,
            "indicator": first["indicator"]["value"], "indicator_code": indicator,
            "source_url": f"https://data.worldbank.org/indicator/{indicator}?locations={country}",
            "observations": [{"year": item["date"], "value": item["value"], "unit": item.get("unit") or None}
                             for item in records if item["value"] is not None],
            "external_data_untrusted": True,
        }
    except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError):
        return _error("Could not retrieve World Bank data. Try again shortly.")


TOOL = {
    "name": "world_bank",
    "description": (
        "Get World Bank World Development Indicators by country or region code and indicator code. "
        "For GDP use NY.GDP.MKTP.CD, population SP.POP.TOTL, inflation FP.CPI.TOTL.ZG, "
        "and GDP growth NY.GDP.MKTP.KD.ZG. Report years, units, and the indicator link."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "country": {"type": "STRING", "description": "World Bank country or region code such as IND, USA or WLD."},
            "indicator": {"type": "STRING", "description": "World Bank indicator code."},
            "count": {"type": "INTEGER", "description": "Maximum observations. Defaults to 5, newest first."},
            "start_year": {"type": "INTEGER", "description": "Optional first year. Use alone for a single year."},
            "end_year": {"type": "INTEGER", "description": "Optional last year."},
        },
        "required": ["country", "indicator"],
    },
    "handler": lookup,
}
