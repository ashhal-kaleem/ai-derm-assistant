"""Nearby skin clinics from the Google Places API (New).

One source, one request: Text Search (New) with a circle restriction around the
visitor. The field mask is deliberate. `displayName`, `formattedAddress`,
`location`, `types` and `googleMapsUri` are Pro fields, so the request bills at
Text Search Pro. Adding `nationalPhoneNumber`, `rating`, `websiteUri` or
`regularOpeningHours` would move the whole request to the Enterprise SKU, whose
monthly no-cost cap is a fifth of the Pro cap (1,000 against 5,000 globally,
7,000 against 35,000 with India pricing), so the list carries no phone number and
no rating on purpose.

Nothing is cached here. The Google terms allow keeping a place ID indefinitely
and coordinates for 30 days, but not caching names or addresses, so every search
asks Google and the monthly counter is the only state we keep.
"""

import json
import logging
import math
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from src.services.places_usage import PlacesUsage

logger = logging.getLogger("dermassist.places")

PLACES_URL = "https://places.googleapis.com/v1/places:searchText"
FIELD_MASK = (
    "places.id,places.displayName,places.formattedAddress,"
    "places.location,places.types,places.googleMapsUri"
)
MAX_RESULTS = 20  # the Text Search (New) page size; one call returns them all
REQUEST_TIMEOUT_SECONDS = 8.0
TEXT_QUERY = "skin clinic dermatologist"
SOURCE_GOOGLE = "google"
ATTRIBUTION = "Powered by Google"
EMPTY_MESSAGE = "No skin doctors found in this area."
MAX_RADIUS_KM = 50.0

REASON_QUOTA = "quota"
REASON_GOOGLE_ERROR = "google_error"
REASON_UNREACHABLE = "unreachable"
REASON_NOT_CONFIGURED = "not_configured"

USER_MESSAGES = {
    REASON_QUOTA: (
        "Clinic search has used its monthly map allowance. "
        "Please try again later, or open Google Maps."
    ),
    REASON_GOOGLE_ERROR: "The clinic search is unavailable right now. Please try again in a minute.",
    REASON_UNREACHABLE: "The clinic search could not reach Google. Please try again in a minute.",
    REASON_NOT_CONFIGURED: "Clinic search is not configured on this server.",
}

# A skin provider in the name is the only signal this mask carries: Google's
# `types` are generic ("doctor", "health"), so the name does the work.
_DERM_NAME_RE = re.compile(r"skin|derma|cosmetolog|cutaneous|aesthet|laser", re.I)
_QUOTA_STATUS_CODES = (429,)
_KEY_STATUS_CODES = (400, 401, 403)


def _bounding_box(lat: float, lon: float, radius_km: float) -> Dict[str, Dict[str, float]]:
    """The latitude/longitude box that contains the radius circle."""
    d_lat = radius_km / 111.32
    d_lon = radius_km / (111.32 * max(0.01, math.cos(math.radians(lat))))
    return {
        "low": {
            "latitude": max(-90.0, lat - d_lat),
            "longitude": max(-180.0, lon - d_lon),
        },
        "high": {
            "latitude": min(90.0, lat + d_lat),
            "longitude": min(180.0, lon + d_lon),
        },
    }


def distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in km, rounded to 10 m."""
    radius = 6371.0
    d_lat = math.radians(lat2 - lat1)
    d_lon = math.radians(lon2 - lon1)
    a = (
        math.sin(d_lat / 2) ** 2
        + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(d_lon / 2) ** 2
    )
    return round(radius * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a)), 2)


class PlacesError(Exception):
    """A clinic search that could not be answered, with a reason the page can show."""

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(detail or reason)
        self.reason = reason
        self.detail = detail

    @property
    def user_message(self) -> str:
        return USER_MESSAGES.get(self.reason, USER_MESSAGES[REASON_GOOGLE_ERROR])


@dataclass
class PlacesResult:
    """What one clinic search found."""

    clinics: List[Dict[str, Any]] = field(default_factory=list)
    source: str = SOURCE_GOOGLE
    attribution: str = ATTRIBUTION
    radius_km: Optional[float] = None


class PlacesService:
    """Text Search (New) for skin clinics, nearest dermatology providers first."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        usage: Optional[PlacesUsage] = None,
        timeout: float = REQUEST_TIMEOUT_SECONDS,
    ) -> None:
        self._api_key = (api_key or "").strip() or None
        self._usage = usage if usage is not None else PlacesUsage()
        self._timeout = timeout

    # ------------------------------------------------------------------ public

    def search(self, lat: float, lon: float, radius_km: float = 25.0) -> PlacesResult:
        """Clinics within radius_km of the point, dermatology providers first."""
        if not self._api_key:
            raise PlacesError(REASON_NOT_CONFIGURED, "GOOGLE_MAPS_API_KEY is not set")

        radius = min(max(1.0, float(radius_km)), MAX_RADIUS_KM)
        calls = self._usage.calls_this_month()
        if calls >= self._usage.cap:
            logger.warning("Places monthly cap reached (%d/%d)", calls, self._usage.cap)
            raise PlacesError(REASON_QUOTA, f"monthly cap reached ({calls}/{self._usage.cap})")
        self._usage.warn_if_near_cap(calls)

        payload = {
            "textQuery": TEXT_QUERY,
            "maxResultCount": MAX_RESULTS,
            # Text Search takes a rectangle here, not a circle: a circle is only
            # accepted on locationBias, and a circle under locationRestriction is
            # rejected with INVALID_ARGUMENT ("Unknown name circle"). The box is
            # the circle's bounding rectangle; _to_clinics drops the corners.
            "locationRestriction": {"rectangle": _bounding_box(lat, lon, radius)},
        }
        body = self._post(payload)
        self._usage.record_call(calls)
        return PlacesResult(
            clinics=self._to_clinics(body.get("places") or [], lat, lon, radius),
            radius_km=radius,
        )

    # ----------------------------------------------------------------- internal

    def _post(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """One Text Search request. Raises PlacesError with a typed reason."""
        request = urllib.request.Request(
            PLACES_URL,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "X-Goog-Api-Key": self._api_key or "",
                "X-Goog-FieldMask": FIELD_MASK,
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self._timeout) as response:
                return json.loads(response.read().decode("utf-8") or "{}")
        except urllib.error.HTTPError as exc:
            detail = self._error_detail(exc)
            if exc.code in _QUOTA_STATUS_CODES:
                raise PlacesError(REASON_QUOTA, f"HTTP {exc.code}: {detail}") from exc
            if exc.code in _KEY_STATUS_CODES:
                raise PlacesError(REASON_GOOGLE_ERROR, f"HTTP {exc.code}: {detail}") from exc
            raise PlacesError(REASON_GOOGLE_ERROR, f"HTTP {exc.code}: {detail}") from exc
        except (urllib.error.URLError, socket.timeout, TimeoutError) as exc:
            raise PlacesError(REASON_UNREACHABLE, str(exc)) from exc
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise PlacesError(REASON_GOOGLE_ERROR, f"unreadable response: {exc}") from exc

    @staticmethod
    def _error_detail(exc: urllib.error.HTTPError) -> str:
        """Google's error message, when the body carries one."""
        try:
            raw = exc.read().decode("utf-8", "replace")
        except Exception:  # noqa: BLE001 - the status code is the useful part
            return exc.reason if isinstance(exc.reason, str) else ""
        try:
            error = json.loads(raw).get("error") or {}
            status = error.get("status") or ""
            message = error.get("message") or ""
            return f"{status} {message}".strip()[:300]
        except json.JSONDecodeError:
            return raw[:300]

    def _to_clinics(
        self, places: List[Dict[str, Any]], lat: float, lon: float, radius_km: float
    ) -> List[Dict[str, Any]]:
        """Map Google's places to the rows the page draws, nearest first."""
        seen = set()
        clinics: List[Dict[str, Any]] = []
        for place in places:
            if not isinstance(place, dict):
                continue
            location = place.get("location") or {}
            place_lat = location.get("latitude")
            place_lon = location.get("longitude")
            if not isinstance(place_lat, (int, float)) or not isinstance(place_lon, (int, float)):
                continue
            name = ((place.get("displayName") or {}).get("text") or "").strip()
            if not name:
                continue
            place_id = place.get("id")
            key = place_id or f"{name.lower()}@{round(place_lat, 4)},{round(place_lon, 4)}"
            if key in seen:
                continue
            seen.add(key)

            away = distance_km(lat, lon, float(place_lat), float(place_lon))
            if away > radius_km + 0.05:
                # Google's circle is applied server-side; keep the row list exact.
                continue
            dermatology = bool(_DERM_NAME_RE.search(name))
            clinics.append(
                {
                    "name": name,
                    "lat": float(place_lat),
                    "lon": float(place_lon),
                    "distance_km": away,
                    "address": place.get("formattedAddress"),
                    "category": "Dermatology" if dermatology else "Clinic",
                    "is_dermatology": dermatology,
                    "directions_url": (
                        "https://www.google.com/maps/dir/?api=1&destination="
                        + urllib.parse.quote(f"{name}, {place.get('formattedAddress') or ''}".strip(", "))
                    ),
                    "maps_url": place.get("googleMapsUri"),
                }
            )

        clinics.sort(key=lambda clinic: (not clinic["is_dermatology"], clinic["distance_km"]))
        return clinics[:MAX_RESULTS]
