"""Turn a typed place name into coordinates.

A browser that refuses to share a location must not be the end of the clinic
finder: the user can type a town or area instead. Nominatim is the free
OpenStreetMap geocoder, needs no key, and asks for a descriptive User-Agent and
light use, which is what a manual search is.
"""

import json
import logging
import urllib.error
import urllib.parse
import urllib.request
from typing import Dict, Optional

logger = logging.getLogger("dermassist.geocoding")

NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
USER_AGENT = "DermAssistAI/3.0 (https://github.com/ashhal-kaleem/ai-derm-assistant)"
TIMEOUT_SECONDS = 8.0
_CACHE: Dict[str, Optional[dict]] = {}
_CACHE_MAX = 200


class GeocodeError(RuntimeError):
    """The geocoder could not answer; distinct from 'no such place'."""


def geocode(query: str) -> Optional[dict]:
    """Return {lat, lon, label} for the best match, or None when nothing matched."""
    text = " ".join((query or "").split())
    if len(text) < 2:
        return None
    key = text.lower()
    if key in _CACHE:
        return _CACHE[key]

    params = urllib.parse.urlencode(
        {"q": text, "format": "jsonv2", "limit": 1, "addressdetails": 0}
    )
    request = urllib.request.Request(
        NOMINATIM_URL + "?" + params,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise GeocodeError(f"geocoder returned HTTP {exc.code}") from exc
    except Exception as exc:  # noqa: BLE001 - any network failure means "cannot answer"
        raise GeocodeError(f"geocoder request failed: {exc}") from exc

    if not isinstance(payload, list):
        raise GeocodeError("geocoder returned an unexpected payload")

    result = None
    if payload:
        best = payload[0]
        try:
            result = {
                "lat": float(best["lat"]),
                "lon": float(best["lon"]),
                "label": (best.get("display_name") or text).split(",")[0].strip() or text,
            }
        except (KeyError, TypeError, ValueError) as exc:
            raise GeocodeError("geocoder returned an unusable result") from exc

    if len(_CACHE) >= _CACHE_MAX:
        _CACHE.pop(next(iter(_CACHE)))
    _CACHE[key] = result
    return result
