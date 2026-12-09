"""Look up places and coordinates in OpenStreetMap data via Photon."""

import math
from urllib.parse import urlencode

import requests

_BASE = "https://photon.komoot.io"
_ATTRIBUTION = "© OpenStreetMap contributors"
_SOURCE = "https://www.openstreetmap.org/copyright"


def _error(message):
    return {"status": "error", "message": message}


def _coordinates(latitude, longitude):
    if isinstance(latitude, bool) or isinstance(longitude, bool):
        raise ValueError
    latitude, longitude = float(latitude), float(longitude)
    if not (math.isfinite(latitude) and math.isfinite(longitude)
            and -90 <= latitude <= 90 and -180 <= longitude <= 180):
        raise ValueError
    return round(latitude, 6), round(longitude, 6)


def _map_url(latitude, longitude):
    marker = urlencode({"mlat": latitude, "mlon": longitude})
    return f"https://www.openstreetmap.org/?{marker}#map=16/{latitude}/{longitude}"


def lookup(parameters):
    mode = parameters.get("mode", "search")
    if mode == "search":
        query = parameters.get("query", "")
        if not isinstance(query, str) or not 0 < len(query.strip()) <= 200:
            return _error("Enter a place name or address of up to 200 characters.")
        path, params = "/api/", {"q": query.strip(), "limit": 5}
    elif mode == "reverse":
        try:
            latitude, longitude = _coordinates(parameters.get("latitude"), parameters.get("longitude"))
        except (TypeError, ValueError, OverflowError):
            return _error("Enter valid latitude and longitude coordinates.")
        path, params = "/reverse", {"lat": latitude, "lon": longitude, "limit": 3}
    else:
        return _error("Choose place search or coordinate lookup.")

    try:
        response = requests.get(
            _BASE + path, params=params, timeout=(5, 15), allow_redirects=False,
            headers={"User-Agent": "SierraDesktop/1.0 (OpenStreetMap place lookup)", "Accept-Language": "en"},
        )
        if response.status_code == 429:
            return _error("The OpenStreetMap geocoder is rate limiting requests. Try again later.")
        if response.status_code != 200:
            return _error(f"The OpenStreetMap geocoder returned HTTP {response.status_code}.")
        places = []
        for feature in response.json()["features"][:5]:
            geometry = feature.get("geometry", {})
            if geometry.get("type") != "Point":
                continue
            lon, lat = geometry["coordinates"][:2]
            lat, lon = _coordinates(lat, lon)
            info = feature["properties"]
            street_address = " ".join(part for part in (info.get("housenumber"), info.get("street")) if part)
            name = info.get("name") or street_address or info.get("city") or "Unnamed place"
            parts = dict.fromkeys(part for part in (
                street_address, info.get("district"), info.get("city"), info.get("state"),
                info.get("postcode"), info.get("country"),
            ) if part and part != name)
            places.append({"name": name, "address": ", ".join(parts), "latitude": lat, "longitude": lon,
                           "map_url": _map_url(lat, lon)})
        return {"status": "ok", "places": places, "attribution": _ATTRIBUTION,
                "source": _SOURCE, "external_data_untrusted": True}
    except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError, OverflowError):
        return _error("Could not retrieve OpenStreetMap results. Try again shortly.")


TOOL = {
    "name": "openstreetmap",
    "description": (
        "Use OpenStreetMap data to search for a named place or address, or look up a place from latitude and longitude. "
        "Show the exact returned coordinates and map link. List options when ambiguous and credit OpenStreetMap contributors."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "mode": {"type": "STRING", "enum": ["search", "reverse"]},
            "query": {"type": "STRING", "description": "Place name or address for search."},
            "latitude": {"type": "NUMBER", "description": "Latitude for reverse lookup."},
            "longitude": {"type": "NUMBER", "description": "Longitude for reverse lookup."},
        },
        "required": ["mode"],
    },
    "handler": lookup,
}
