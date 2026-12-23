"""Geolocation service: nearby dermatologists from two live tiers and one snapshot.

Geoapify is the worldwide places source: its answers carry their own categories,
so a dermatologist is one because the data says so. Inside India the live
OpenStreetMap tier goes first, because that is where the Indian dermatology data
lives; outside India Geoapify goes first.

There is a bundled dataset: a dated India snapshot
(backend/data/india_health_facilities.json.gz). It tops up a thin live answer
inside India and answers as the last resort when both live tiers fail, and it is
never used outside its coverage.

Overpass is free and public, so it fails in ways that look alike from the
outside: an instance at capacity answers 502, one with a broken
database answers 200 with an HTML error page, and one that is simply gone times
out. This module keeps those apart, because the user-facing message and whether
a retry is worth it depend on which one happened.
"""

import json
import logging
import re
import math
import threading
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Set, Tuple

from src.services import clinic_dataset, geoapify_provider

logger = logging.getLogger("dermassist.geolocation")

MAX_RESULTS = 12
DERM_QUERY_LIMIT = 40  # bounded: a dense city must not return thousands of elements
FILL_QUERY_LIMIT = 30
# Sent inside the query as [timeout:]. Measured on 2026-12-23 from a clean
# connection, 50 km Nagpur dermatology query: overpass-api.de answers in 0.5 s
# when it is not at capacity, and the slow global mirror (maps.mail.ru) in 7 s;
# a busy server answers 502 "at capacity" in 0.5 s instead. The old 8 s query
# cap turned a slow-but-working server into "runtime error: Query timed out"
# and threw the results away, so the query allows 25 s and the client allows 30 s.
OVERPASS_SERVER_TIMEOUT = 12  # sent inside the query as [timeout:]
# Measured on 2026-12-23, 50 km Nagpur query: a healthy overpass-api.de answers
# in 0.5 s, the slow global mirror in 7 s, and a busy or hung one costs the whole
# per-attempt timeout. 6 s per attempt and 12 s for the tier keeps a cold page
# under about fifteen seconds, where the old 20 s deadline plus retries ran to
# 45-52 s on a bad day.
MIRROR_TIMEOUT_SECONDS = 11.0  # per HTTP attempt
SEARCH_DEADLINE_SECONDS = 14.0  # whole live tier, both mirrors and the retry

# The clinic request is bounded as a whole, so one slow tier cannot spend the
# serverless function's 60 s limit by itself. Measured on the deployment
# 2026-12-23: Geoapify answers a European query in 9.5-15.4 s and the live tier
# needs up to 14 s, so 30 s lets both have their turn and still leaves the page
# (65 s deadline) and the function (60 s) room. Before this, a slow worldwide
# tier plus a slow live tier ran to 42 s and some requests ended in a 503 after
# 24 s while a usable answer was still on its way.
CLINIC_BUDGET_SECONDS = 30.0  # whole /clinics request, every tier
GEOAPIFY_TIER_SECONDS = 16.0  # the worldwide tier's share of that budget

# How long a failed live tier is skipped for. Measured on 2026-12-23: the bad
# windows on overpass-api.de lasted 6+ minutes (15:06-15:12 UTC) and 7+ minutes
# (15:33-15:40 UTC) while a good window answers in 0.5 s, so probing once every
# two minutes costs little and recovers soon after the window closes. While the
# circuit is open the bundled snapshot answers in about 0.1 s.
CIRCUIT_OPEN_SECONDS = 120.0
# The primary answers 502 "at capacity" in 0.5 s when it is loaded, and answers
# the same query in 0.5 s when it is not, so a short retry ladder is cheap and
# catches a good window: measured on 2026-12-23, a 50 km Nagpur query succeeded
# on the first try once and returned 502 on the next three.
PRIMARY_ATTEMPTS = 3
RETRY_BACKOFF_SECONDS = 0.6

# India, as a bounding box: simple and fast, and a border coordinate that runs
# both sources costs nothing but a second lookup. Chosen over a country lookup
# because it needs no network and no dataset.
INDIA_LAT_MIN, INDIA_LAT_MAX = 6.5, 37.5
INDIA_LON_MIN, INDIA_LON_MAX = 68.0, 97.5


def in_india(lat: float, lon: float) -> bool:
    """True inside India's bounding box. Only decides which source goes first."""
    return INDIA_LAT_MIN <= lat <= INDIA_LAT_MAX and INDIA_LON_MIN <= lon <= INDIA_LON_MAX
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
# The bundled India snapshot: a last-resort cache, never the primary answer.
SOURCE_SNAPSHOT = "snapshot"
LIVE_ATTRIBUTION = "© OpenStreetMap contributors, ODbL 1.0"
# Said when every source answered and none of them knows a skin clinic here.
EMPTY_MESSAGE = "No skin doctors found in this area."


# The page asks for the widest radius the API allows, so there is no widening
# ladder any more: one radius, one answer, and the page says which radius it was.
# Inside India, an answer shorter than this is topped up from the bundled
# snapshot so a thin live list does not hide the clinics it missed.
SNAPSHOT_FILL_BELOW = MAX_RESULTS


@dataclass
class ClinicSearchResult:
    """Clinics plus where they came from."""

    clinics: List[Dict[str, Any]]
    source: str
    attribution: str
    radius_km: float = 0.0
    # The snapshot's date, when the bundled snapshot answered, so the page can
    # say the data is not live.
    snapshot: Optional[str] = None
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


NOT_SKIN_NAME_RE = re.compile(
    r"\bdental\b|dentist|\beye\b|ophthalm|homeo|ayurved|physiotherap|veterinar",
    re.I,
)


def is_dermatology(tags: Dict[str, str]) -> bool:
    """True when OSM tags or the name mark the place as a dermatology / skin provider."""
    name = (tags.get("name", "") + " " + tags.get("name:en", "")).lower()
    # A dental centre with a stray dermatology speciality tag is not a
    # dermatologist; the name wins unless it also says skin/derma.
    if NOT_SKIN_NAME_RE.search(name) and not any(
        k in name for k in ("skin", "derma", "cutaneous")
    ):
        return False
    speciality = (tags.get("healthcare:speciality", "") + ";" + tags.get("healthcare", "")).lower()
    if "dermatolog" in speciality:
        return True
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

    # Only global instances: a regional mirror (overpass.osm.ch) answers 200 with
    # zero elements for India, which is indistinguishable from a real empty answer.
    # Three mirrors are gone, measured again on 2026-12-23: kumi.systems answers
    # 200 with an HTML error page ("runtime error: open64: 2 No such file or
    # directory /opt/osm/db//osm3s_osm_base", its database is missing),
    # nchc.org.tw no longer resolves in DNS, and private.coffee failed the same
    # way as kumi.systems. A dead mirror can only cost a timeout, so none of them
    # is listed: what is left is the primary and one global mirror.
    # Order matters under the deadline: mail.ru measured 7-11 s when the
    # primary was at capacity, so it is the only fallback and gets whatever
    # time is left.
    OVERPASS_URLS = (
        "https://overpass-api.de/api/interpreter",
        "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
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
            # No bare name-regex over every healthcare element: in dense
            # north Lahore (UET) that scan timed both mirrors out at 12 s
            # while the same query answered in 4 s around Johar Town.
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

    # Process-wide, so one busy public instance does not cost every request its
    # retries. Half-open: once the window passes, the next call probes again.
    _circuit_open_until = 0.0
    _circuit_lock = threading.Lock()

    def circuit_is_open(self) -> bool:
        with GeolocationService._circuit_lock:
            return time.monotonic() < GeolocationService._circuit_open_until

    def _open_circuit(self) -> None:
        with GeolocationService._circuit_lock:
            GeolocationService._circuit_open_until = time.monotonic() + CIRCUIT_OPEN_SECONDS
        logger.warning("Overpass circuit opened for %.0f s", CIRCUIT_OPEN_SECONDS)

    def _close_circuit(self) -> None:
        with GeolocationService._circuit_lock:
            if GeolocationService._circuit_open_until:
                GeolocationService._circuit_open_until = 0.0
                logger.info("Overpass circuit closed: a mirror answered")

    def _query(self, query: str, deadline_override: Optional[float] = None) -> Dict[str, Any]:
        """Run one query across the mirrors, racing the first two.

        Sequential mirrors meant a busy primary (502 in 0.5 s, retried) plus
        a slow second mirror burned the whole deadline before the mirrors
        that might answer were asked; at UET Lahore that read as "no live
        data" twice in a row while Geoapify knew two clinics 12 km away.
        Racing the primary against mail.ru costs one extra public-instance
        query and takes whichever answers first.

        Raises ClinicSearchError carrying the most actionable failure reason
        when every attempt fails.

        `deadline_override` is the clinic request's own deadline (on the
        time.monotonic clock), so the live tier can never run past it even when
        its own budget is larger.
        """
        if self.circuit_is_open():
            # A mirror failed minutes ago and nothing has answered since: do not
            # spend the visitor's time on it. The caller falls through to the
            # next source, which is why a cold page is fast even while it is down.
            raise ClinicSearchError("overpass circuit open, skipping the live tier", REASON_BUSY)

        deadline = time.monotonic() + SEARCH_DEADLINE_SECONDS
        if deadline_override is not None:
            deadline = min(deadline, deadline_override)
        failures: List[_MirrorFailure] = []
        urls = list(self.OVERPASS_URLS)
        # Race the first two, then a primary retry (capacity windows open
        # and close in seconds), then the remaining mirrors.
        plan = urls[:2] + urls[:1] + urls[2:]

        def attempt(url: str):
            remaining = deadline - time.monotonic()
            if remaining <= 1.0:
                raise _MirrorFailure(REASON_UNREACHABLE, "search deadline reached")
            return self._post(url, query, min(MIRROR_TIMEOUT_SECONDS, remaining))

        first, rest = plan[:2], plan[2:]
        if len(first) == 2:
            with ThreadPoolExecutor(max_workers=2) as pool:
                pending = {pool.submit(attempt, url): url for url in first}
                while pending:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    done, _ = wait(pending, timeout=remaining, return_when=FIRST_COMPLETED)
                    if not done:
                        break
                    for future in done:
                        url = pending.pop(future)
                        try:
                            payload = future.result()
                            self._close_circuit()
                            return payload
                        except _MirrorFailure as failure:
                            failures.append(failure)
                            logger.warning("Overpass %s failed (%s): %s", url, failure.reason, failure.detail)
                # Leaving the pool waits for stragglers; their socket timeout
                # is capped by the deadline, so this cannot overrun it much.
        else:
            rest = plan

        for url in rest:
            if deadline - time.monotonic() <= 1.0:
                break
            try:
                payload = attempt(url)
                self._close_circuit()
                return payload
            except _MirrorFailure as failure:
                failures.append(failure)
                logger.warning("Overpass %s failed (%s): %s", url, failure.reason, failure.detail)

        self._open_circuit()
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

            if NOT_SKIN_NAME_RE.search(name) and not any(
                k in name.lower() for k in ("skin", "derma", "cutaneous")
            ):
                continue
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

    @staticmethod
    def _dedup(clinics: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Drop a clinic that appears twice: same name within 500 m.

        The snapshot carries the same facility more than once (Bhopal returned
        Aarambh Clinic twice at 4.84 km), and the two live sources give one
        clinic slightly different coordinates, so matching on an exact position
        is not enough.
        """
        kept: List[Dict[str, Any]] = []
        for clinic in clinics:
            duplicate = False
            for other in kept:
                if other["name"].strip().lower() != clinic["name"].strip().lower():
                    continue
                if calculate_haversine_distance(
                    other["lat"], other["lon"], clinic["lat"], clinic["lon"]
                ) < 0.5:
                    duplicate = True
                    break
            if not duplicate:
                kept.append(clinic)
        return kept

    def _with_snapshot_fill(
        self,
        clinics: List[Dict[str, Any]],
        source: str,
        attribution: str,
        radius_km: float,
        lat: float,
        lon: float,
        radius: float,
    ) -> ClinicSearchResult:
        """Top a thin answer up from the bundled snapshot, inside its coverage.

        A live source that knows five clinics at 50 km is not the whole area:
        Geoapify knows two where OpenStreetMap knows five, and the snapshot holds
        the rest of the mapped ones. Nothing already answered is replaced; the
        snapshot only adds what is missing, matched by name and coordinates, and
        the added rows say where they came from.
        """
        if len(clinics) >= SNAPSHOT_FILL_BELOW or not clinic_dataset.covers(lat, lon):
            return ClinicSearchResult(
                clinics=clinics, source=source, attribution=attribution, radius_km=radius_km
            )
        dataset = clinic_dataset.get_dataset()
        bundled = dataset.search(lat, lon, radius, MAX_RESULTS)
        if not bundled:
            return ClinicSearchResult(
                clinics=clinics, source=source, attribution=attribution, radius_km=radius_km
            )

        # The two sources give the same clinic slightly different coordinates, so
        # matching on name and an exact position leaves a duplicate. A row is the
        # same clinic when the name matches and the two points are within 500 m.
        def same(a, b):
            if a["name"].strip().lower() != b["name"].strip().lower():
                return False
            return calculate_haversine_distance(a["lat"], a["lon"], b["lat"], b["lon"]) < 0.5

        rows = list(clinics)
        added = 0
        for clinic in bundled:
            if any(same(clinic, existing) for existing in rows):
                continue
            row = dict(clinic)
            row["from_snapshot"] = True
            rows.append(row)
            added += 1
        if not added:
            return ClinicSearchResult(
                clinics=clinics, source=source, attribution=attribution, radius_km=radius_km
            )
        rows = sorted(
            self._dedup(rows),
            key=lambda c: (
                not (c["is_dermatology"] or c.get("category") == "Skin clinic"),
                c["distance_km"],
            ),
        )[:MAX_RESULTS]
        return ClinicSearchResult(
            clinics=rows,
            source=source,
            attribution=attribution,
            radius_km=radius,
            snapshot=dataset.snapshot,
        )

    @staticmethod
    def _tier_deadline(deadline: Optional[float], share_seconds: float) -> Optional[float]:
        """When one tier has to stop: its share, never past the whole request."""
        if deadline is None:
            return None
        return min(deadline, time.monotonic() + share_seconds)

    def _geoapify_ladder(
        self, lat: float, lon: float, radii: List[float], deadline: Optional[float] = None
    ) -> Optional[ClinicSearchResult]:
        """Geoapify across the widening ladder.

        Returns None when it could not answer at all, and an empty result when it
        answered and knows of nothing. The two are different facts and the caller
        treats them differently. `deadline` bounds the whole request, so the
        worldwide tier only ever gets its own share of it.
        """
        if not geoapify_provider.is_configured():
            # Not an exception: the caller falls through to the live tier. It is
            # logged, because a deployment missing GEOAPIFY_API_KEY used to look
            # exactly like an area with no clinics anywhere in the world.
            logger.warning(
                "Geoapify is not configured (GEOAPIFY_API_KEY unset), so the worldwide clinic tier is skipped"
            )
            return None
        tier_deadline = self._tier_deadline(deadline, GEOAPIFY_TIER_SECONDS)
        best = None
        answered_empty = False
        for radius in radii:
            try:
                clinics = geoapify_provider.search(
                    lat, lon, radius, MAX_RESULTS, deadline=tier_deadline
                )
            except geoapify_provider.GeoapifyError as exc:
                logger.warning("Geoapify failed at %s km (%s): %s", radius, exc.reason, exc)
                if best is not None:
                    return best
                if answered_empty:
                    # It answered at a smaller radius; a failure widening
                    # is not "could not answer at all" and must not turn
                    # an empty area into a 503 (UET Lahore, 2026-12-23).
                    return ClinicSearchResult(
                        clinics=[],
                        source=SOURCE_GEOAPIFY,
                        attribution=geoapify_provider.ATTRIBUTION,
                        radius_km=radius,
                    )
                return None
            if not clinics:
                answered_empty = True
            if clinics:
                best = ClinicSearchResult(
                    clinics=clinics,
                    source=SOURCE_GEOAPIFY,
                    attribution=geoapify_provider.ATTRIBUTION,
                    radius_km=radius,
                )
                # Any neighbourhood answer stands; the live tier tops a
                # thin list up. Widening here re-ran every pass at 25 and
                # 50 km and timed the function out.
                return best
        if best is not None:
            return best
        return ClinicSearchResult(
            clinics=[],
            source=SOURCE_GEOAPIFY,
            attribution=geoapify_provider.ATTRIBUTION,
            radius_km=radii[-1],
        )

    def _live(
        self, lat: float, lon: float, radius_km: float, deadline: Optional[float] = None
    ) -> Tuple[List[Dict[str, Any]], Optional[str]]:
        """Overpass at one radius: the places it found, and why it failed if it did."""
        try:
            return (
                self.search_clinics(lat=lat, lon=lon, radius_km=radius_km, deadline=deadline),
                None,
            )
        except ClinicSearchError as exc:
            logger.warning("Overpass could not answer (%s): %s", exc.reason, exc)
            return [], exc.reason

    def _live_ladder(
        self, lat: float, lon: float, radii: List[float], deadline: Optional[float] = None
    ) -> Tuple[List[Dict[str, Any]], Optional[str], float]:
        """Overpass from the neighbourhood radius outward.

        Asking a busy public instance for 50 km first is the heaviest query
        and the likeliest to be refused; 10 km answers far more often, and a
        thin answer widens. Returns places, failure reason, radius used.
        """
        best: List[Dict[str, Any]] = []
        failure: Optional[str] = None
        used = radii[-1]
        for radius in radii:
            places, failure = self._live(lat, lon, radius, deadline)
            if places:
                best, used = places, radius
                if len(places) >= MAX_RESULTS:
                    return best, None, used
            elif best:
                # A wider query failed but the neighbourhood answer stands.
                return best, None, used
            elif failure:
                # The mirrors could not answer at this radius; asking them
                # a heavier 50 km question only burns the deadline.
                return best, failure, radius
        return best, failure, used

    def search(self, lat: float, lon: float, radius_km: float = 25.0) -> ClinicSearchResult:
        """Two sources everywhere, and an empty answer is never final.

        Inside India the live OpenStreetMap tier goes first, because that is where
        the dermatology data for Indian clinics lives; outside India Geoapify goes
        first, because its coverage is better there. Inside India a bundled dated
        snapshot sits behind both live sources as a cache, so a public Overpass
        instance at capacity does not empty the page; it is never asked first and
        never used outside its coverage. Whichever answers first with
        something wins. When the first source answers EMPTY, the second one is
        always asked before the visitor is told there is nothing near them: an
        empty answer from one source is a claim, not a fact. When both come back
        empty the page offers the map instead, and when one could not answer at
        all the result says so with the reason, so a source outage never reads as
        "no skin doctors here".

        One radius goes out per request (the page asks for the widest the API
        allows); there is no widening ladder, and the response says which radius
        the list came from. Every tier shares one request deadline, so a slow
        source cannot spend the whole request on its own.
        """
        requested = min(max(1.0, float(radius_km)), 50.0)
        radii = [requested]
        widest = requested
        india = in_india(lat, lon)
        # Every tier below shares this one deadline, so no single slow source
        # can spend the serverless function's whole limit on its own.
        deadline = time.monotonic() + CLINIC_BUDGET_SECONDS

        if india:
            live, live_failure, live_radius = self._live_ladder(lat, lon, radii, deadline)
            if live:
                return self._with_snapshot_fill(
                    live, SOURCE_LIVE, LIVE_ATTRIBUTION, live_radius, lat, lon, widest
                )
            geo = self._geoapify_ladder(lat, lon, radii, deadline)
            if geo and geo.clinics:
                return self._with_snapshot_fill(
                    geo.clinics, SOURCE_GEOAPIFY, geoapify_provider.ATTRIBUTION,
                    geo.radius_km, lat, lon, widest,
                )
            # Both live sources have had their turn. The snapshot is the cache
            # behind them: it is a dated copy, so it only speaks when neither
            # live source could give a list.
            if clinic_dataset.covers(lat, lon):
                dataset = clinic_dataset.get_dataset()
                for radius in radii:
                    bundled = self._dedup(dataset.search(lat, lon, radius, MAX_RESULTS))
                    if bundled:
                        return ClinicSearchResult(
                            clinics=bundled,
                            source=SOURCE_SNAPSHOT,
                            attribution=dataset.attribution,
                            radius_km=radius,
                            snapshot=dataset.snapshot,
                        )
            if geo is None and live_failure:
                # Neither live source answered: that is an outage, and the route
                # turns it into a 503 with the reason instead of an empty list.
                raise ClinicSearchError("no source could answer", live_failure)
            return ClinicSearchResult(
                clinics=[],
                source=SOURCE_GEOAPIFY if geo is not None else SOURCE_LIVE,
                attribution=geoapify_provider.ATTRIBUTION if geo is not None else LIVE_ATTRIBUTION,
                radius_km=widest,
                unconfirmed=live_failure,
            )

        geo = self._geoapify_ladder(lat, lon, radii, deadline)
        if geo and len(geo.clinics) >= MAX_RESULTS:
            return geo
        # A sparse Geoapify answer is not the whole area: around Gulberg,
        # Lahore it knows two clinics 21 km away while OpenStreetMap knows
        # the neighbourhood ones. Ask the live tier too and merge, nearest
        # dermatologists first, instead of letting the thin list stand.
        live, live_failure, live_radius = self._live_ladder(lat, lon, radii, deadline)
        if live:
            merged = {}
            for clinic in (geo.clinics if geo else []) + live:
                key = (clinic["name"].strip().lower(),
                       round(clinic["lat"], 3), round(clinic["lon"], 3))
                merged.setdefault(key, clinic)
            clinics = sorted(
                merged.values(),
                key=lambda c: (
                    not (c["is_dermatology"] or c.get("category") == "Skin clinic"),
                    c["distance_km"],
                ),
            )[:MAX_RESULTS]
            return ClinicSearchResult(
                clinics=clinics,
                source=SOURCE_GEOAPIFY if geo and geo.clinics else SOURCE_LIVE,
                attribution=geoapify_provider.ATTRIBUTION if geo and geo.clinics else LIVE_ATTRIBUTION,
                radius_km=max(live_radius, geo.radius_km if geo else 0),
            )
        if geo and geo.clinics:
            return geo
        if geo is None and live_failure:
            raise ClinicSearchError("no source could answer", live_failure)
        if geo is not None:
            # Geoapify answered empty. That stands as a real empty answer only if
            # the live tier answered too; if it failed, the empty list is
            # unconfirmed and the page must not claim the area has nothing.
            return ClinicSearchResult(
                clinics=[],
                source=SOURCE_GEOAPIFY,
                attribution=geoapify_provider.ATTRIBUTION,
                radius_km=widest,
                unconfirmed=live_failure,
            )
        # Geoapify could not answer either, so this is an outage, not an empty area.
        return ClinicSearchResult(
            clinics=[],
            source=SOURCE_LIVE,
            attribution=LIVE_ATTRIBUTION,
            radius_km=widest,
            unconfirmed=live_failure,
        )

    def search_clinics(
        self, lat: float, lon: float, radius_km: float = 10.0, deadline: Optional[float] = None
    ) -> List[Dict[str, Any]]:
        """Live Overpass search: up to MAX_RESULTS places, dermatology providers first.

        Raises ClinicSearchError when no mirror could answer the dermatology query.
        A failure of the optional fill query does not fail the search: a short list
        of real dermatologists beats no list at all. `deadline` is the clinic
        request's deadline, so the mirrors stop when the request runs out of time.
        """
        radius_m = int(min(max(1.0, float(radius_km)), 50.0) * 1000)
        cache_key = (round(float(lat), 3), round(float(lon), 3), radius_m)
        now = time.monotonic()
        with self._cache_lock:
            hit = self._cache.get(cache_key)
            if hit and now - hit[0] < CACHE_TTL_SECONDS:
                return [dict(p) for p in hit[1]]

        seen: Set[Tuple[str, float, float]] = set()
        places = self._collect(
            self._query(self._build_dermatology_query(lat, lon, radius_m), deadline), lat, lon, seen
        )

        if len(places) < MAX_RESULTS:
            try:
                fill = self._collect(
                    self._query(self._build_fill_query(lat, lon, radius_m), deadline), lat, lon, seen
                )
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
