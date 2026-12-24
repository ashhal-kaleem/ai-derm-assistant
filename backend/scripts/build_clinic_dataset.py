"""Build a bundled skin-clinic dataset from a HOT OSM health-facilities export.

One bundle per country, listed in COUNTRIES below. Sources:
    https://data.humdata.org/dataset/hotosm_ind_health_facilities
    https://data.humdata.org/dataset/hotosm_pak_health_facilities
Licence:  Open Database License (ODbL-1.0), (c) OpenStreetMap contributors

Usage:
    python3 scripts/build_clinic_dataset.py --country pak \
        /path/to/health_facilities.geojson [geoBoundaries-PAK-ADM0_simplified.geojson] \
        [--source URL] [--snapshot YYYY-MM-DD] [--extracted-at ISO8601]

`--source`, `--snapshot` and `--extracted-at` override the country defaults, for
a bundle built from a different export (a direct Overpass extraction, say) than
the one in COUNTRIES.

The second file is the country outline from geoBoundaries (gbOpen ADM0, the same
boundary the HOT export was clipped to). It is simplified and stored in the
output so a point can be tested against the real border instead of a rectangle
that would also claim a neighbour's cities.

Writes data/<country>_health_facilities.json.gz. Re-run it when the export is
refreshed, then update the country's SNAPSHOT in COUNTRIES and the README.
"""
import gzip
import json
import math
import re
import sys
from pathlib import Path

ATTRIBUTION = "© OpenStreetMap contributors, ODbL 1.0"
DATA_DIR = Path(__file__).resolve().parent.parent / "data"

# Which countries ship as a bundle. `snapshot` is the date of the export the
# bundle was built from, and it travels in the API response.
COUNTRIES = {
    "ind": {
        "code": "in",
        "name": "India",
        "snapshot": "2026-10-09",
        "source": "https://data.humdata.org/dataset/hotosm_ind_health_facilities",
        "out": "india_health_facilities.json.gz",
    },
    "pak": {
        "code": "pk",
        "name": "Pakistan",
        "snapshot": "2026-12-03",
        "source": "https://data.humdata.org/dataset/hotosm_pak_health_facilities",
        "out": "pakistan_health_facilities.json.gz",
    },
}

# Name words that mark a skin practice when the OSM tags say nothing. The eye
# and laser-surgery false positives this lets in are a known cost of having no
# better tag; the tag matches are listed first in the output.
NAME_RE = re.compile(r"derma|skin|lazer|laser|cosmet|aesthet|esthe|tricolog", re.I)
# A name that only says "laser" is often an eye or LASIK centre, so those rows
# are kept but ranked behind the ones whose tags or names really say skin.
STRONG_NAME_RE = re.compile(r"derma|skin|cosmet|aesthet|esthe|tricolog", re.I)

# The fill tier is for providers who plausibly treat skin, not for every
# hospital near the visitor. An eye hospital or a nursing home is not a skin
# clinic, and a long wrong list is worse than a short honest one.
SKIN_SURGERY_RE = re.compile(r"plastic|cosmetic|cosmetolog|reconstructive|aesthet", re.I)
GENERAL_PRACTICE_RE = re.compile(
    r"general (practice|physician|medicine)|family (clinic|doctor|practice)|primary (care|health)", re.I
)
# A dental practice that also advertises cosmetics is not a dermatologist: the
# "cosmet" name match pulls in "Al Mairah Dental and Cosmetics Clinic" and
# "Sherwani Dental Associates". Only a name that also says skin, derma,
# venereology or trichology survives the dental check.
DENTAL_RE = re.compile(r"dental|dentist|orthodont|periodont|endodont|prosthodont|\boral\b", re.I)
SKIN_WORD_RE = re.compile(r"skin|derma|venereolog|tricolog", re.I)
# "Laser Vision Centre" and "LASIK" are eye centres that happen to say laser;
# a skin app must not badge them as dermatologists.
EYE_LASER_RE = re.compile(r"vision|lasik|\beye\b|ophthalm|netra|sight", re.I)
NOT_SKIN_RE = re.compile(
    r"\beye\b|ophthalm|netra|dental|dentist|homeo|ayurved|unani|siddha|nursing home|physiotherap"
    r"|veterinar|blood bank|laborator|pharmac|diagnostic|maternity|child",
    re.I,
)
# A shop that sells medicine is not a clinic, and neither is a lab, an imaging
# centre or an optician. "Sudais Medical store" in Quetta was the only row within
# 50 km and the page listed it as a skin clinic.
EXCLUDE_ALWAYS_RE = re.compile(
    r"medical store|medical shop|medicos|pharmac|chemist|druggist|drug house|drug store"
    r"|diagnostic|pathlab|path lab|laborator|\bx-?ray\b|scan cent|imaging|blood bank"
    r"|ambulance|optical|optician",
    re.I,
)
# The fill tier is only for providers whose name actually says they treat skin:
# a general hospital or a family clinic with no skin signal is not a skin clinic.
SKIN_SIGNAL_RE = re.compile(
    r"skin|derma|venereolog|tricolog|\bhair\b|laser|aesthet|cosmetolog|cosmetic",
    re.I,
)
CLINIC_KINDS = {"clinic", "doctor", "doctors", "hospital", "centre", "health_post", "dentist"}


def centroid(geom):
    """Representative point for a point, polygon, multipolygon or line."""
    kind = geom.get("type")
    coords = geom.get("coordinates")
    if kind == "Point":
        return coords[1], coords[0]

    def ring_avg(ring):
        pts = ring[:-1] if len(ring) > 1 and ring[0] == ring[-1] else ring
        return (sum(p[1] for p in pts) / len(pts), sum(p[0] for p in pts) / len(pts))

    if kind == "Polygon":
        return ring_avg(coords[0])
    if kind == "MultiPolygon":
        return ring_avg(max(coords, key=lambda poly: len(poly[0]))[0])
    if kind == "LineString":
        return ring_avg(coords)
    return None


def address(props):
    if props.get("addr_full"):
        return props["addr_full"].strip()
    bits = []
    for key in ("addr_city", "adm3_name", "adm2_name", "adm1_name"):
        value = (props.get(key) or "").strip()
        if value and value.lower() not in [b.lower() for b in bits]:
            bits.append(value)
    return ", ".join(bits)


def simplify(ring, tolerance=0.02):
    """Douglas-Peucker, enough to keep the coastline and the border shape."""
    if len(ring) < 4:
        return ring

    def distance_to_line(pt, start, end):
        (x, y), (x1, y1), (x2, y2) = pt, start, end
        if (x1, y1) == (x2, y2):
            return math.hypot(x - x1, y - y1)
        num = abs((y2 - y1) * x - (x2 - x1) * y + x2 * y1 - y2 * x1)
        return num / math.hypot(y2 - y1, x2 - x1)

    stack = [(0, len(ring) - 1)]
    keep = {0, len(ring) - 1}
    while stack:
        first, last = stack.pop()
        best, index = 0.0, None
        for i in range(first + 1, last):
            d = distance_to_line(ring[i], ring[first], ring[last])
            if d > best:
                best, index = d, i
        if index is not None and best > tolerance:
            keep.add(index)
            stack.append((first, index))
            stack.append((index, last))
    return [ring[i] for i in sorted(keep)]


def coverage_rings(path, min_area=0.02):
    """Country outline as a short list of rings, small islands dropped."""
    data = json.loads(Path(path).read_text())
    geometry = data["features"][0]["geometry"]
    polygons = geometry["coordinates"] if geometry["type"] == "MultiPolygon" else [geometry["coordinates"]]
    rings = []
    for polygon in polygons:
        exterior = polygon[0]
        area = 0.0
        for i in range(len(exterior) - 1):
            x1, y1 = exterior[i]
            x2, y2 = exterior[i + 1]
            area += x1 * y2 - x2 * y1
        if abs(area) / 2.0 < min_area:
            continue
        simplified = simplify(exterior)
        rings.append([[round(x, 4), round(y, 4)] for x, y in simplified])
    return rings


def main(country: str, path, boundary_path=None, source=None, snapshot=None, extracted_at=None,
         osm_base=None):
    if country not in COUNTRIES:
        raise SystemExit(f"unknown country {country!r}; known: {', '.join(sorted(COUNTRIES))}")
    config = COUNTRIES[country]
    out = DATA_DIR / config["out"]
    data = json.loads(Path(path).read_text())
    derm, general = [], []
    dental_dropped: list = []
    for feature in data["features"]:
        props = feature.get("properties") or {}
        point = centroid(feature["geometry"])
        if not point:
            continue
        lat, lon = point
        name = (props.get("name") or props.get("name_en") or props.get("name_latin")
                or props.get("name_hi") or props.get("name_ur") or "").strip()
        if not name:
            continue  # a clinic with no name cannot be shown or called
        healthcare = (props.get("healthcare") or "").strip().lower()
        amenity = (props.get("amenity") or "").strip().lower()
        speciality = (props.get("healthcare_speciality") or "").strip().lower()
        kind = healthcare if healthcare in CLINIC_KINDS else amenity
        if kind not in CLINIC_KINDS:
            kind = amenity or healthcare or "health facility"
        tagged = healthcare == "dermatology" or "dermatolog" in speciality
        named = bool(NAME_RE.search(name)) and kind in {"clinic", "doctor", "doctors", "hospital"}
        if named and not tagged and EYE_LASER_RE.search(name):
            named = False  # an eye or laser-vision centre, not a skin practice
        if (tagged or named) and EXCLUDE_ALWAYS_RE.search(name):
            # A shop or a lab is never a dermatologist, whatever its tags say.
            continue
        if (tagged or named) and DENTAL_RE.search(name) and not SKIN_WORD_RE.search(name):
            # A dental practice is not a dermatologist, whether it is tagged
            # dermatology or only says "cosmetics"; a name that also says skin,
            # derma, venereology or trichology stays. Only rows that would
            # otherwise have been listed are counted.
            dental_dropped.append(name)
            continue
        if tagged or named:
            strong = tagged or bool(STRONG_NAME_RE.search(name))
            derm.append([name, round(lat, 5), round(lon, 5), address(props) or None, kind, 0 if strong else 1])
        elif kind in {"clinic", "doctor", "doctors", "hospital"}:
            if NOT_SKIN_RE.search(name) or NOT_SKIN_RE.search(speciality):
                continue
            if EXCLUDE_ALWAYS_RE.search(name) or not SKIN_SIGNAL_RE.search(name):
                # A medical store, a lab, or a name with no skin signal at all:
                # the fill tier exists to add skin providers, not to pad a list.
                continue
            if SKIN_SURGERY_RE.search(name) or SKIN_SURGERY_RE.search(speciality):
                general.append([name, round(lat, 5), round(lon, 5), "Plastic surgery"])
            elif kind in {"clinic", "doctor", "doctors"} and (
                speciality == "general" or GENERAL_PRACTICE_RE.search(name)
            ):
                general.append([name, round(lat, 5), round(lon, 5), "General practice"])

    derm.sort(key=lambda row: (row[5], row[1], row[2]))
    general.sort(key=lambda row: (row[1], row[2]))
    payload = {
        "country": config["code"],
        "snapshot": snapshot or config["snapshot"],
        "coverage": coverage_rings(boundary_path) if boundary_path else None,
        "attribution": ATTRIBUTION,
        "license": "ODbL-1.0",
        "source": source or config["source"],
        "extracted_at": extracted_at,
        # How many features the export carried before any filtering: the
        # completeness claim is checkable against this later.
        "raw_features": len(data["features"]),
        "osm_base": osm_base,
        # [name, lat, lon, address, category, match_rank] where rank 0 is tagged
        # or named for skin, and 1 is a "laser" name that may be an eye centre.
        "dermatology": derm,
        # [name, lat, lon, category]
        "general": general,
    }
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    out.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(out, "wb", compresslevel=9) as handle:
        handle.write(raw)
    if payload["coverage"]:
        print(f"coverage rings:    {len(payload['coverage'])} "
              f"({sum(len(r) for r in payload['coverage'])} points)")
    print(f"features in export: {len(data['features'])}")
    print(f"dermatology tier:  {len(derm)}")
    print(f"general tier:      {len(general)}")
    print(f"dental false +ves dropped from dermatology: {len(dental_dropped)}")
    for dropped in dental_dropped[:10]:
        print(f"  - {dropped}")
    print(f"raw json:          {len(raw)/1e6:.2f} MB")
    print(f"gzipped:           {out.stat().st_size/1e6:.2f} MB -> {out}")


if __name__ == "__main__":
    country = "ind"
    options = {"source": None, "snapshot": None, "extracted_at": None, "osm_base": None}
    positional = []
    argv = sys.argv[1:]
    index = 0
    while index < len(argv):
        arg = argv[index]
        if arg.startswith("--"):
            key = arg[2:].replace("-", "_")
            if key == "country":
                country = argv[index + 1]
            elif key in options:
                options[key] = argv[index + 1]
            else:
                raise SystemExit(f"unknown option {arg}")
            index += 2
            continue
        positional.append(arg)
        index += 1
    main(
        country,
        positional[0] if positional else "health_facilities.geojson",
        positional[1] if len(positional) > 1 else None,
        **options,
    )
