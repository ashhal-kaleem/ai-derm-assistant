"""Geolocation service: nearby dermatologists, Geoapify first and Overpass last.

Geoapify is the places source: it covers the whole planet and its answers carry
their own categories, so a dermatologist is one because the data says so. There
is no bundled dataset: a snapshot of one country was a ceiling, not a source.

Overpass is the last resort. It is free and public, so it fails in ways that look
alike from the outside: an instance at capacity answers 502, one with a broken
database answers 200 with an HTML error page, and one that is simply gone times
out. This module keeps those apart, because the user-facing message and whether
a retry is worth it depend on which one happened.
"""

import json
import logging
import math
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Set, Tuple

from src.services import geoapify_provider

logger = logging.getLogger("dermassist.geolocation")

MAX_RESULTS = 12
DERM_QUERY_LIMIT = 40  # bounded: a dense city must not return thousands of elements
FILL_QUERY_LIMIT = 30
# Sent inside the query as [timeout:]. A 50 km dermatology query around a
# mid-sized city takes 12-13 s on a busy mirror and comes back as "runtime
# error: Query timed out" at 8 s, which reads as a broken mirror and loses
# the results entirely. Measured: 8 s -> timeout, 25 s -> five clinics in
# Nagpur in 0.5 s once the query was warm.
OVERPASS_SERVER_TIMEOUT = 25  # sent inside the query as [timeout:]
MIRROR_TIMEOUT_SECONDS = 15.0  # per HTTP attempt
SEARCH_DEADLINE_SECONDS = 30.0  # whole search, retries included
PRIMARY_ATTEMPTS = 2  # the primary gets one retry with backoff
RETRY_BACKOFF_SECONDS = 1.2
CACHE_TTL_SECONDS = 3600.0
CACHE_MAX_ENTRIES = 256
DERM_KEYWORDS = ("derma", "skin", "cutaneous", "laser", "aesthetic", "cosmetic")

# Why a search failed. "busy" is worth retrying, "broken" is a server-side fault,
# "unreachable" is a network problem. The first one seen wins in that order.
REASON_BUSY = "busy"
REASON_BROKEN = "broken"
REASON_UNREACHABLE = "unreachable"

USER_MESSAGES = {
    REASON_BUSY: "The map data service is busy right now. Please try again in a minute.",
    REASON_BROKEN: "The map data service is not responding correctly right now. Please try again later.",
    REASON_UNREACHABLE: "The map data service could not be reached. Check your connection and try again.",
}

# Used when Geoapify answered empty and the live tier could not confirm that
# answer. An empty list is only honest when a second source agreed with it.
UNCONFIRMED_MESSAGES = {
    REASON_BUSY: "The map data service is busy right now, so this list may be missing skin doctors that exist. Please try again in a minute.",
    REASON_BROKEN: "The map data service is not responding correctly right now, so this list may be missing skin doctors that exist.",
    REASON_UNREACHABLE: "The live map data could not be reached, so this list may be missing skin doctors that exist.",
}

_BUSY_STATUS_CODES = (429, 500, 502, 503, 504)

# Which source answered, so the page can say where its data came from.
SOURCE_GEOAPIFY = "geoapify"
SOURCE_LIVE = "overpass"
LIVE_ATTRIBUTION = "© OpenStreetMap contributors, ODbL 1.0"
# Said when every source answered and none of them knows a skin clinic here.
EMPTY_MESSAGE = "No skin doctors found in this area."


# An empty answer at the requested radius is widened before we tell anybody
# there is nothing: a town with no record at 10 km often has one at 25.
WIDEN_STEPS = (25.0, 50.0)


@dataclass
class ClinicSearchResult:
    """Clinics plus where they came from."""

    clinics: List[Dict[str, Any]]
    source: str
    attribution: str
    radius_km: float = 0.0
    # Set only when the empty answer could not be confirmed by a second source:
    # the reason string (busy / broken / unreachable) of that failed confirmation.
    unconfirmed: Optional[str] = None


def calculate_haversine_distance(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Calculate distance in kilometers between two GPS coordinates using the Haversine formula."""
    r = 6371.0
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = (
        math.sin(dlat / 2.0) ** 2
        + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(dlon / 2.0) ** 2
    )
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))
    return round(r * c, 2)


def is_dermatology(tags: Dict[str, str]) -> bool:
    """True when OSM tags or the name mark the place as a dermatology / skin provider."""
    speciality = (tags.get("healthcare:speciality", "") + ";" + tags.get("healthcare", "")).lower()
    if "dermatolog" in speciality:
        return True
    name = (tags.get("name", "") + " " + tags.get("name:en", "")).lower()
    return any(k in name for k in DERM_KEYWORDS)


def format_address(tags: Dict[str, str]) -> str:
    if tags.get("addr:full"):
        return tags["addr:full"]
    parts = [
        " ".join(p for p in (tags.get("addr:housenumber", ""), tags.get("addr:street", "")) if p),
        tags.get("addr:suburb", "") or tags.get("addr:neighbourhood", ""),
        tags.get("addr:city", ""),
    ]
    return ", ".join(p for p in parts if p) or "Address not listed"


class ClinicSearchError(RuntimeError):
    """Raised when every Overpass mirror failed.

    `reason` is one of busy / broken / unreachable, and drives both the message
    the patient sees and whether the caller should offer a retry.
    """

    def __init__(self, message: str, reason: str = REASON_UNREACHABLE) -> None:
        super().__init__(message)
        self.reason = reason

    @property
    def user_message(self) -> str:
        return USER_MESSAGES.get(self.reason, USER_MESSAGES[REASON_UNREACHABLE])


class _MirrorFailure(Exception):
    """One failed attempt against one mirror, with its failure mode."""

    def __init__(self, reason: str, detail: str) -> None:
        super().__init__(detail)
        self.reason = reason
        self.detail = detail


def _worst_reason(failures: List[_MirrorFailure]) -> str:
    """The most actionable reason across all attempts.

    A busy instance means "try again shortly", which is the message worth
    showing even when a broken mirror also failed: it does not send someone
    looking for a problem on their side.
    """
    reasons = {f.reason for f in failures}
    for reason in (REASON_BUSY, REASON_BROKEN, REASON_UNREACHABLE):
        if reason in reasons:
            return reason
    return REASON_UNREACHABLE


class GeolocationService:
    """Fetches dermatologists first, then other clinics and hospitals, nearest first."""

    CACHE_TTL_SECONDS = CACHE_TTL_SECONDS

    OVERPASS_URLS = (
        "https://overpass-api.de/api/interpreter",
        "https://overpass.kumi.systems/api/interpreter",
        "https://overpass.private.coffee/api/interpreter",
    )

    def __init__(self) -> None:
        self._cache: Dict[Tuple[float, float, int], Tuple[float, List[Dict[str, Any]]]] = {}
        self._cache_lock = threading.Lock()

    # ------------------------------------------------------------------ queries

    def _build_dermatology_query(self, lat: float, lon: float, radius_m: int) -> str:
        """Dermatology providers only: small enough for a busy public instance."""
        around = f"(around:{radius_m},{lat},{lon})"
        return (
            f"[out:json][timeout:{OVERPASS_SERVER_TIMEOUT}];\n(\n"
            f'  nwr["healthcare"="dermatology"]{around};\n'
            f'  nwr["healthcare:speciality"~"dermatolog",i]{around};\n'
            f'  nwr["name"~"derma|skin",i]["amenity"~"clinic|doctors|hospital"]{around};\n'
            f'  nwr["name"~"derma|skin",i]["healthcare"]{around};\n'
            f");\n"
            f"out center tags {DERM_QUERY_LIMIT};\n"
        )

    def _build_fill_query(self, lat: float, lon: float, radius_m: int) -> str:
        """Fill slots with providers who plausibly treat skin, never any hospital.

        An eye hospital or a nursing home is not a skin clinic, so the fill tier
        asks for plastic and cosmetic surgery, general practice and family
        clinics by name, and the dermatology query already covers the rest.
        """
        around = f"(around:{radius_m},{lat},{lon})"
        skin = f'["name"~"plastic|cosmetic|cosmetolog|reconstructive|aesthet",i]'
        practice = f'["name"~"general practice|general physician|family clinic|family doctor|primary care",i]'
        return (
            f"[out:json][timeout:{OVERPASS_SERVER_TIMEOUT}];\n(\n"
            f'  nwr["amenity"~"^(clinic|doctors)$"]{skin}{around};\n'
            f'  nwr["amenity"~"^(clinic|doctors)$"]{practice}{around};\n'
            f");\n"
            f"out center tags {FILL_QUERY_LIMIT};\n"
        )

    def _post(self, url: str, query: str, timeout: float) -> Dict[str, Any]:
        """One request to one mirror. Raises _MirrorFailure with a typed reason."""
        headers = {
            "User-Agent": "DermAssistAI/2.0 (open-source skin lesion triage tool)",
            "Content-Type": "application/x-www-form-urlencoded",
        }
        data = urllib.parse.urlencode({"data": query}).encode("utf-8")
        try:
            request = urllib.request.Request(url, data=data, headers=headers)
            with urllib.request.urlopen(request, timeout=timeout) as response:
                status = response.status
                raw = response.read()
        except urllib.error.HTTPError as exc:
            body = b""
            try:
                body = exc.read()[:200]
            except Exception:  # pragma: no cover - body already consumed
                pass
            reason = REASON_BUSY if exc.code in _BUSY_STATUS_CODES else REASON_BROKEN
            raise _MirrorFailure(reason, f"HTTP {exc.code}: {body!r}")
        except Exception as exc:  # timeouts, DNS, TLS, connection resets
            raise _MirrorFailure(REASON_UNREACHABLE, f"{type(exc).__name__}: {exc}")

        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            # Overpass answers 200 with an HTML error page when its own database is
            # missing, so a non-JSON body is a broken mirror, never a busy one.
            snippet = raw[:120].decode("utf-8", "replace").replace("\n", " ")
            raise _MirrorFailure(REASON_BROKEN, f"HTTP {status} with a non-JSON body: {snippet!r}")

        if not isinstance(payload, dict) or "elements" not in payload:
            raise _MirrorFailure(REASON_BROKEN, f"unexpected JSON shape: {str(payload)[:120]}")

        remark = payload.get("remark")
        if remark:
            # Overpass reports runtime errors inside a 200 response like this.
            raise _MirrorFailure(REASON_BROKEN, f"overpass remark: {str(remark)[:160]}")

        return payload

    def _query(self, query: str) -> Dict[str, Any]:
        """Run one query across the mirrors, retrying the primary with backoff.

        Raises ClinicSearchError carrying the most actionable failure reason when
        every attempt fails.
        """
        deadline = time.monotonic() + SEARCH_DEADLINE_SECONDS
        failures: List[_MirrorFailure] = []
        for url in self.OVERPASS_URLS:
            attempts = PRIMARY_ATTEMPTS if url == self.OVERPASS_URLS[0] else 1
            for attempt in range(1, attempts + 1):
                remaining = deadline - time.monotonic()
                if remaining <= 1.0:
                    failures.append(_MirrorFailure(REASON_UNREACHABLE, "search deadline reached"))
                    logger.warning("Overpass search deadline reached before trying %s", url)
                    break
                timeout = min(MIRROR_TIMEOUT_SECONDS, remaining)
                try:
                    return self._post(url, query, timeout)
                except _MirrorFailure as failure:
                    failures.append(failure)
                    logger.warning(
                        "Overpass %s attempt %d/%d failed (%s): %s",
                        url, attempt, attempts, failure.reason, failure.detail,
                    )
                    if attempt < attempts:
                        pause = min(
                            RETRY_BACKOFF_SECONDS * (2 ** (attempt - 1)),
                            max(0.0, deadline - time.monotonic() - 1.0),
                        )
                        if pause > 0:
                            time.sleep(pause)
            # A mirror that is broken or unreachable is not worth another pass.
        reason = _worst_reason(failures)
        summary = "; ".join(f"{f.reason}: {f.detail}" for f in failures[-3:]) or "no mirrors configured"
        raise ClinicSearchError(f"all Overpass mirrors failed ({reason}): {summary}", reason)

    # ------------------------------------------------------------------ mapping

    def _collect(
        self,
        payload: Dict[str, Any],
        lat: float,
        lon: float,
        seen: Optional[Set[Tuple[str, float, float]]] = None,
    ) -> List[Tuple[bool, float, Dict[str, Any]]]:
        """Turn an Overpass payload into (is_dermatology, distance, place) tuples."""
        seen = seen if seen is not None else set()
        places: List[Tuple[bool, float, Dict[str, Any]]] = []
        for item in payload.get("elements", []):
            centre = item.get("center") or item
            c_lat, c_lon = centre.get("lat"), centre.get("lon")
            if c_lat is None or c_lon is None:
                continue
            tags = item.get("tags", {})
            name = tags.get("name:en") or tags.get("name")
            if not name:
                continue
            key = (name.strip().lower(), round(float(c_lat), 3), round(float(c_lon), 3))
            if key in seen:
                continue
            seen.add(key)

            derm = is_dermatology(tags)
            dist = calculate_haversine_distance(lat, lon, float(c_lat), float(c_lon))
            kind = (
                "Dermatology"
                if derm
                else tags.get("amenity", tags.get("healthcare", "clinic")).replace("_", " ").title()
            )
            places.append((derm, dist, {
                "name": name,
                "lat": float(c_lat),
                "lon": float(c_lon),
                "distance_km": dist,
                "address": format_address(tags),
                "phone": tags.get("phone") or tags.get("contact:phone"),
                "category": kind,
                "is_dermatology": derm,
                "directions_url": f"https://www.google.com/maps/dir/?api=1&destination={c_lat},{c_lon}",
            }))
        return places

    # ------------------------------------------------------------------ public

    def search(self, lat: float, lon: float, radius_km: float = 25.0) -> ClinicSearchResult:
        """Geoapify across the widening ladder, then one Overpass attempt.

        The ladder is the requested radius and then 50 km, so a town with nothing
        nearby still gets an answer, and the response says which radius it came
        from. A call that FAILS is never widened past: that would hand the caller
        a thin list it cannot tell from a real one. A failure means the source
        could not answer, so the search goes to Overpass, and if Overpass fails
        too the request is a 503 with the reason instead of a quiet empty list.
        """
        requested = min(max(1.0, float(radius_km)), 50.0)
        radii = [requested] + [step for step in WIDEN_STEPS if step > requested]
        widest = radii[-1]
        answered = False

        if geoapify_provider.is_configured():
            for radius in radii:
                try:
                    clinics = geoapify_provider.search(lat, lon, radius, MAX_RESULTS)
                except geoapify_provider.GeoapifyError as exc:
                    logger.warning("Geoapify failed at %s km (%s): %s", radius, exc.reason, exc)
                    answered = False
                    break
                answered = True
                if clinics:
                    return ClinicSearchResult(
                        clinics=clinics,
                        source=SOURCE_GEOAPIFY,
                        attribution=geoapify_provider.ATTRIBUTION,
                        radius_km=radius,
                    )
            if answered:
                # Geoapify answers empty above about 25 km even where clinics
                # exist: a 50 km circle around Mumbai returns nothing, and a
                # 50 km circle around Nagpur returned nothing while Overpass
                # held five dermatologists. So its empty answer is not proof
                # that there is nothing here. Ask the live tier before telling
                # the visitor their area has no skin doctors.
                try:
                    live = self.search_clinics(lat=lat, lon=lon, radius_km=widest)
                except ClinicSearchError as exc:
                    # The confirmation failed, so the Geoapify answer stands and
                    # the visitor still gets an answer instead of a 503. It is
                    # flagged as unconfirmed, because Geoapify is known to answer
                    # empty where clinics exist and a second source never agreed.
                    logger.warning("Geoapify empty and Overpass unavailable (%s): %s", exc.reason, exc)
                    return ClinicSearchResult(
                        clinics=[],
                        source=SOURCE_GEOAPIFY,
                        attribution=geoapify_provider.ATTRIBUTION,
                        radius_km=widest,
                        unconfirmed=exc.reason,
                    )
                if live:
                    return ClinicSearchResult(
                        clinics=live,
                        source=SOURCE_LIVE,
                        attribution=LIVE_ATTRIBUTION,
                        radius_km=widest,
                    )
                return ClinicSearchResult(
                    clinics=[],
                    source=SOURCE_GEOAPIFY,
                    attribution=geoapify_provider.ATTRIBUTION,
                    radius_km=widest,
                )

        # Last resort: Overpass, once, at the widest radius. It can raise.
        return ClinicSearchResult(
            clinics=self.search_clinics(lat=lat, lon=lon, radius_km=widest),
            source=SOURCE_LIVE,
            attribution=LIVE_ATTRIBUTION,
            radius_km=widest,
        )

    def search_clinics(self, lat: float, lon: float, radius_km: float = 10.0) -> List[Dict[str, Any]]:
        """Live Overpass search: up to MAX_RESULTS places, dermatology providers first.

        Raises ClinicSearchError when no mirror could answer the dermatology query.
        A failure of the optional fill query does not fail the search: a short list
        of real dermatologists beats no list at all.
        """
        radius_m = int(min(max(1.0, float(radius_km)), 50.0) * 1000)
        cache_key = (round(float(lat), 3), round(float(lon), 3), radius_m)
        now = time.monotonic()
        with self._cache_lock:
            hit = self._cache.get(cache_key)
            if hit and now - hit[0] < CACHE_TTL_SECONDS:
                return [dict(p) for p in hit[1]]

        seen: Set[Tuple[str, float, float]] = set()
        places = self._collect(self._query(self._build_dermatology_query(lat, lon, radius_m)), lat, lon, seen)

        if len(places) < MAX_RESULTS:
            try:
                fill = self._collect(self._query(self._build_fill_query(lat, lon, radius_m)), lat, lon, seen)
                places.extend(fill)
            except ClinicSearchError as exc:
                logger.warning("Clinic fill query failed (%s), returning dermatology results only", exc.reason)

        places.sort(key=lambda p: (not p[0], p[1]))
        clinics = [p[2] for p in places[:MAX_RESULTS]]
        with self._cache_lock:
            if len(self._cache) >= CACHE_MAX_ENTRIES:
                self._cache.pop(next(iter(self._cache)))
            self._cache[cache_key] = (now, clinics)
        return [dict(p) for p in clinics]
