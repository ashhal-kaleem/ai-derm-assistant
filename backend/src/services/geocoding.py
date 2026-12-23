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


def _fetch_json(request: urllib.request.Request):
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise GeocodeError(f"geocoder returned HTTP {exc.code}") from exc
    except Exception as exc:  # noqa: BLE001 - any network failure means "cannot answer"
        raise GeocodeError(f"geocoder request failed: {exc}") from exc


def _geocode_geoapify(text: str, api_key: str) -> Optional[dict]:
    params = urllib.parse.urlencode(
        {"text": text, "limit": 1, "lang": "en", "apiKey": api_key}
    )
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
    props = features[0].get("properties") or {}
    try:
        label = (
            props.get("city")
            or props.get("name")
            or (props.get("formatted") or text).split(",")[0].strip()
            or text
        )
        return {"lat": float(props["lat"]), "lon": float(props["lon"]), "label": label}
    except (KeyError, TypeError, ValueError) as exc:
        raise GeocodeError("geocoder returned an unusable result") from exc


def _geocode_nominatim(text: str) -> Optional[dict]:
    params = urllib.parse.urlencode(
        {"q": text, "format": "jsonv2", "limit": 1, "addressdetails": 0}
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
    best = payload[0]
    try:
        return {
            "lat": float(best["lat"]),
            "lon": float(best["lon"]),
            "label": (best.get("display_name") or text).split(",")[0].strip() or text,
        }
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
