"""Bundled skin-clinic snapshot, searched in-process.

The live Overpass API is free and public, which means it is also rate limited,
often at capacity, and occasionally answering with an HTML error page instead of
data. For a country we can bundle, that is a needless dependency: the India
snapshot below answers in microseconds, cannot be down during a demo, and needs
no key.

The data is a snapshot, not a live feed. That is said on the page next to the
attribution, and the snapshot date travels in the response.

Source:  https://data.humdata.org/dataset/hotosm_ind_health_facilities
Licence: Open Database License (ODbL-1.0), (c) OpenStreetMap contributors
"""

import bisect
import gzip
import json
import logging
import math
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

logger = logging.getLogger("dermassist.clinic_dataset")

DATA_PATH = Path(__file__).resolve().parents[2] / "data" / "india_health_facilities.json.gz"

# Coarse bounds, used only as a fast reject before the real border test.
INDIA_BOUNDS = {
    "lat_min": 6.5,
    "lat_max": 37.5,
    "lon_min": 68.0,
    "lon_max": 97.5,
}

KM_PER_DEGREE_LAT = 111.0

_lock = threading.Lock()
_dataset: Optional["ClinicDataset"] = None


def calculate_distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in kilometres."""
    radius = 6371.0
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = (
        math.sin(dlat / 2.0) ** 2
        + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(dlon / 2.0) ** 2
    )
    return round(radius * 2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a)), 2)


def _in_ring(lon: float, lat: float, ring: Sequence[Sequence[float]]) -> bool:
    """Ray casting, the usual even-odd point-in-polygon test."""
    inside = False
    count = len(ring)
    j = count - 1
    for i in range(count):
        xi, yi = ring[i]
        xj, yj = ring[j]
        if (yi > lat) != (yj > lat):
            x_cross = (xj - xi) * (lat - yi) / (yj - yi) + xi
            if lon < x_cross:
                inside = not inside
        j = i
    return inside


def covers(lat: float, lon: float) -> bool:
    """True when the bundled snapshot can answer for this point.

    Tested against the country outline the export was clipped to, not a
    rectangle: a rectangle would also claim Lahore, Kathmandu and Dhaka, and
    those belong to the live tier.
    """
    if not (
        INDIA_BOUNDS["lat_min"] <= lat <= INDIA_BOUNDS["lat_max"]
        and INDIA_BOUNDS["lon_min"] <= lon <= INDIA_BOUNDS["lon_max"]
    ):
        return False
    rings = get_dataset().coverage
    if not rings:
        return True  # no outline stored: fall back to the coarse bounds
    return any(_in_ring(lon, lat, ring) for ring in rings)


class ClinicDataset:
    """Rows are [name, lat, lon, address, category, match_rank] for dermatology
    and [name, lat, lon, category] for the general tier. match_rank 0 means the
    OSM tags or the name really say skin; 1 means the name only says "laser",
    which is often an eye centre, so those rank behind the rest."""

    def __init__(self, payload: Dict[str, Any]) -> None:
        self.snapshot: str = payload.get("snapshot", "")
        self.attribution: str = payload.get("attribution", "© OpenStreetMap contributors, ODbL 1.0")
        self.license: str = payload.get("license", "ODbL-1.0")
        self.source: str = payload.get("source", "")
        self.dermatology: List[Sequence[Any]] = payload.get("dermatology", [])
        self.general: List[Sequence[Any]] = payload.get("general", [])
        self.coverage: List[List[Sequence[float]]] = payload.get("coverage") or []
        # Latitude-sorted views so a radius query only touches its own band.
        self._derm_rows = sorted(self.dermatology, key=lambda row: row[1])
        self._derm_lats = [row[1] for row in self._derm_rows]
        self._gen_rows = sorted(self.general, key=lambda row: row[1])
        self._gen_lats = [row[1] for row in self._gen_rows]

    # ---------------------------------------------------------------- internals

    def _band(self, rows, lats, lat: float, radius_km: float):
        span = radius_km / KM_PER_DEGREE_LAT
        start = bisect.bisect_left(lats, lat - span)
        end = bisect.bisect_right(lats, lat + span)
        return rows[start:end]

    def _nearby(self, lat: float, lon: float, radius_km: float) -> Tuple[List, List]:
        derm, general = [], []
        lon_span = radius_km / (KM_PER_DEGREE_LAT * max(0.05, math.cos(math.radians(lat))))
        for row in self._band(self._derm_rows, self._derm_lats, lat, radius_km):
            if abs(row[2] - lon) > lon_span:
                continue
            distance = calculate_distance_km(lat, lon, row[1], row[2])
            if distance <= radius_km:
                derm.append((row[5] if len(row) > 5 else 0, distance, row))
        for row in self._band(self._gen_rows, self._gen_lats, lat, radius_km):
            if abs(row[2] - lon) > lon_span:
                continue
            distance = calculate_distance_km(lat, lon, row[1], row[2])
            if distance <= radius_km:
                general.append((distance, row))
        derm.sort(key=lambda item: (item[0], item[1]))
        general.sort(key=lambda item: item[0])
        return derm, general

    @staticmethod
    def _clinic(distance: float, row: Sequence[Any], is_dermatology: bool) -> Dict[str, Any]:
        name, lat, lon = row[0], row[1], row[2]
        if is_dermatology:
            address, category = row[3], row[4]
        else:
            address, category = None, row[3]
        return {
            "name": name,
            "lat": lat,
            "lon": lon,
            "distance_km": distance,
            "address": address,
            "phone": None,
            "category": category if is_dermatology else str(category).replace("_", " ").title(),
            "is_dermatology": is_dermatology,
            "directions_url": f"https://www.google.com/maps/dir/?api=1&destination={lat},{lon}",
        }

    # ------------------------------------------------------------------- public

    def search(self, lat: float, lon: float, radius_km: float, limit: int) -> List[Dict[str, Any]]:
        """Dermatology providers first, nearest first, then general clinics filling
        whatever slots are left. Never raises: an empty list is a real answer."""
        derm, general = self._nearby(lat, lon, radius_km)
        clinics = [self._clinic(distance, row, True) for _rank, distance, row in derm[:limit]]
        if len(clinics) < limit:
            clinics.extend(self._clinic(d, row, False) for d, row in general[: limit - len(clinics)])
        return clinics


def get_dataset() -> ClinicDataset:
    """Load the snapshot once, on first use."""
    global _dataset
    if _dataset is None:
        with _lock:
            if _dataset is None:
                if not DATA_PATH.exists():
                    raise FileNotFoundError(
                        f"Bundled clinic dataset missing at {DATA_PATH}. "
                        "Run scripts/build_clinic_dataset.py to regenerate it."
                    )
                with gzip.open(DATA_PATH, "rb") as handle:
                    payload = json.loads(handle.read().decode("utf-8"))
                _dataset = ClinicDataset(payload)
                logger.info(
                    "Clinic dataset loaded: %s dermatology, %s general, snapshot %s",
                    len(_dataset.dermatology), len(_dataset.general), _dataset.snapshot,
                )
    return _dataset


def search(lat: float, lon: float, radius_km: float, limit: int) -> List[Dict[str, Any]]:
    return get_dataset().search(lat, lon, radius_km, limit)
