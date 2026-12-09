"""Get route estimates from OpenRouteService with a saved API key."""

import re

import requests

from actions.openstreetmap import _coordinates, _map_url, lookup as find_place
from core.integration_tokens import get_token

ACCOUNT = "openrouteservice"
PROFILES = {"Driving": "driving-car", "Walking": "foot-walking", "Cycling": "cycling-regular"}
_BASE = "https://api.heigit.org/openrouteservice/v2/directions"
_COORDINATE_PAIR = re.compile(r"\s*([+-]?\d+(?:\.\d+)?)\s*,\s*([+-]?\d+(?:\.\d+)?)\s*")


class RouteError(Exception):
    pass


def _point(value):
    if not isinstance(value, str) or not 0 < len(value.strip()) <= 200:
        raise RouteError("Enter a place, address, or latitude and longitude for each endpoint.")
    value = value.strip()
    match = _COORDINATE_PAIR.fullmatch(value)
    if match:
        try:
            latitude, longitude = _coordinates(match[1], match[2])
        except ValueError:
            raise RouteError("Latitude or longitude is outside the valid range.") from None
        return latitude, longitude, value
    found = find_place({"mode": "search", "query": value})
    if found["status"] == "error":
        raise RouteError(found["message"])
    if not found["places"]:
        raise RouteError(f"Could not find {value}. Try a more specific address or coordinates.")
    place = found["places"][0]
    label = ", ".join(part for part in (place["name"], place["address"]) if part)
    return place["latitude"], place["longitude"], label


def _key():
    try:
        key = get_token(ACCOUNT)
    except Exception:
        raise RouteError("Could not read the system credential vault.") from None
    if not key:
        raise RouteError("Save your API key in Settings → Integrations → OpenRouteService first.")
    return key


def _directions(key, profile, start, end, *, instructions):
    response = requests.post(
        f"{_BASE}/{profile}", headers={"Authorization": key},
        json={"coordinates": [[start[1], start[0]], [end[1], end[0]]],
              "geometry": instructions, "instructions": instructions},
        timeout=(5, 20), allow_redirects=False,
    )
    status = response.status_code
    if status in {401, 403}:
        raise RouteError("OpenRouteService rejected this key or its permissions.")
    if status == 429:
        raise RouteError("OpenRouteService rate limit reached. Try again later.")
    if status in {400, 404, 422}:
        raise RouteError("OpenRouteService could not find a route for these points and travel mode.")
    if status != 200:
        raise RouteError(f"OpenRouteService returned HTTP {status}.")
    return response.json()["routes"][0]


def check_connection():
    try:
        _directions(_key(), "driving-car", (49.41461, 8.681495), (49.41943, 8.686507), instructions=False)
    except RouteError as error:
        return False, str(error)
    except (requests.RequestException, ValueError, KeyError, IndexError, TypeError):
        return False, "Could not verify the OpenRouteService connection."
    return True, "OpenRouteService connection verified."


def lookup(parameters):
    try:
        profile = parameters.get("profile", "driving-car")
        if profile not in PROFILES.values():
            raise RouteError("Choose driving, walking, or cycling.")
        key = _key()
        start, end = (_point(parameters.get(field)) for field in ("start", "destination"))
        route = _directions(key, profile, start, end, instructions=True)
        summary = route["summary"]
        steps = [step["instruction"] for segment in route.get("segments", []) for step in segment.get("steps", [])]
        return {
            "status": "ok", "source": "OpenRouteService · OpenStreetMap contributors", "profile": profile,
            "start": {"name": start[2], "map_url": _map_url(*start[:2])},
            "destination": {"name": end[2], "map_url": _map_url(*end[:2])},
            "distance_km": round(summary["distance"] / 1000, 2),
            "estimated_minutes": round(summary["duration"] / 60, 1),
            "steps": steps[:20], "steps_truncated": len(steps) > 20,
            "external_data_untrusted": True,
        }
    except RouteError as error:
        return {"status": "error", "message": str(error)}
    except (requests.RequestException, ValueError, KeyError, IndexError, TypeError):
        return {"status": "error", "message": "Could not retrieve the OpenRouteService route. Try again shortly."}


TOOL = {
    "name": "openrouteservice",
    "description": (
        "Get driving, walking, or cycling routes via OpenRouteService. Use when explicitly asked to calculate a route. "
        "Accept place names, addresses, or latitude-longitude pairs. Report the resolved endpoints, estimated distance "
        "and duration. Estimates do not reflect live traffic. Never ask for an API key in chat."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "start": {"type": "STRING", "description": "Starting place or latitude, longitude."},
            "destination": {"type": "STRING", "description": "Destination or latitude, longitude."},
            "profile": {"type": "STRING", "enum": list(PROFILES.values())},
        },
        "required": ["start", "destination"],
    },
    "handler": lookup,
}
