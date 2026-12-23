import io
import json
import urllib.error

import pytest

import src.services.clinic_dataset as clinic_dataset
import src.services.geolocation_service as geo
from src.services.geolocation_service import ClinicSearchError, GeolocationService


def _fake(elements):
    svc = GeolocationService()
    svc._query = lambda q: {"elements": elements}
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


def test_unavailable_returns_503_with_reason(monkeypatch):
    from fastapi.testclient import TestClient
    from src.api.main import app

    def boom(self, *a, **k):
        raise ClinicSearchError("down", geo.REASON_BUSY)

    monkeypatch.setattr(GeolocationService, "search_clinics", boom)
    with TestClient(app) as c:
        r = c.get("/clinics?lat=31.52&lon=74.35")
    assert r.status_code == 503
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
        r = c.get("/clinics?lat=31.52&lon=74.35")
    assert r.status_code == 503
    body = r.json()
    assert body["reason"] == geo.REASON_BROKEN
    assert "busy" not in body["message"].lower()
    assert "not responding correctly" in body["message"].lower()


def test_in_memory_clinic_cache():
    query_count = 0
    svc = GeolocationService()

    def counting_query(q):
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


def test_query_retries_the_primary_then_moves_on(monkeypatch):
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
    assert calls == ["https://primary", "https://primary", "https://second"]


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

    def fake_query(query):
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

    def fake_query(query):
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


def test_queries_are_bounded_and_narrow():
    svc = GeolocationService()
    derm = svc._build_dermatology_query(21.1458, 79.0882, 10000)
    fill = svc._build_fill_query(21.1458, 79.0882, 10000)
    assert f"out center tags {geo.DERM_QUERY_LIMIT};" in derm
    assert f"out center tags {geo.FILL_QUERY_LIMIT};" in fill
    assert f"[timeout:{geo.OVERPASS_SERVER_TIMEOUT}]" in derm
    # Dermatology query must not pull every clinic in the city.
    assert 'nwr["amenity"~"^(clinic|doctors|hospital)$"]["name"]' not in derm
    # The fill tier is not "any hospital": it asks for skin surgery and general
    # practice by name, so an eye hospital or a nursing home cannot appear.
    assert "hospital" not in fill
    assert "plastic|cosmetic" in fill
    assert "general practice" in fill


# ---------------------------------------------------------------- bundled tier
# The India snapshot in the repo answers in-process. These tests pin the parts
# the licence and the product both depend on: the date and attribution travel
# with the data, dermatologists come first, and no request for a covered point
# ever waits on Overpass.

NAGPUR = (21.1458, 79.0882)
MUMBAI = (19.0760, 72.8777)
PUNE = (18.5204, 73.8567)
DELHI = (28.6139, 77.2090)
LONDON = (51.5074, -0.1278)


def test_bundled_coverage_bounds():
    assert clinic_dataset.covers(*NAGPUR)
    assert clinic_dataset.covers(*DELHI)
    assert not clinic_dataset.covers(*LONDON)
    assert not clinic_dataset.covers(40.7128, -74.0060)


def test_bundled_snapshot_is_odbl_and_dated():
    dataset = clinic_dataset.get_dataset()
    assert dataset.snapshot == "2026-10-09"
    assert "ODbL" in dataset.attribution
    assert "OpenStreetMap" in dataset.attribution
    assert len(dataset.dermatology) > 1000
    assert len(dataset.general) > 500


def test_fill_tier_holds_no_eye_or_dental_or_nursing_home():
    """An eye hospital is not a skin doctor: the fill tier is skin surgery and
    general practice only."""
    import re

    dataset = clinic_dataset.get_dataset()
    categories = {row[3] for row in dataset.general}
    assert categories <= {"Plastic surgery", "General practice"}
    not_skin = re.compile(
        r"\beye\b|ophthalm|netra|dental|dentist|homeo|ayurved|nursing home|physiotherap|maternity", re.I
    )
    offenders = [row[0] for row in dataset.general if not_skin.search(row[0])]
    assert offenders == []


@pytest.mark.parametrize("point", [NAGPUR, MUMBAI, PUNE, DELHI])
def test_indian_cities_return_real_skin_clinics(point):
    result = GeolocationService().search(point[0], point[1], 10)
    assert result.source == geo.SOURCE_BUNDLED
    assert result.snapshot == "2026-10-09"
    assert result.clinics, "the bundled snapshot should cover every metro"
    assert result.clinics[0]["is_dermatology"]
    assert result.clinics[0]["name"]
    assert result.clinics[0]["distance_km"] <= 10
    flags = [c["is_dermatology"] for c in result.clinics]
    assert flags == sorted(flags, reverse=True), "dermatologists first, then the general tier"
    general = [c["distance_km"] for c in result.clinics if not c["is_dermatology"]]
    assert general == sorted(general), "nearest first inside the general tier"
    assert result.clinics[0]["directions_url"].startswith("https://www.google.com/maps/dir/")


def test_covered_coordinates_never_call_overpass(monkeypatch):
    def explode(*args, **kwargs):
        raise AssertionError("Overpass must not be reached for a covered coordinate")

    monkeypatch.setattr(GeolocationService, "search_clinics", explode)
    result = GeolocationService().search(*MUMBAI, 10)
    assert result.source == geo.SOURCE_BUNDLED
    assert result.clinics


def test_outside_coverage_falls_back_to_the_live_tier(monkeypatch):
    svc = GeolocationService()
    monkeypatch.setattr(svc, "_query", lambda query: {"elements": [
        {"type": "node", "lat": 51.5074, "lon": -0.1278,
         "tags": {"healthcare": "doctor", "healthcare:speciality": "dermatology", "name": "London Skin Clinic"}},
    ]})
    result = svc.search(LONDON[0], LONDON[1], 10)
    assert result.source == geo.SOURCE_LIVE
    assert result.snapshot is None
    assert [c["name"] for c in result.clinics] == ["London Skin Clinic"]


def test_radius_is_respected_and_bounded():
    svc = GeolocationService()
    near = svc.search(NAGPUR[0], NAGPUR[1], 1)
    wide = svc.search(NAGPUR[0], NAGPUR[1], 50)
    # A radius with nothing in it is widened, so the answer reports the radius
    # it actually used and every distance fits inside it.
    assert near.radius_km >= 1.0
    assert all(c["distance_km"] <= near.radius_km for c in near.clinics)
    assert wide.radius_km == 50.0
    assert all(c["distance_km"] <= 50.0 for c in wide.clinics)
    assert len(wide.clinics) <= geo.MAX_RESULTS


def test_an_empty_radius_is_widened_before_giving_up():
    """Kutch has nothing within 10 km and three clinics within 25: the answer
    says which radius it came from instead of claiming there is nothing."""
    result = GeolocationService().search(23.0, 70.0, 10)
    assert result.clinics
    assert result.radius_km == 25.0
    assert all(c["distance_km"] <= 25.0 for c in result.clinics)


def test_genuinely_empty_area_reports_the_widest_radius():
    result = GeolocationService().search(26.0, 71.0, 10)
    assert result.clinics == []
    assert result.radius_km == 50.0


def test_route_defaults_to_25_km_and_reports_it():
    from fastapi.testclient import TestClient
    from src.api.main import app

    with TestClient(app) as client:
        response = client.get("/clinics?lat=23.0&lon=70.0")
    assert response.status_code == 200
    body = response.json()
    assert body["radius_km"] == 25.0
    assert body["clinics"]


def test_a_25_km_request_widens_to_50_when_empty():
    result = GeolocationService().search(26.0, 71.0, 25)
    assert result.clinics == []
    assert result.radius_km == 50.0


def test_empty_bundled_answer_is_a_real_answer():
    """Rural Rajasthan has no mapped skin clinic; that is a 200 with a sentence,
    never a service error, because there is no service involved."""
    from fastapi.testclient import TestClient
    from src.api.main import app

    with TestClient(app) as client:
        response = client.get("/clinics?lat=26.0&lon=71.0")
    assert response.status_code == 200
    body = response.json()
    assert body["clinics"] == []
    assert body["status"] == "ok"
    assert body["message"] == geo.EMPTY_MESSAGE
    assert body["source"] == geo.SOURCE_BUNDLED
    assert body["reason"] is None
    assert body["radius_km"] == 50.0


def test_route_carries_the_licence_fields():
    from fastapi.testclient import TestClient
    from src.api.main import app

    with TestClient(app) as client:
        response = client.get(f"/clinics?lat={NAGPUR[0]}&lon={NAGPUR[1]}")
    assert response.status_code == 200
    body = response.json()
    assert body["source"] == geo.SOURCE_BUNDLED
    assert body["data_snapshot"] == "2026-10-09"
    assert "ODbL" in body["attribution"]
    assert body["clinics"][0]["is_dermatology"] is True
