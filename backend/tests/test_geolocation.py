import io
import json
import time
import urllib.error

import pytest

import src.services.geolocation_service as geo
from src.services.geolocation_service import ClinicSearchError, GeolocationService


def _fake(elements):
    svc = GeolocationService()
    svc._query = lambda q, *a, **k: {"elements": elements}
    return svc


class _FakeResponse:
    def __init__(self, status, body, content_type="application/json"):
        self.status = status
        self._body = body
        self.headers = {"Content-Type": content_type}

    def read(self, *args):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def test_dermatology_first_then_nearest():
    els = [
        {"type": "node", "lat": 31.521, "lon": 74.359, "tags": {"amenity": "hospital", "name": "Near Hospital"}},
        {"type": "way", "center": {"lat": 31.60, "lon": 74.40}, "tags": {"amenity": "clinic", "name": "Far Skin Clinic"}},
        {"type": "node", "lat": 31.55, "lon": 74.36, "tags": {"healthcare": "doctor", "healthcare:speciality": "dermatology", "name": "Dr Derm"}},
        {"type": "node", "lat": 31.53, "lon": 74.36, "tags": {"amenity": "clinic"}},  # unnamed -> dropped
    ]
    out = _fake(els).search_clinics(31.5204, 74.3587, 10)
    assert [c["name"] for c in out] == ["Dr Derm", "Far Skin Clinic", "Near Hospital"]
    assert out[0]["is_dermatology"] and not out[2]["is_dermatology"]
    assert "destination=31.55,74.36" in out[0]["directions_url"]


def test_unavailable_is_200_with_the_reason(monkeypatch):
    from fastapi.testclient import TestClient
    from src.api.main import app

    def boom(self, *a, **k):
        raise ClinicSearchError("down", geo.REASON_BUSY)

    monkeypatch.setattr(GeolocationService, "search_clinics", boom)
    with TestClient(app) as c:
        # London: no bundled snapshot covers it, so a failed live tier is an outage.
        r = c.get("/clinics?lat=51.5074&lon=-0.1278")
    assert r.status_code == 200, "a busy map source is not a server error"
    body = r.json()
    assert body["status"] == "unavailable"
    assert body["clinics"] == []
    assert body["reason"] == geo.REASON_BUSY
    assert "busy" in body["message"].lower()


def test_broken_source_gets_its_own_message(monkeypatch):
    from fastapi.testclient import TestClient
    from src.api.main import app

    def boom(self, *a, **k):
        raise ClinicSearchError("missing database", geo.REASON_BROKEN)

    monkeypatch.setattr(GeolocationService, "search_clinics", boom)
    with TestClient(app) as c:
        r = c.get("/clinics?lat=51.5074&lon=-0.1278")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "unavailable"
    assert body["reason"] == geo.REASON_BROKEN
    assert "busy" not in body["message"].lower()
    assert "not responding correctly" in body["message"].lower()


def test_in_memory_clinic_cache():
    query_count = 0
    svc = GeolocationService()

    def counting_query(q, deadline=None):
        nonlocal query_count
        query_count += 1
        return {"elements": [
            {"type": "node", "lat": 40.7128, "lon": -74.0060, "tags": {"healthcare": "doctor", "name": "NY Skin Clinic"}}
        ]}

    svc._query = counting_query

    # First call runs the dermatology query, then the fill query because one
    # result leaves slots empty.
    first = svc.search_clinics(40.7128, -74.0060, 10.0)
    assert query_count == 2
    assert len(first) == 1

    # Second call for the same grid cell is served from cache, no new queries.
    second = svc.search_clinics(40.7129, -74.0061, 10.0)
    assert query_count == 2
    assert second == first


def test_non_json_200_is_a_broken_mirror(monkeypatch):
    """Overpass answers 200 with an HTML error page when its database is missing."""
    body = b'<?xml version="1.0"?><html><body>Error: runtime error: open64: 2 No such file or directory</body></html>'

    def fake_urlopen(request, timeout=None):
        return _FakeResponse(200, body, "text/html")

    monkeypatch.setattr(geo.urllib.request, "urlopen", fake_urlopen)
    svc = GeolocationService()
    with pytest.raises(geo._MirrorFailure) as err:
        svc._post("https://mirror/api/interpreter", "query", 1.0)
    assert err.value.reason == geo.REASON_BROKEN
    assert "non-JSON" in err.value.detail


def test_overpass_remark_is_a_broken_mirror(monkeypatch):
    payload = json.dumps({"elements": [], "remark": "runtime error: Query timed out"}).encode()

    def fake_urlopen(request, timeout=None):
        return _FakeResponse(200, payload)

    monkeypatch.setattr(geo.urllib.request, "urlopen", fake_urlopen)
    svc = GeolocationService()
    with pytest.raises(geo._MirrorFailure) as err:
        svc._post("https://mirror/api/interpreter", "query", 1.0)
    assert err.value.reason == geo.REASON_BROKEN


def test_502_is_busy_not_broken(monkeypatch):
    def fake_urlopen(request, timeout=None):
        raise urllib.error.HTTPError(
            getattr(request, "full_url", "https://mirror"), 502, "Bad Gateway", {}, io.BytesIO(b"at capacity")
        )

    monkeypatch.setattr(geo.urllib.request, "urlopen", fake_urlopen)
    svc = GeolocationService()
    with pytest.raises(geo._MirrorFailure) as err:
        svc._post("https://mirror/api/interpreter", "query", 1.0)
    assert err.value.reason == geo.REASON_BUSY


def test_query_races_the_first_two_mirrors(monkeypatch):
    calls = []
    svc = GeolocationService()
    svc.OVERPASS_URLS = ("https://primary", "https://second")

    def fake_post(url, query, timeout):
        calls.append(url)
        if url == "https://primary":
            raise geo._MirrorFailure(geo.REASON_BUSY, "502 at capacity")
        return {"elements": []}

    monkeypatch.setattr(svc, "_post", fake_post)
    monkeypatch.setattr(geo.time, "sleep", lambda seconds: None)
    assert svc._query("query") == {"elements": []}
    # The busy primary no longer blocks the second mirror behind retries.
    assert sorted(calls) == ["https://primary", "https://second"]


def test_every_mirror_busy_reports_busy(monkeypatch):
    svc = GeolocationService()
    svc.OVERPASS_URLS = ("https://only",)

    def fake_post(url, query, timeout):
        raise geo._MirrorFailure(geo.REASON_BUSY, "502 at capacity")

    monkeypatch.setattr(svc, "_post", fake_post)
    monkeypatch.setattr(geo.time, "sleep", lambda seconds: None)
    with pytest.raises(ClinicSearchError) as err:
        svc._query("query")
    assert err.value.reason == geo.REASON_BUSY
    assert "busy" in err.value.user_message.lower()


def test_busy_wins_over_broken_when_both_fail(monkeypatch):
    svc = GeolocationService()
    svc.OVERPASS_URLS = ("https://busy", "https://broken")

    def fake_post(url, query, timeout):
        if url == "https://busy":
            raise geo._MirrorFailure(geo.REASON_BUSY, "502")
        raise geo._MirrorFailure(geo.REASON_BROKEN, "non-JSON")

    monkeypatch.setattr(svc, "_post", fake_post)
    monkeypatch.setattr(geo.time, "sleep", lambda seconds: None)
    with pytest.raises(ClinicSearchError) as err:
        svc._query("query")
    assert err.value.reason == geo.REASON_BUSY


def test_fill_query_skipped_when_dermatologists_fill_the_list():
    svc = GeolocationService()
    calls = []

    def fake_query(query, deadline=None):
        calls.append(query)
        return {"elements": [
            {
                "type": "node",
                "lat": 31.5 + i * 0.001,
                "lon": 74.35,
                "tags": {"healthcare": "doctor", "healthcare:speciality": "dermatology", "name": f"Derm {i}"},
            }
            for i in range(geo.MAX_RESULTS)
        ]}

    svc._query = fake_query
    out = svc.search_clinics(31.52, 74.35, 10)
    assert len(out) == geo.MAX_RESULTS
    assert len(calls) == 1


def test_fill_failure_keeps_dermatology_results():
    svc = GeolocationService()
    calls = {"n": 0}

    def fake_query(query, deadline=None):
        calls["n"] += 1
        if calls["n"] == 1:
            return {"elements": [
                {"type": "node", "lat": 31.55, "lon": 74.36,
                 "tags": {"healthcare:speciality": "dermatology", "name": "Dr Derm"}},
            ]}
        raise ClinicSearchError("down", geo.REASON_BROKEN)

    svc._query = fake_query
    out = svc.search_clinics(31.52, 74.35, 10)
    assert [c["name"] for c in out] == ["Dr Derm"]


def _clinic(name, lat, lon, distance, derm=True):
    return {
        "name": name, "lat": lat, "lon": lon, "distance_km": distance,
        "address": None, "phone": None,
        "category": "Dermatology" if derm else "Clinic",
        "is_dermatology": derm,
        "directions_url": f"https://www.google.com/maps/dir/?api=1&destination={lat},{lon}",
    }


def test_dental_name_beats_a_dermatology_tag():
    tags = {"name": "Manji Dental & Healthcare Centre",
            "healthcare:speciality": "dermatology"}
    assert geo.is_dermatology(tags) is False
    tags = {"name": "City Skin and Dental Clinic",
            "healthcare:speciality": "dermatology"}
    assert geo.is_dermatology(tags) is True


# ------------------------------------------------- the four plan points


def test_frontend_asks_for_the_nearby_radius():
    """The page starts at the old frontend's 10 km nearby radius."""
    from pathlib import Path

    jsx = (Path(__file__).resolve().parents[2] / "frontend" / "src" / "views" / "Clinics.jsx").read_text()
    assert "const SEARCH_RADIUS_KM = 10;" in jsx
    assert "const SEARCH_RADIUS_KM = 50;" not in jsx


def test_result_view_prints_the_answered_radius():
    """The radius on screen comes from the response, never from the request."""
    from pathlib import Path

    jsx = (Path(__file__).resolve().parents[2] / "frontend" / "src" / "views" / "Clinics.jsx").read_text()
    assert '"Within " +' in jsx
    assert 'typeof body.radius_km === "number" ? body.radius_km : SEARCH_RADIUS_KM' in jsx


def _reset_circuit():
    geo.GeolocationService._circuit_open_until = 0.0


def test_a_failed_live_tier_opens_the_circuit(monkeypatch):
    """One outage must not cost every later request its retries."""
    _reset_circuit()
    calls = []

    def down(url, query, timeout):
        calls.append(url)
        raise geo._MirrorFailure(geo.REASON_BUSY, "HTTP 502 at capacity")

    svc = GeolocationService()
    monkeypatch.setattr(svc, "_post", down)
    monkeypatch.setattr(geo.time, "sleep", lambda seconds: None)
    with pytest.raises(ClinicSearchError):
        svc.search_clinics(21.1498134, 79.0820556, 50)
    first = len(calls)
    assert first >= 1 and svc.circuit_is_open()
    with pytest.raises(ClinicSearchError):
        svc.search_clinics(21.1498134, 79.0820556, 50)
    assert len(calls) == first, "the second call must not touch the network"
    _reset_circuit()


def test_an_open_circuit_is_skipped_without_a_request(monkeypatch):
    _reset_circuit()
    svc = GeolocationService()
    svc._open_circuit()

    def must_not_run(*args, **kwargs):
        raise AssertionError("an open circuit must not make a request")

    monkeypatch.setattr(svc, "_post", must_not_run)
    with pytest.raises(ClinicSearchError) as raised:
        svc.search_clinics(21.1498134, 79.0820556, 50)
    assert raised.value.reason == geo.REASON_BUSY
    _reset_circuit()


def test_the_circuit_closes_when_a_mirror_answers(monkeypatch):
    _reset_circuit()
    svc = GeolocationService()
    svc._open_circuit()
    geo.GeolocationService._circuit_open_until = 0.0
    monkeypatch.setattr(svc, "_post", lambda url, query, timeout: {"elements": []})
    assert svc.search_clinics(21.1498134, 79.0820556, 50) == []
    assert not svc.circuit_is_open()


def test_a_dead_overpass_mirror_is_not_listed():
    """kumi.systems answers 200 with an HTML error page (its database is gone) and
    nchc.org.tw no longer resolves; a listed dead mirror only costs a timeout."""
    hosts = " ".join(geo.GeolocationService.OVERPASS_URLS)
    for dead in ("kumi.systems", "nchc.org.tw", "private.coffee"):
        assert dead not in hosts
    assert hosts.startswith("https://overpass-api.de"), "the primary stays first"


def test_an_expired_budget_stops_the_live_tier_without_a_request(monkeypatch):
    _reset_circuit()
    svc = GeolocationService()

    def must_not_run(*args, **kwargs):
        raise AssertionError("an expired budget must not touch the network")

    monkeypatch.setattr(svc, "_post", must_not_run)
    with pytest.raises(ClinicSearchError):
        svc.search_clinics(21.1498134, 79.0820556, 50, deadline=time.monotonic() - 1)
    _reset_circuit()


def test_the_page_says_which_stage_it_is_at():
    """A cold search asks a public service first: the page must say so instead
    of leaving one line spinning for half a minute."""
    from pathlib import Path

    jsx = (Path(__file__).resolve().parents[2] / "frontend" / "src" / "views" / "Clinics.jsx").read_text()
    assert "Checking the live map data…" in jsx
    # Parallel tiers (2026-12-25): both live sources run together and the
    # first answer renders progressively, so the slow-stage line says the
    # check is still running instead of claiming a saved-data fallback
    # that only happens when both tiers return nothing.
    assert "still checking both map sources" in jsx
    assert "still checking for dermatologists" in jsx


def test_a_pakistan_point_answers_from_the_pakistan_snapshot(monkeypatch):
    """Whole-Pakistan bundle: with the live tier down, Lahore answers from the
    dated Pakistan snapshot, and the response carries that bundle's date."""
    from src.services import clinic_dataset

    def down(self, **kw):
        raise ClinicSearchError("all Overpass mirrors failed", geo.REASON_BUSY)

    monkeypatch.setattr(GeolocationService, "search_clinics", down)
    result = GeolocationService().search(31.5204, 74.3587, 50)
    assert result.source == geo.SOURCE_SNAPSHOT
    assert result.snapshot == clinic_dataset.get_dataset("pk").snapshot
    assert result.clinics, "Lahore must resolve from the Pakistan snapshot"
    names = [c["name"].lower() for c in result.clinics]
    assert any("skin" in name or "derma" in name for name in names)


def test_a_point_outside_both_snapshots_never_touches_them(monkeypatch):
    """London is in neither bundle: the live tier's failure stays an outage and
    the snapshot is never consulted."""
    from src.services import clinic_dataset

    assert clinic_dataset.for_point(51.5074, -0.1278) is None

    def down(self, **kw):
        raise ClinicSearchError("all Overpass mirrors failed", geo.REASON_BUSY)

    monkeypatch.setattr(GeolocationService, "search_clinics", down)
    with pytest.raises(ClinicSearchError):
        GeolocationService().search(51.5074, -0.1278, 50)


def test_the_border_decides_which_bundle_covers_a_point():
    """Pakistan ships the only bundle, and the outline inside it decides, not the
    coarse rectangle: Lahore resolves, Amritsar across the border and Nagpur in
    India do not, and neither does London."""
    from src.services import clinic_dataset

    assert clinic_dataset.for_point(31.5204, 74.3587).country == "pk"   # Lahore
    assert clinic_dataset.for_point(31.6340, 74.8723) is None           # Amritsar
    assert clinic_dataset.for_point(21.1498134, 79.0820556) is None     # Nagpur
    assert clinic_dataset.for_point(51.5074, -0.1278) is None           # London


def test_an_indian_point_falls_to_the_live_tier(monkeypatch):
    """India ships no bundle, so a point there is live-only: the live tier
    answers it, and its failure is an outage rather than an empty area."""
    from src.services import clinic_dataset

    assert clinic_dataset.for_point(19.9975, 73.7898) is None  # Nashik
    monkeypatch.setattr(
        GeolocationService, "search_clinics",
        lambda self, **kw: [_clinic("Live Skin Clinic", 19.99, 73.79, 0.9)],
    )
    result = GeolocationService().search(19.9975, 73.7898, 50)
    assert result.source == geo.SOURCE_LIVE
    assert result.snapshot is None
    assert [c["name"] for c in result.clinics] == ["Live Skin Clinic"]


def test_a_covered_point_answers_from_the_bundle_without_asking_the_live_tier(monkeypatch):
    """Snapshot first: a bundled city must not wait on Overpass at all."""
    def must_not_run(*args, **kwargs):
        raise AssertionError("a bundled point with snapshot rows must not touch the live tier")

    monkeypatch.setattr(GeolocationService, "search_clinics", must_not_run)
    result = GeolocationService().search(31.5204, 74.3587, 50)
    assert result.source == geo.SOURCE_SNAPSHOT
    assert result.snapshot
    assert result.attribution.startswith("© OpenStreetMap")
    assert result.radius_km == 50.0
    assert result.clinics


def test_a_covered_point_with_an_empty_bundle_falls_to_the_live_tier(monkeypatch):
    """The bundle answers first, but an empty bundle must not end the search."""
    from src.services import clinic_dataset

    class _EmptyBundle:
        snapshot = "2026-12-23"
        attribution = "© OpenStreetMap contributors, ODbL 1.0"

        def search(self, lat, lon, radius_km, limit):
            return []

    monkeypatch.setattr(clinic_dataset, "for_point", lambda lat, lon: _EmptyBundle())
    monkeypatch.setattr(
        GeolocationService, "search_clinics",
        lambda self, **kw: [_clinic("Live Skin Clinic", 31.52, 74.35, 1.5)],
    )
    result = GeolocationService().search(31.5204, 74.3587, 50)
    assert result.source == geo.SOURCE_LIVE
    assert [c["name"] for c in result.clinics] == ["Live Skin Clinic"]


# --------------------------------------------------------- bundle quality


def test_a_medical_store_is_not_a_skin_clinic():
    """Quetta's only row within 50 km was "Sudais Medical store"; the page
    listed it as a skin clinic."""
    from src.services import clinic_dataset

    dataset = clinic_dataset.for_point(30.1798, 66.975)  # Quetta
    if dataset is None:
        pytest.skip("Pakistan bundle not present")
    names = [row[0].lower() for row in dataset.dermatology + dataset.general]
    for junk in ("medical store", "pharmacy", "chemist", "diagnostic", "laborator", "optician"):
        assert not any(junk in n for n in names), f"{junk} is in the bundle"


def test_a_general_clinic_stays_in_the_fill_tier():
    """A primary health centre or a family clinic is a legitimate fallback for
    someone with a skin problem, and the response labels it as not dermatology.
    It is kept: only shops, labs and opticians are dropped."""
    from src.services import clinic_dataset

    dataset = clinic_dataset.for_point(21.1498134, 79.0820556)  # Nagpur
    if dataset is None:
        pytest.skip("India bundle not present")
    names = [row[0].lower() for row in dataset.general]
    assert any("primary health" in n or "clinic" in n for n in names), "the fill tier is not empty"


def test_a_thin_snapshot_is_topped_up_from_the_live_tier(monkeypatch):
    """Manawan, Lahore: the bundle knew one clinic within 10 km, live OSM knew
    the hospital 1.0 km away. The single bundled row must not end the search."""
    from src.services import clinic_dataset

    class _ThinBundle:
        snapshot = "2026-12-23"
        attribution = "© OpenStreetMap contributors, ODbL 1.0"

        def search(self, lat, lon, radius_km, limit):
            return [_clinic("SAIF CLINIC - DR SAJAWAL SAIF", 31.56341, 74.41951, 5.5)]

    monkeypatch.setattr(clinic_dataset, "for_point", lambda lat, lon: _ThinBundle())
    monkeypatch.setattr(
        GeolocationService,
        "search_clinics",
        lambda self, **kw: [
            _clinic("THQ Manawan", 31.58, 74.41, 1.0),
            _clinic("Ghurki Hospital", 31.59, 74.42, 3.1),
        ],
    )
    result = GeolocationService().search(31.585, 74.405, 10)
    assert result.source == geo.SOURCE_LIVE
    assert result.snapshot == "2026-12-23"
    assert [c["name"] for c in result.clinics] == [
        "THQ Manawan",
        "Ghurki Hospital",
        "SAIF CLINIC - DR SAJAWAL SAIF",
    ]


def test_a_thin_bundle_does_not_wait_long_for_the_live_top_up(monkeypatch):
    """A one-row bundle must answer at once: the top-up gets a short leash and
    missing it changes nothing."""
    seen = {}

    def slow_live(self, lat, lon, radii, deadline=None):
        seen["deadline"] = deadline
        return [], geo.REASON_BUSY, radii[-1]

    monkeypatch.setattr(GeolocationService, "_live_ladder", slow_live)
    started = time.monotonic()
    result = GeolocationService().search(30.1575, 71.5249, 50)  # Multan, a thin bundle
    elapsed = time.monotonic() - started
    assert result.source == geo.SOURCE_SNAPSHOT
    assert result.clinics
    assert elapsed < geo.SNAPSHOT_TOPUP_SECONDS
    assert seen["deadline"] is not None
    assert seen["deadline"] - started <= geo.SNAPSHOT_TOPUP_SECONDS + 0.1


def test_a_full_bundle_never_asks_the_live_tier(monkeypatch):
    def must_not_run(*args, **kwargs):
        raise AssertionError("a full bundle must answer alone")

    monkeypatch.setattr(GeolocationService, "_live_ladder", must_not_run)
    result = GeolocationService().search(31.5204, 74.3587, 50)  # Lahore, full list
    assert result.source == geo.SOURCE_SNAPSHOT
    assert len(result.clinics) == geo.MAX_RESULTS
