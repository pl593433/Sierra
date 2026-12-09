"""Current conditions and daily forecasts from the public Open-Meteo APIs."""

import re

import requests

_GEOCODING = "https://geocoding-api.open-meteo.com/v1/search"
_FORECAST = "https://api.open-meteo.com/v1/forecast"
_CODES = {
    0: "Clear sky", 1: "Mostly clear", 2: "Partly cloudy", 3: "Overcast",
    45: "Fog", 48: "Depositing rime fog",
    51: "Light drizzle", 53: "Drizzle", 55: "Heavy drizzle",
    56: "Light freezing drizzle", 57: "Heavy freezing drizzle",
    61: "Light rain", 63: "Rain", 65: "Heavy rain", 66: "Light freezing rain", 67: "Heavy freezing rain",
    71: "Light snow", 73: "Snow", 75: "Heavy snow", 77: "Snow grains",
    80: "Light showers", 81: "Showers", 82: "Heavy showers", 85: "Snow showers", 86: "Heavy snow showers",
    95: "Thunderstorm", 96: "Thunderstorm with hail", 99: "Thunderstorm with heavy hail",
}
_MISSING = "Unavailable"


def _data(url, params):
    response = requests.get(url, params=params, timeout=(5, 15), allow_redirects=False)
    if response.status_code == 429:
        raise ValueError("Open-Meteo rate limit reached. Try again later.")
    if response.status_code != 200:
        raise ValueError(f"Open-Meteo returned HTTP {response.status_code}.")
    result = response.json()
    if not isinstance(result, dict) or result.get("error"):
        raise ValueError("Open-Meteo could not process the weather request.")
    return result


def _units(value, unit):
    return f"{value}{unit}" if value is not None else _MISSING


def weather_action(parameters, player=None, session_memory=None):
    city = parameters.get("city", "")
    country = parameters.get("country_code", "")
    days = parameters.get("days", 3)
    when = parameters.get("time", "")
    if not isinstance(city, str) or not 0 < len(city.strip()) <= 120:
        return "Enter a city to get the Open-Meteo forecast."
    city = city.strip()
    if not country and "," in city:
        name, _, suffix = city.rpartition(",")
        if re.fullmatch(r"[A-Za-z]{2}", suffix.strip()):
            city, country = name.strip(), suffix.strip()
    if not isinstance(country, str) or (country and not re.fullmatch(r"[A-Za-z]{2}", country)):
        return "Use a two-letter country code such as IN for India."
    if type(days) is not int or not 1 <= days <= 7:
        return "Choose a forecast length of 1–7 days."
    tomorrow_only = isinstance(when, str) and when.strip().casefold() == "tomorrow"
    if tomorrow_only:
        days = max(2, days)

    try:
        location_params = {"name": city, "count": 5, "language": "en"}
        if country:
            location_params["countryCode"] = country.upper()
        locations = _data(_GEOCODING, location_params).get("results", [])
        if not locations:
            return f"Open-Meteo could not find {city}. Try the city name with a two-letter country code."
        location = locations[0]
        weather = _data(_FORECAST, {
            "latitude": location["latitude"], "longitude": location["longitude"], "timezone": "auto",
            "forecast_days": days,
            "current": "temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m",
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max",
        })
        names = dict.fromkeys(part for part in (location.get("name"), location.get("admin1"), location.get("country")) if part)
        lines = [f"Open-Meteo forecast for {', '.join(names)} · {weather.get('timezone') or 'local time'}"]
        current = weather["current"]
        if not tomorrow_only:
            lines.append(
                f"Current ({current.get('time', _MISSING)}): "
                f"{_CODES.get(current.get('weather_code'), 'Conditions unavailable')}, "
                f"{_units(current.get('temperature_2m'), '°C')} "
                f"(feels like {_units(current.get('apparent_temperature'), '°C')}), "
                f"humidity {_units(current.get('relative_humidity_2m'), '%')}, "
                f"wind {_units(current.get('wind_speed_10m'), ' km/h')}."
            )
        daily = weather["daily"]
        for index, day in enumerate(daily["time"]):
            if tomorrow_only and index != 1:
                continue
            lines.append(
                f"{day}: {_CODES.get(daily['weather_code'][index], 'Conditions unavailable')}, "
                f"low {_units(daily['temperature_2m_min'][index], '°C')}, "
                f"high {_units(daily['temperature_2m_max'][index], '°C')}, "
                f"precipitation chance up to {_units(daily['precipitation_probability_max'][index], '%')}."
            )
        lines.append("Source: https://open-meteo.com/")
        return "\n".join(lines)
    except (requests.RequestException, requests.exceptions.JSONDecodeError):
        return "Could not retrieve the Open-Meteo forecast. Try again shortly."
    except ValueError as error:
        return str(error)
    except (KeyError, TypeError, IndexError, AttributeError):
        return "Open-Meteo returned incomplete forecast data."


TOOL = {
    "name": "weather_report",
    "description": (
        "Get current weather and a 1–7 day local forecast from Open-Meteo without opening a browser. "
        "Use for weather and Open-Meteo requests. Include the forecast dates and resolved location."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "city": {"type": "STRING", "description": "City name, such as Mumbai."},
            "country_code": {"type": "STRING", "description": "Optional two-letter country code to resolve city names."},
            "days": {"type": "INTEGER", "description": "Number of forecast days, 1–7. Defaults to 3."},
            "time": {"type": "STRING", "description": "Set to tomorrow to report only tomorrow."},
        },
        "required": ["city"],
    },
    "handler": weather_action,
}
