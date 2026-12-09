"""Read NASA's public astronomy and image catalog APIs."""

from datetime import date
from urllib.parse import quote, urlsplit

from bs4 import BeautifulSoup
import requests

from core.integration_tokens import get_token

ACCOUNT = "nasa"
_APOD = "https://science.nasa.gov/wp-json/wp/v2/apod-basic"
_IMAGE_SEARCH = "https://images-api.nasa.gov/search"
_NEO_FEED = "https://api.nasa.gov/neo/rest/v1/feed"
_HEADERS = {"User-Agent": "SierraDesktop/1.0 (NASA catalog lookup)", "Accept": "application/json"}


class NasaError(Exception):
    pass


def _get(url, **params):
    response = requests.get(url, params=params, headers=_HEADERS, timeout=(5, 15), allow_redirects=False)
    if response.status_code == 404:
        raise NasaError("NASA did not find an entry for that request.")
    if response.status_code in {401, 403}:
        raise NasaError("NASA denied access. Check the saved API key and its access.")
    if response.status_code == 429:
        raise NasaError("NASA is rate limiting requests. Try again later.")
    if response.status_code != 200:
        raise NasaError(f"NASA returned HTTP {response.status_code}.")
    return response.json()


def _plain(value, maximum):
    if not isinstance(value, str):
        return ""
    return " ".join(BeautifulSoup(value, "html.parser").get_text(" ", strip=True).split())[:maximum]


def _https(value):
    if isinstance(value, str):
        parsed = urlsplit(value)
        if parsed.scheme == "https" and parsed.hostname and not parsed.username and not parsed.password:
            return value
    return None


def _near_earth_objects(parameters):
    start = parameters.get("date") or date.today().isoformat()
    end = parameters.get("end_date") or start
    try:
        first, last = date.fromisoformat(start), date.fromisoformat(end)
        if first.isoformat() != start or last.isoformat() != end or not 0 <= (last - first).days <= 6:
            raise ValueError
    except (ValueError, TypeError):
        raise NasaError("Use YYYY-MM-DD dates and a range of up to seven calendar days.") from None
    try:
        key = get_token(ACCOUNT)
    except Exception:
        raise NasaError("Could not read the system credential vault.") from None
    if not key:
        raise NasaError("Save your key in Settings → Integrations → NASA → Configure API key first.")

    data = _get(_NEO_FEED, start_date=start, end_date=end, api_key=key)
    approaches = []
    for objects in data["near_earth_objects"].values():
        for item in objects:
            for approach in item.get("close_approach_data", []):
                day = approach.get("close_approach_date", "")
                if start <= day <= end and approach.get("orbiting_body") == "Earth":
                    approaches.append({
                        "name": item["name"], "approach_date": day,
                        "miss_distance_km": round(float(approach["miss_distance"]["kilometers"])),
                        "url": _https(item.get("nasa_jpl_url")),
                    })
    approaches.sort(key=lambda item: item["miss_distance_km"])
    return {"status": "ok", "source": "NASA NeoWs", "source_url": "https://api.nasa.gov/#NeoWS",
            "start_date": start, "end_date": end, "total_approaches": len(approaches),
            "objects": approaches[:10], "external_data_untrusted": True}


def check_connection():
    result = lookup({"mode": "asteroids", "date": "2024-01-01"})
    return result["status"] == "ok", result.get("message", "NASA API key verified with NeoWs.")


def lookup(parameters):
    mode = parameters.get("mode", "apod")
    try:
        if mode == "asteroids":
            return _near_earth_objects(parameters)
        if mode == "apod":
            requested = parameters.get("date") or ""
            if requested:
                try:
                    day = date.fromisoformat(requested)
                    if day.isoformat() != requested or day < date(1995, 6, 16) or day > date.today():
                        raise ValueError
                except (TypeError, ValueError):
                    raise NasaError("Enter a published APOD date in YYYY-MM-DD format, starting from 1995-06-16.") from None
                item = _get(f"{_APOD}/{day:%y%m%d}")
                if item.get("date") != requested:
                    raise NasaError("NASA did not return an APOD entry for that exact date.")
            else:
                entries = _get(_APOD, per_page=1)
                if not entries:
                    raise NasaError("NASA did not return a recent APOD entry.")
                item = entries[0]
            return {
                "status": "ok", "source": "NASA Astronomy Picture of the Day",
                "item": {"title": _plain(item["title"], 250), "date": item["date"],
                         "explanation": _plain(item.get("explanation"), 1800),
                         "credit": _plain(item.get("credit") or item.get("copyright"), 500),
                         "media_type": item.get("media_type"),
                         "url": _https(item.get("permalink") or item.get("url")),
                         "image_url": _https(item.get("hdurl"))},
                "external_data_untrusted": True,
            }
        if mode == "images":
            query = parameters.get("query", "")
            if not isinstance(query, str) or not 0 < len(query.strip()) <= 200:
                raise NasaError("Enter a NASA image keyword or mission name.")
            data = _get(_IMAGE_SEARCH, q=query.strip(), media_type="image", page_size=6)
            images = []
            for item in data["collection"]["items"][:6]:
                metadata = item.get("data") or []
                if not metadata or not metadata[0].get("nasa_id"):
                    continue
                image = metadata[0]
                images.append({
                    "title": _plain(image.get("title"), 250),
                    "description": _plain(image.get("description"), 550),
                    "date": (image.get("date_created") or "")[:10],
                    "url": f"https://images.nasa.gov/details/{quote(image['nasa_id'], safe='')}",
                })
            return {"status": "ok", "source": "NASA Image and Video Library", "images": images, "external_data_untrusted": True}
        raise NasaError("Choose Astronomy Picture of the Day, image search, or near-Earth objects.")
    except NasaError as error:
        return {"status": "error", "message": str(error)}
    except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError, IndexError):
        return {"status": "error", "message": "Could not retrieve NASA data. Try again shortly."}


TOOL = {
    "name": "nasa",
    "description": (
        "Get NASA Astronomy Picture of the Day or search the NASA image catalog. Use asteroids mode for NASA NeoWs "
        "Earth approach dates and miss distances. It uses the saved NASA key. Report dates and cite NASA links."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "mode": {"type": "STRING", "enum": ["apod", "images", "asteroids"]},
            "date": {"type": "STRING", "description": "APOD date or first Earth approach date, YYYY-MM-DD."},
            "end_date": {"type": "STRING", "description": "Optional last approach date for asteroids mode, up to six days after date."},
            "query": {"type": "STRING", "description": "Image search keyword or mission name."},
        },
        "required": ["mode"],
    },
    "handler": lookup,
}
