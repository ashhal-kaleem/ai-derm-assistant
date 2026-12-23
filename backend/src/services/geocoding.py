"""Turn a typed place name into coordinates.

A browser that refuses to share a location must not be the end of the clinic
finder: the user can type a town or area instead.

Geoapify's geocoder is tried first when its key is configured (the same key
the clinic search uses): Nominatim, the free OpenStreetMap geocoder, refuses
requests from datacentre addresses, so from the deployed backend it answers
503 for every typed place while the clinic search beside it works. Nominatim
stays as the no-key fallback, with the descriptive User-Agent it asks for.
"""

import json
import logging
import urllib.error
import urllib.parse
import urllib.request
from typing import Dict, Optional

from src.core.config import get_settings, is_real_secret

logger = logging.getLogger("dermassist.geocoding")

GEOAPIFY_GEOCODE_URL = "https://api.geoapify.com/v1/geocode/search"
NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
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


def _geocode_geoapify(text: str, api_key: str) -> Optional[dict]:
    # An explicit country ("Delhi, India") is sent as a bias with the bare
    # place name: left in the text, Geoapify parses it oddly and the Indian
    # Delhi drops out of the candidate list entirely.
    hint = _country_hint(text)
    query = {"text": text.split(",", 1)[0].strip() if hint else text,
             "limit": 10, "lang": "en", "apiKey": api_key}
    if hint:
        query["bias"] = f"countrycode:{hint}"
    params = urllib.parse.urlencode(query)
    request = urllib.request.Request(
        GEOAPIFY_GEOCODE_URL + "?" + params,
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
        rank = props.get("rank") or {}
        candidates.append({
            "props": props,
            "name": props.get("city") or props.get("name"),
            "alt_name": props.get("name"),
            "country_code": (props.get("country_code") or "").lower() or None,
            "popularity": rank.get("popularity"),
            "importance": rank.get("importance"),
        })
    props = _pick(candidates, text)["props"]
    try:
        # Area first: a typed neighbourhood must read back as that
        # neighbourhood ("Defence Housing Authority, Karachi, Pakistan"),
        # not collapse to the city, or the visitor cannot tell whether the
        # search centred on their area at all.
        formatted_parts = [part.strip() for part in (props.get("formatted") or "").split(",") if part.strip()]
        # An amenity/building hit inside the area ("Pattoki Nursery Karachi
        # DHA Phase 8") must not become the label: the neighbourhood fields
        # name the area, the business name does not.
        area = (
            props.get("suburb") or props.get("district") or props.get("neighbourhood")
            or (props.get("name") if props.get("result_type") not in ("amenity", "building") else None)
            or props.get("county")
            or (formatted_parts[0] if formatted_parts else "")
        )
        if not area or any(word in area.lower() for word in ("district", "division", "county")):
            # The candidate only named an administrative area ("Karachi
            # District"); the visitor typed the neighbourhood, so label it
            # with their words minus the city/country they added.
            city_words = set((props.get("city") or "").lower().split()) | set((props.get("country") or "").lower().split())
            typed = [word for word in text.split(",", 1)[0].split()
                     if word.lower() not in city_words]
            if typed:
                area = " ".join(word.upper() if len(word) <= 4 else word.title() for word in typed)
        label_parts = []
        for part in (area, props.get("city"), props.get("country") or (formatted_parts[-1] if len(formatted_parts) > 1 else "")):
            if part and part.lower() not in {existing.lower() for existing in label_parts}:
                label_parts.append(part)
        label = ", ".join(label_parts) or text
        return {"lat": float(props["lat"]), "lon": float(props["lon"]), "label": label}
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
    api_key = get_settings().GEOAPIFY_API_KEY
    if is_real_secret(api_key):
        try:
            result = _geocode_geoapify(text, api_key)
        except GeocodeError as exc:
            logger.warning("Geoapify geocode failed, falling back to Nominatim: %s", exc)
            errors.append(exc)
    if result is None:
        try:
            result = _geocode_nominatim(text)
        except GeocodeError as exc:
            errors.append(exc)
        # One source erroring and the other finding nothing is not proof the
        # place does not exist; only clean "no match" answers are.
        if result is None and errors:
            raise errors[0]

    if len(_CACHE) >= _CACHE_MAX:
        _CACHE.pop(next(iter(_CACHE)))
    _CACHE[key] = result
    return result
