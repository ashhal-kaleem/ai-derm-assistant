"""Geoapify Places: the worldwide live tier.

Geoapify is a Places API over OpenStreetMap-derived data with a free plan that
works in production (3,000 credits a day, one credit per 20 places returned).
It is the places source for every coordinate, and it is inert when
GEOAPIFY_API_KEY is unset: the search then falls through to Overpass.

Docs: https://apidocs.geoapify.com/docs/places/
Request used: GET https://api.geoapify.com/v2/places with
  categories  healthcare.clinic_or_praxis.dermatology, then
              healthcare.clinic_or_praxis,healthcare.hospital for the fill
  filter      circle:lon,lat,radiusMetres   (limit results to the radius)
  bias        proximity:lon,lat             (so the response carries distance)
  limit       up to MAX_RESULTS
  lang        en
  apiKey      the key

Attribution: OSM attribution is always required and Geoapify attribution is
required on the free plan ("Powered by Geoapify" as a follow link near the
information shown). The frontend renders both for this tier.
"""

import json
import logging
from concurrent.futures import ThreadPoolExecutor
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional

from src.core.config import get_settings, is_real_secret

logger = logging.getLogger("dermassist.geoapify")

PLACES_URL = "https://api.geoapify.com/v2/places"
DERM_CATEGORIES = "healthcare.clinic_or_praxis.dermatology"
FILL_CATEGORIES = "healthcare.clinic_or_praxis,healthcare.hospital"
# A dense-city dermatology query measured 15.9 s against Geoapify; at 8 s it
# timed out, the search silently widened, and London came back as one clinic.
TIMEOUT_SECONDS = 15.0  # parallel passes share this budget; see search()
RETRY_AFTER_SECONDS = 1.2
# Why a request failed, in the same vocabulary the Overpass tier uses.
REASON_BUSY = "busy"
REASON_BROKEN = "broken"
SOURCE = "geoapify"
ATTRIBUTION = "© OpenStreetMap contributors, ODbL 1.0"
# The fill pass exists for providers who plausibly treat skin. Geoapify's
# categories cannot prove that (a hospital is a hospital), so the name has to
# say so, and the things that clearly are not skin care are dropped.
FILL_RELEVANT_RE = re.compile(
    r"plastic|cosmetic|cosmetolog|reconstructive|aesthet|general practice|general physician"
    r"|family (clinic|doctor|practice)|primary (care|health)"
    # A skin clinic is often tagged as a plain clinic with the speciality only in
    # the name ("Skin & Hair Clinic"), so it never appears under the dermatology
    # category. Without these words the fill pass drops exactly those places.
    r"|skin|derma|cutaneous|tricholog",
    re.I,
)
NOT_SKIN_RE = re.compile(
    r"\beye\b|ophthalm|netra|dental|dentist|homeo|ayurved|unani|siddha|nursing home"
    r"|physiotherap|veterinar|blood bank|laborator|pharmac|diagnostic|endoscop|maternity|child",
    re.I,
)


class GeoapifyError(RuntimeError):
    """The provider could not answer.

    `reason` says whether waiting would help ("busy": a timeout, a rate limit, a
    server error) or not ("broken": a rejected request). The caller surfaces it
    rather than treating a failed call as an empty result.
    """

    def __init__(self, message: str, reason: str = REASON_BROKEN) -> None:
        super().__init__(message)
        self.reason = reason


def is_configured() -> bool:
    """True only when a real key is configured; placeholders count as unset."""
    return is_real_secret(get_settings().GEOAPIFY_API_KEY)


def _distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    import math

    radius = 6371.0
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = (
        math.sin(dlat / 2.0) ** 2
        + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(dlon / 2.0) ** 2
    )
    return round(radius * 2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a)), 2)


def _request(categories: str, lat: float, lon: float, radius_m: int, limit: int, key: str,
             name: Optional[str] = None, timeout: float = TIMEOUT_SECONDS) -> List[Dict[str, Any]]:
    params = {
        "categories": categories,
        "filter": f"circle:{lon},{lat},{int(radius_m)}",
        "bias": f"proximity:{lon},{lat}",
        "limit": str(int(limit)),
        "lang": "en",
        "apiKey": key,
    }
    if name:
        # Partial-name match inside the circle: finds the skin clinic whose
        # OSM category is a plain clinic, which the category passes miss.
        params["name"] = name
    url = PLACES_URL + "?" + urllib.parse.urlencode(params)
    try:
        try:
            with urllib.request.urlopen(url, timeout=timeout) as response:
                raw = response.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            if exc.code == 429:
                # The free plan rate-limits bursts; one short retry is enough.
                time.sleep(RETRY_AFTER_SECONDS)
                with urllib.request.urlopen(url, timeout=timeout) as response:
                    raw = response.read().decode("utf-8")
            else:
                raise
    except urllib.error.HTTPError as exc:
        reason = REASON_BUSY if exc.code in (429, 500, 502, 503, 504) else REASON_BROKEN
        raise GeoapifyError(f"HTTP {exc.code} from Geoapify", reason) from exc
    except Exception as exc:  # noqa: BLE001 - network layer, any failure means "no live answer"
        # A socket timeout on a slow but healthy query is a busy source, not a
        # broken one: waiting would have helped.
        raise GeoapifyError(f"Geoapify request failed: {exc}", REASON_BUSY) from exc
    try:
        payload = json.loads(raw)
    except ValueError as exc:
        raise GeoapifyError("Geoapify returned a non-JSON body", REASON_BROKEN) from exc
    if not isinstance(payload, dict):
        raise GeoapifyError("Geoapify returned an unexpected payload", REASON_BROKEN)
    return payload.get("features") or []


def _category_label(categories: List[str], is_dermatology: bool) -> str:
    if is_dermatology:
        return "Dermatology"
    for needle, label in (("hospital", "Hospital"), ("clinic_or_praxis", "Clinic")):
        if any(needle in category for category in categories):
            return label
    if categories:
        return str(categories[0]).split(".")[-1].replace("_", " ").title()
    return "Clinic"


def _clinic(feature: Dict[str, Any], lat: float, lon: float) -> Optional[Dict[str, Any]]:
    props = feature.get("properties") or {}
    name = (props.get("name") or props.get("address_line1") or "").strip()
    if not name:
        return None

    p_lat, p_lon = props.get("lat"), props.get("lon")
    if p_lat is None or p_lon is None:
        coords = ((feature.get("geometry") or {}).get("coordinates")) or []
        if len(coords) < 2:
            return None
        p_lon, p_lat = coords[0], coords[1]
    p_lat, p_lon = float(p_lat), float(p_lon)

    distance_m = props.get("distance")
    distance = round(distance_m / 1000.0, 2) if isinstance(distance_m, (int, float)) else _distance_km(lat, lon, p_lat, p_lon)

    address = ", ".join(
        part for part in (props.get("address_line1"), props.get("address_line2")) if part
    ) or props.get("formatted")

    categories = props.get("categories") or []
    # Only Geoapify's own category may badge a place as dermatology. A name that
    # says "skin" is not enough here: a general clinic must never be dressed up
    # as a dermatologist.
    is_derm = any("dermatolog" in str(c) for c in categories)

    raw = ((props.get("datasource") or {}).get("raw")) or {}
    phone = raw.get("phone") or raw.get("contact:phone")

    return {
        "name": name,
        "lat": p_lat,
        "lon": p_lon,
        "distance_km": distance,
        "address": address,
        "phone": phone,
        "category": _category_label(categories, is_derm),
        "is_dermatology": is_derm,
        "directions_url": f"https://www.google.com/maps/dir/?api=1&destination={p_lat},{p_lon}",
    }


def _fill_relevant(name: str) -> bool:
    """True when a fill-tier name plausibly treats skin."""
    if NOT_SKIN_RE.search(name):
        return False
    return bool(FILL_RELEVANT_RE.search(name))


def search(
    lat: float,
    lon: float,
    radius_km: float,
    limit: int = 12,
    deadline: Optional[float] = None,
) -> List[Dict[str, Any]]:
    """Dermatologists first, then general clinics filling the remaining slots.

    Raises GeoapifyError when the provider is unusable (unset key, HTTP error,
    bad payload) so the caller can fall through to the next live tier. A pass
    that times out after another pass already answered is not that: its places
    are kept and the search returns what it found.

    `deadline` is the clinic request's deadline on the time.monotonic clock.
    Each pass may only spend the time that is left, because Geoapify measured
    9.5-15.4 s for a European query on 2026-12-23 and two passes in a row were
    enough to spend the whole serverless function limit.
    """
    key = get_settings().GEOAPIFY_API_KEY
    if not is_real_secret(key):
        raise GeoapifyError("GEOAPIFY_API_KEY is not configured")

    def budget() -> float:
        """Seconds one pass may take: the per-request cap, or what is left of the request."""
        if deadline is None:
            return TIMEOUT_SECONDS
        return min(TIMEOUT_SECONDS, deadline - time.monotonic())

    if budget() <= 1.0:
        # Nothing left to spend: that is "could not answer", never "nothing here".
        raise GeoapifyError("the clinic request ran out of time before Geoapify", REASON_BUSY)

    failures: List[GeoapifyError] = []
    answered = 0

    radius_m = int(min(max(1.0, float(radius_km)), 50.0) * 1000)
    clinics: List[Dict[str, Any]] = []
    seen = set()

    # Pass kinds: "derm" is the dermatology category, "fill" general clinics
    # name-filtered below, "name" a partial-name search for skin/derma places
    # whose category is a plain clinic. In Lahore the category passes know
    # almost nothing (the nearest hit was a dental centre 13 km away) while
    # OSM names the neighbourhood skin clinics plainly, so the name passes
    # are what make "near me" true there.
    #
    # Latency budget: the passes after "derm" run in parallel, so one search
    # costs about two request latencies, not four. Sequential passes plus
    # the widening ladder plus Overpass blew the 60 s function limit live
    # (FUNCTION_INVOCATION_TIMEOUT, 2026-12-23) - do not re-serialise this.
    def collect(kind: str, features: List[Dict[str, Any]]) -> None:
        for feature in features:
            clinic = _clinic(feature, lat, lon)
            if not clinic:
                continue
            if NOT_SKIN_RE.search(clinic["name"]) and not re.search(
                r"skin|derma|cutaneous", clinic["name"], re.I
            ):
                # A dental centre tagged with a dermatology category in OSM
                # is not a dermatologist ("Manji Dental & Healthcare Centre"
                # was the top Lahore result). Name wins over a stray tag.
                continue
            if kind == "fill":
                if not _fill_relevant(clinic["name"]):
                    continue
                if re.search(r"skin|derma|cutaneous", clinic["name"], re.I):
                    # Same ranking tier as the name pass, whichever pass
                    # found it first ("S and S Skincare" sorted last at
                    # 2.6 km behind clinics 11-16 km away).
                    clinic["category"] = "Skin clinic"
            if kind == "name":
                if not re.search(r"skin|derma|cutaneous", clinic["name"], re.I):
                    continue
                # Ranked with the dermatologists (it is a skin clinic) but
                # not badged one: only the category may claim that.
                clinic["category"] = "Skin clinic"
            key_tuple = (clinic["name"].lower(), round(clinic["lat"], 3), round(clinic["lon"], 3))
            if key_tuple in seen:
                continue
            seen.add(key_tuple)
            clinics.append(clinic)

    try:
        collect("derm", _request(DERM_CATEGORIES, lat, lon, radius_m, limit, key, timeout=budget()))
        answered += 1
    except GeoapifyError as exc:
        # A slow or refused category pass must not throw the rest away: around
        # Gulberg, Lahore the dermatology category knows nothing while the name
        # passes find the neighbourhood skin clinics.
        failures.append(exc)
        logger.warning("Geoapify derm pass failed (%s): %s", exc.reason, exc)

    if len(clinics) < 5 and budget() > 1.0:
        jobs = [
            ("fill", lambda: _request(FILL_CATEGORIES, lat, lon, radius_m, 20, key, timeout=budget())),
            ("name", lambda: _request("healthcare", lat, lon, radius_m, 20, key, name="skin", timeout=budget())),
            ("name", lambda: _request("healthcare", lat, lon, radius_m, 20, key, name="derma", timeout=budget())),
        ]
        with ThreadPoolExecutor(max_workers=3) as pool:
            futures = [(kind, pool.submit(job)) for kind, job in jobs]
            for kind, future in futures:
                try:
                    collect(kind, future.result())
                    answered += 1
                except GeoapifyError as exc:
                    # One pass failing (a rejected category, a rate limit)
                    # must not throw away what the other passes found; at
                    # UET a bad name-pass category emptied the whole list.
                    failures.append(exc)
                    logger.warning("Geoapify %s pass failed (%s): %s", kind, exc.reason, exc)

    if not answered:
        # Every pass failed. That is an outage, not an empty area, and the caller
        # decides what to tell the visitor: raising keeps the two apart.
        raise failures[0]

    clinics.sort(key=lambda c: (
        not (c["is_dermatology"] or c["category"] == "Skin clinic"),
        c["distance_km"],
    ))
    return clinics[:limit]
