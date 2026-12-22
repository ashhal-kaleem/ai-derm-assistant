import io
import json
import urllib.error

import pytest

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
    assert 'nwr["amenity"~"^(clinic|doctors|hospital)$"]["name"]' in fill
