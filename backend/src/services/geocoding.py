"""Turn a typed place name into coordinates.

A browser that refuses to share a location must not be the end of the clinic
finder: the user can type a town or area instead.

Nominatim, the free OpenStreetMap geocoder, answers first, with the descriptive
User-Agent its usage policy asks for and a cached result per query. Photon, the
other free OSM geocoder, is the fallback: one public geocoder refusing a
datacentre address (Nominatim is known to do that) must not take typed places
away with it. Both are keyless, so no key is needed for this path.
"""

import json
import logging
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Dict, Optional

logger = logging.getLogger("dermassist.geocoding")

NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
PHOTON_URL = "https://photon.komoot.io/api/"
USER_AGENT = "DermAssistAI/3.0 (https://github.com/ashhal-kaleem/ai-derm-assistant)"
TIMEOUT_SECONDS = 8.0
_CACHE: Dict[str, Optional[dict]] = {}
_CACHE_MAX = 200


class GeocodeError(RuntimeError):
    """The geocoder could not answer; distinct from 'no such place'."""

# A typed place is often ambiguous, and the geocoder's first hit is not
# always the place meant: "Lahore" resolves to a village in Virginia and
# "Delhi" to a town in Iowa, ahead of the Pakistani and Indian cities.
# Candidates are therefore fetched in a small list and re-ranked: an explicit
# country in the query ("Delhi, India") filters the list, and among exact
# name matches the far more popular place wins. The label carries the
# country so the page can show which Lahore it found.
_COUNTRY_HINTS = {
    "pakistan": "pk", "india": "in", "usa": "us", "united states": "us",
    "uk": "gb", "united kingdom": "gb", "uae": "ae",
    "united arab emirates": "ae", "canada": "ca", "australia": "au",
    "bangladesh": "bd", "nepal": "np", "sri lanka": "lk",
}


def _country_hint(text: str) -> Optional[str]:
    if "," not in text:
        return None
    return _COUNTRY_HINTS.get(text.rsplit(",", 1)[1].strip().lower())


def _base_name(text: str) -> str:
    return text.split(",", 1)[0].strip().lower()


def _pick(candidates, text):
    """candidates: list of dicts with name, country_code, popularity,
    importance. Returns the chosen candidate dict."""
    hint = _country_hint(text)
    pool = candidates
    if hint:
        matching = [c for c in candidates if c.get("country_code") == hint]
        if matching:
            pool = matching
    base = _base_name(text)
    exact = [c for c in pool
             if base in {(c.get("name") or "").strip().lower(),
                         (c.get("alt_name") or "").strip().lower()}]
    if exact:
        best = max(exact, key=lambda c: (c.get("popularity") or 0, c.get("importance") or 0))
        first = pool[0]
        # Only override the geocoder's own order when the exact match is
        # plainly the bigger place, so area searches keep their first hit.
        if first in exact or (best.get("popularity") or 0) >= (first.get("popularity") or 0) + 1:
            return best
    return pool[0]


def _fetch_json(request: urllib.request.Request):
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise GeocodeError(f"geocoder returned HTTP {exc.code}") from exc
    except Exception as exc:  # noqa: BLE001 - any network failure means "cannot answer"
        raise GeocodeError(f"geocoder request failed: {exc}") from exc


def _geocode_photon(text: str) -> Optional[dict]:
    """Photon: a free OSM geocoder, used when Nominatim cannot answer."""
    params = urllib.parse.urlencode({"q": text, "limit": 10, "lang": "en"})
    request = urllib.request.Request(
        PHOTON_URL + "?" + params,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    )
    payload = _fetch_json(request)
    features = payload.get("features") if isinstance(payload, dict) else None
    if not isinstance(features, list):
        raise GeocodeError("geocoder returned an unexpected payload")
    if not features:
        return None
    candidates = []
    for feature in features:
        props = feature.get("properties") or {}
        coords = ((feature.get("geometry") or {}).get("coordinates")) or []
        if len(coords) < 2:
            continue
        candidates.append({
            "props": props,
            "coords": coords,
            "name": props.get("name") or props.get("city"),
            "country_code": (props.get("countrycode") or "").lower() or None,
            # Photon carries no popularity; a place beats a street, a city beats
            # a house number, so the type is the size signal.
            "popularity": 2 if props.get("type") in ("city", "district", "state") else 1,
            "importance": None,
        })
    if not candidates:
        return None
    best = _pick(candidates, text)
    props, coords = best["props"], best["coords"]
    try:
        parts = [props.get("name"), props.get("city"), props.get("state"), props.get("country")]
        label_parts = []
        for part in parts:
            if part and part.lower() not in {existing.lower() for existing in label_parts}:
                label_parts.append(part)
        return {"lat": float(coords[1]), "lon": float(coords[0]), "label": ", ".join(label_parts) or text}
    except (KeyError, TypeError, ValueError) as exc:
        raise GeocodeError("geocoder returned an unusable result") from exc


def _geocode_nominatim(text: str) -> Optional[dict]:
    params = urllib.parse.urlencode(
        {"q": text, "format": "jsonv2", "limit": 10, "addressdetails": 1}
    )
    request = urllib.request.Request(
        NOMINATIM_URL + "?" + params,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    )
    payload = _fetch_json(request)
    if not isinstance(payload, list):
        raise GeocodeError("geocoder returned an unexpected payload")
    if not payload:
        return None
    candidates = []
    for item in payload:
        display = item.get("display_name") or ""
        candidates.append({
            "item": item,
            "name": item.get("name") or display.split(",")[0].strip(),
            "country_code": ((item.get("address") or {}).get("country_code") or "").lower() or None,
            # Nominatim has no popularity; importance is its size signal.
            "popularity": item.get("importance"),
            "importance": item.get("importance"),
        })
    best = _pick(candidates, text)["item"]
    try:
        display = best.get("display_name") or text
        parts = [part.strip() for part in display.split(",") if part.strip()]
        label = parts[0] if parts else text
        if len(parts) > 1 and parts[-1].lower() not in label.lower():
            label = f"{label}, {parts[-1]}"
        return {"lat": float(best["lat"]), "lon": float(best["lon"]), "label": label}
    except (KeyError, TypeError, ValueError) as exc:
        raise GeocodeError("geocoder returned an unusable result") from exc


# The page names the place it searched from, so a wrong city is visible at a
# glance instead of hiding in the result addresses. Nominatim answers first,
# Photon second, and a spot is cached for a day on a ~5 km grid: one visitor
# repeats searches from the same place, and Nominatim's usage policy forbids
# being hammered for the same answer.
REVERSE_NOMINATIM_URL = "https://nominatim.openstreetmap.org/reverse"
REVERSE_PHOTON_URL = "https://photon.komoot.io/reverse"
REVERSE_CACHE_TTL_SECONDS = 24 * 60 * 60
REVERSE_CACHE_GRID_DEGREES = 0.05
_REVERSE_CACHE: Dict[str, tuple] = {}
_REVERSE_CACHE_MAX = 500

# Smallest administrative name first: a city, then its smaller forms, and only
# then a county or state when the point is in open country.
_CITY_KEYS = (
    "city", "town", "village", "municipality", "suburb",
    "county", "state_district", "state",
)


def _reverse_key(lat: float, lon: float) -> str:
    grid = REVERSE_CACHE_GRID_DEGREES
    return f"{round(lat / grid) * grid:.3f},{round(lon / grid) * grid:.3f}"


def _city_and_label(address: Dict[str, str], fallback: str = "") -> Optional[dict]:
    city = ""
    for key in _CITY_KEYS:
        value = (address.get(key) or "").strip()
        if value:
            city = value
            break
    if not city and fallback:
        city = fallback
    if not city:
        return None
    state = (address.get("state") or "").strip()
    label = f"{city}, {state}" if state and state.lower() != city.lower() else city
    return {"city": city, "label": label}


def _reverse_nominatim(lat: float, lon: float) -> Optional[dict]:
    params = urllib.parse.urlencode(
        {"lat": f"{lat:.6f}", "lon": f"{lon:.6f}", "format": "jsonv2", "zoom": 10, "addressdetails": 1}
    )
    request = urllib.request.Request(
        REVERSE_NOMINATIM_URL + "?" + params,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    )
    payload = _fetch_json(request)
    if not isinstance(payload, dict) or payload.get("error"):
        return None
    first = (payload.get("display_name") or "").split(",")
    return _city_and_label(payload.get("address") or {}, first[0].strip() if first else "")


def _reverse_photon(lat: float, lon: float) -> Optional[dict]:
    params = urllib.parse.urlencode({"lat": lat, "lon": lon, "limit": 1, "lang": "en"})
    request = urllib.request.Request(
        REVERSE_PHOTON_URL + "?" + params,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    )
    payload = _fetch_json(request)
    features = payload.get("features") if isinstance(payload, dict) else None
    if not isinstance(features, list) or not features:
        return None
    props = features[0].get("properties") or {}
    address = {
        "city": props.get("city"),
        "county": props.get("county"),
        "state": props.get("state"),
    }
    return _city_and_label(address, (props.get("name") or "").strip())


def reverse_geocode(lat: float, lon: float) -> Optional[dict]:
    """Return {city, label} for these coordinates, or None when no geocoder could name it."""
    key = _reverse_key(lat, lon)
    cached = _REVERSE_CACHE.get(key)
    if cached and cached[0] > time.monotonic():
        return cached[1]

    result = None
    errors = []
    for geocoder, name in ((_reverse_nominatim, "Nominatim"), (_reverse_photon, "Photon")):
        try:
            result = geocoder(lat, lon)
        except GeocodeError as exc:
            logger.warning("%s reverse geocode failed, trying the next geocoder: %s", name, exc)
            errors.append(exc)
            continue
        if result is not None:
            break
    if result is None and errors:
        raise errors[0]

    if len(_REVERSE_CACHE) >= _REVERSE_CACHE_MAX:
        _REVERSE_CACHE.pop(next(iter(_REVERSE_CACHE)))
    _REVERSE_CACHE[key] = (time.monotonic() + REVERSE_CACHE_TTL_SECONDS, result)
    return result


def geocode(query: str) -> Optional[dict]:
    """Return {lat, lon, label} for the best match, or None when nothing matched."""
    text = " ".join((query or "").split())
    if len(text) < 2:
        return None
    key = text.lower()
    if key in _CACHE:
        return _CACHE[key]

    result = None
    errors = []
    for geocoder, name in ((_geocode_nominatim, "Nominatim"), (_geocode_photon, "Photon")):
        try:
            result = geocoder(text)
        except GeocodeError as exc:
            logger.warning("%s geocode failed, trying the next geocoder: %s", name, exc)
            errors.append(exc)
            continue
        if result is not None:
            break
    # One source erroring and the other finding nothing is not proof the place
    # does not exist; only clean "no match" answers are.
    if result is None and errors:
        raise errors[0]

    if len(_CACHE) >= _CACHE_MAX:
        _CACHE.pop(next(iter(_CACHE)))
    _CACHE[key] = result
    return result
