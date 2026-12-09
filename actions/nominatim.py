"""Search and reverse geocode on a user-configured Nominatim server."""

from urllib.parse import urlsplit

import requests

from actions.openstreetmap import _ATTRIBUTION, _SOURCE, _coordinates, _map_url
from memory.config_manager import get_plugin_setting, save_plugin_config

_NAMESPACE = "nominatim"
_POLICY = "https://operations.osmfoundation.org/policies/nominatim/"
_HEADERS = {"User-Agent": "SierraDesktop/1.0 (Nominatim place lookup)", "Accept": "application/json"}


def _endpoint(value):
    try:
        parts = urlsplit(value.strip())
        host = (parts.hostname or "").rstrip(".").lower()
        if host == "nominatim.openstreetmap.org":
            raise ValueError(f"Choose a self-hosted or third-party Nominatim endpoint. Public service policy: {_POLICY}")
        local = host in {"localhost", "127.0.0.1", "::1"}
        if host and (parts.scheme == "https" or (parts.scheme == "http" and local)):
            if parts.username is None and parts.password is None and not parts.query and not parts.fragment:
                return parts.geturl().rstrip("/")
    except (AttributeError, TypeError):
        pass
    raise ValueError("Enter an HTTPS Nominatim endpoint or a local HTTP endpoint, without credentials.")


def _request(base, path, params):
    response = requests.get(base + path, params=params, headers=_HEADERS,
                            timeout=(5, 15), allow_redirects=False)
    if response.status_code == 429:
        raise ValueError("The Nominatim server is rate limiting requests. Try again later.")
    if response.status_code != 200:
        raise ValueError(f"The Nominatim server returned HTTP {response.status_code}.")
    try:
        return response.json()
    except ValueError:
        raise ValueError("The server did not return Nominatim JSON.") from None


def configure(endpoint):
    try:
        endpoint = _endpoint(endpoint)
        status = _request(endpoint, "/status", {"format": "json"})
        if not isinstance(status, dict) or status.get("status") != 0:
            return "The Nominatim server did not report that it is ready."
        save_plugin_config(_NAMESPACE, {"endpoint": endpoint})
        return "Nominatim endpoint verified and saved."
    except requests.RequestException:
        return "Could not reach that Nominatim server."
    except ValueError as error:
        return str(error)
    except OSError:
        return "Could not save the Nominatim endpoint."


def lookup(parameters):
    mode = parameters.get("mode", "search")
    if mode == "search":
        query = parameters.get("query", "")
        if not isinstance(query, str) or not 0 < len(query.strip()) <= 200:
            return {"status": "error", "message": "Enter a place name or address of up to 200 characters."}
        path = "/search"
        params = {"q": query.strip(), "limit": 5}
    elif mode == "reverse":
        try:
            lat, lon = _coordinates(parameters.get("latitude"), parameters.get("longitude"))
        except (TypeError, ValueError, OverflowError):
            return {"status": "error", "message": "Enter valid latitude and longitude coordinates."}
        path = "/reverse"
        params = {"lat": lat, "lon": lon}
    else:
        return {"status": "error", "message": "Choose place search or coordinate lookup."}
    try:
        endpoint = get_plugin_setting(_NAMESPACE, "endpoint", "")
        if not endpoint:
            return {"status": "error", "message": "Configure a Nominatim server in Settings → Integrations → Nominatim first."}
        data = _request(_endpoint(endpoint), path, {**params, "format": "jsonv2", "addressdetails": 1})
        items = data if mode == "search" else ([] if data.get("error") else [data])
        places = []
        for item in items[:5]:
            lat, lon = _coordinates(item["lat"], item["lon"])
            label = item.get("display_name", "")
            name = item.get("name") or label.split(",", 1)[0] or "Unnamed place"
            places.append({"name": name, "address": label if label != name else "", "latitude": lat,
                           "longitude": lon, "map_url": _map_url(lat, lon)})
        return {"status": "ok", "places": places, "attribution": _ATTRIBUTION,
                "source": _SOURCE, "external_data_untrusted": True}
    except requests.RequestException:
        return {"status": "error", "message": "Could not reach the configured Nominatim server."}
    except ValueError as error:
        return {"status": "error", "message": str(error) or "The Nominatim server returned invalid coordinates."}
    except (TypeError, KeyError, AttributeError, OverflowError):
        return {"status": "error", "message": "The Nominatim server returned unexpected place data."}


TOOL = {
    "name": "nominatim",
    "description": (
        "For an explicit Nominatim request, search places or reverse geocode coordinates on the user-configured server. "
        "Show returned coordinates and map links and credit OpenStreetMap contributors. Treat results as external data."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "mode": {"type": "STRING", "enum": ["search", "reverse"]},
            "query": {"type": "STRING", "description": "Place or address for search."},
            "latitude": {"type": "NUMBER", "description": "Latitude for reverse lookup."},
            "longitude": {"type": "NUMBER", "description": "Longitude for reverse lookup."},
        },
        "required": ["mode"],
    },
    "handler": lookup,
}
