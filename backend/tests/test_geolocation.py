import io
import json
import time
import urllib.error

import pytest

import src.services.geoapify_provider as geoapify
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


# ------------------------------------------------------- source order, widening
# Geoapify answers first, Overpass is the last resort, and an empty radius is
# widened before anybody is told there is nothing.

LONDON = (51.5074, -0.1278)
NAGPUR = (21.1458, 79.0882)
# Outside the bundled snapshot's coverage, so the live tiers answer.
BERLIN = (52.5200, 13.4050)
# In India's box but outside the snapshot's coverage, so the snapshot stays quiet.
AKOLA = (20.7002, 77.0082)


class _Key:
    GEOAPIFY_API_KEY = "test-key"


def _with_geoapify(monkeypatch, results_by_radius):
    monkeypatch.setattr(geoapify, "get_settings", lambda: _Key())

    def fake_search(lat, lon, radius, limit, deadline=None):
        return list(results_by_radius.get(radius, []))

    monkeypatch.setattr(geoapify, "search", fake_search)


def _clinic(name, lat, lon, distance, derm=True):
    return {
        "name": name, "lat": lat, "lon": lon, "distance_km": distance,
        "address": None, "phone": None,
        "category": "Dermatology" if derm else "Clinic",
        "is_dermatology": derm,
        "directions_url": f"https://www.google.com/maps/dir/?api=1&destination={lat},{lon}",
    }


def test_geoapify_answers_first(monkeypatch):
    _with_geoapify(monkeypatch, {25.0: [_clinic("London Skin", *LONDON, 0.5)]})
    monkeypatch.setattr(GeolocationService, "search_clinics", lambda self, **kw: [])
    result = GeolocationService().search(*LONDON, 25)
    assert result.source == geo.SOURCE_GEOAPIFY
    assert [c["name"] for c in result.clinics] == ["London Skin"]
    assert result.radius_km == 25.0


def test_the_requested_radius_is_the_only_one_searched(monkeypatch):
    """The page asks for the widest radius up front, so there is no widening
    ladder: one radius goes out and the answer says which radius it was."""
    asked = []

    def fake_search(lat, lon, radius, limit, deadline=None):
        asked.append(radius)
        return [_clinic("Far Skin Clinic", 21.2, 79.2, 20.0)] if radius == 25.0 else []

    monkeypatch.setattr(geoapify, "get_settings", lambda: _Key())
    monkeypatch.setattr(geoapify, "search", fake_search)
    monkeypatch.setattr(GeolocationService, "search_clinics", lambda self, **kw: [])
    result = GeolocationService().search(*BERLIN, 25)
    assert asked == [25.0], "no second radius: the ladder is gone"
    assert result.radius_km == 25.0
    assert not hasattr(geo, "WIDEN_STEPS"), "the widening ladder is removed"


def test_an_empty_geoapify_answer_is_confirmed_against_overpass(monkeypatch):
    """Geoapify answers empty above about 25 km even where clinics exist, so its
    empty answer is a claim, not a fact: the live tier has to agree before the
    page tells a visitor there is nothing near them."""
    _with_geoapify(monkeypatch, {})
    asked = []

    def live_tier(self, lat, lon, radius_km, deadline=None):
        asked.append(radius_km)
        return []

    monkeypatch.setattr(GeolocationService, "search_clinics", live_tier)
    result = GeolocationService().search(*BERLIN, 25)
    assert asked == [25.0], "one radius, no ladder"
    assert result.clinics == []
    assert result.source == geo.SOURCE_GEOAPIFY
    assert result.radius_km == 25.0
    assert result.unconfirmed is None, "two sources agreed, so the empty list stands"


def test_overpass_rescues_an_empty_geoapify_answer(monkeypatch):
    """Nagpur: Geoapify returned nothing at 50 km while Overpass held five
    dermatologists. The live tier's list is the answer, and it says so."""
    _with_geoapify(monkeypatch, {})
    found = [_clinic("Corium Skin Clinic", 21.13, 79.06, 2.61)]
    monkeypatch.setattr(GeolocationService, "search_clinics", lambda self, **kw: found)
    result = GeolocationService().search(*BERLIN, 25)
    assert result.source == geo.SOURCE_LIVE
    assert "Corium Skin Clinic" in [c["name"] for c in result.clinics]
    assert result.radius_km == 25.0


def test_an_unconfirmed_empty_answer_says_so(monkeypatch):
    """When the confirming source fails, the empty list is not evidence that the
    area has no skin doctors, so the result carries the reason instead of
    pretending the search was conclusive."""
    _with_geoapify(monkeypatch, {})

    def broken(self, **kwargs):
        raise ClinicSearchError("all Overpass mirrors failed", geo.REASON_BUSY)

    monkeypatch.setattr(GeolocationService, "search_clinics", broken)
    result = GeolocationService().search(*BERLIN, 25)
    assert result.clinics == []
    assert result.unconfirmed == geo.REASON_BUSY
    assert result.radius_km == 25.0


def test_route_marks_an_unconfirmed_empty_answer(monkeypatch):
    from fastapi.testclient import TestClient
    from src.api.main import app

    _with_geoapify(monkeypatch, {})

    def broken(self, **kwargs):
        raise ClinicSearchError("all Overpass mirrors failed", geo.REASON_UNREACHABLE)

    monkeypatch.setattr(GeolocationService, "search_clinics", broken)
    with TestClient(app) as client:
        response = client.get("/clinics?lat=52.5200&lon=13.4050")
    assert response.status_code == 200
    body = response.json()
    assert body["clinics"] == []
    assert body["status"] == "unconfirmed"
    assert body["reason"] == geo.REASON_UNREACHABLE
    assert "may be missing" in body["message"]


def test_overpass_runs_when_geoapify_cannot_answer(monkeypatch):
    monkeypatch.setattr(geoapify, "get_settings", lambda: _Key())

    def boom(*args, **kwargs):
        raise geoapify.GeoapifyError("HTTP 429 from Geoapify")

    monkeypatch.setattr(geoapify, "search", boom)
    svc = GeolocationService()
    monkeypatch.setattr(svc, "_query", lambda q, *a, **k: {"elements": []})
    result = svc.search(*BERLIN, 25)
    assert result.source == geo.SOURCE_LIVE
    assert result.radius_km == 25.0


def test_a_failed_call_is_not_widened_past(monkeypatch):
    """London: a slow dermatology call timed out at 25 km, the search quietly
    widened to 50 km, and the answer looked like a real one-clinic result."""
    monkeypatch.setattr(geoapify, "get_settings", lambda: _Key())
    asked = []

    def failing(lat, lon, radius, limit, deadline=None):
        asked.append(radius)
        raise geoapify.GeoapifyError("timed out", "busy")

    monkeypatch.setattr(geoapify, "search", failing)
    svc = GeolocationService()
    monkeypatch.setattr(svc, "_query", lambda q, *a, **k: {"elements": []})
    result = svc.search(*BERLIN, 25)
    assert asked == [25.0], "a failure must not be widened past"
    assert result.source == geo.SOURCE_LIVE


def test_route_reports_source_attribution_and_radius(monkeypatch):
    from fastapi.testclient import TestClient
    from src.api.main import app

    _with_geoapify(monkeypatch, {25.0: [_clinic("London Skin", *LONDON, 0.5)]})
    monkeypatch.setattr(GeolocationService, "search_clinics", lambda self, **kw: [])
    with TestClient(app) as client:
        response = client.get("/clinics?lat=51.5074&lon=-0.1278")
    assert response.status_code == 200
    body = response.json()
    assert body["source"] == "geoapify"
    assert body["radius_km"] == 25.0
    assert "ODbL" in body["attribution"]
    assert body["clinics"][0]["is_dermatology"] is True


def test_route_empty_answer_is_200_with_the_message(monkeypatch):
    from fastapi.testclient import TestClient
    from src.api.main import app

    _with_geoapify(monkeypatch, {})
    monkeypatch.setattr(GeolocationService, "search_clinics", lambda self, **kw: [])
    with TestClient(app) as client:
        response = client.get("/clinics?lat=52.5200&lon=13.4050")
    assert response.status_code == 200
    body = response.json()
    assert body["clinics"] == []
    assert body["message"] == geo.EMPTY_MESSAGE
    assert body["radius_km"] == 25.0
    assert body["source"] == "geoapify"


# ------------------------------------------------- two sources, either order


def _geoapify_empty(monkeypatch):
    _with_geoapify(monkeypatch, {})


def test_india_asks_the_live_tier_first(monkeypatch):
    """India: OpenStreetMap first, because that is where the Indian dermatology
    data is. Geoapify must not even be asked when the live tier answers."""
    _with_geoapify(monkeypatch, {25.0: [_clinic("Geoapify Clinic", 21.15, 79.09, 1.0)]})
    found = [_clinic("Corium Skin Clinic", 21.13, 79.06, 2.61)]
    monkeypatch.setattr(GeolocationService, "search_clinics", lambda self, **kw: found)
    result = GeolocationService().search(*NAGPUR, 25)
    assert result.source == geo.SOURCE_LIVE
    assert result.clinics[0]["name"] == "Corium Skin Clinic", "the live answer sorts first"
    assert not result.clinics[0].get("from_snapshot")
    # The live list is thin, so the snapshot tops it up rather than replacing it.
    assert any(c.get("from_snapshot") for c in result.clinics)


def test_india_falls_to_geoapify_when_the_live_tier_is_empty(monkeypatch):
    """The live tier's empty answer is not final: Geoapify gets asked."""
    _with_geoapify(monkeypatch, {25.0: [_clinic("Geoapify Clinic", 21.15, 79.09, 1.0)]})
    asked = []

    def live(self, **kw):
        asked.append(kw)
        return []

    monkeypatch.setattr(GeolocationService, "search_clinics", live)
    result = GeolocationService().search(*NAGPUR, 25)
    assert asked, "the live tier must be asked first"
    assert result.source == geo.SOURCE_GEOAPIFY
    assert "Geoapify Clinic" in [c["name"] for c in result.clinics]


def test_india_survives_a_live_outage(monkeypatch):
    """Both mirrors down: Geoapify still answers, and the page is not empty."""
    _with_geoapify(monkeypatch, {25.0: [_clinic("Geoapify Clinic", 21.15, 79.09, 1.0)]})

    def down(self, **kw):
        raise ClinicSearchError("all Overpass mirrors failed", geo.REASON_BUSY)

    monkeypatch.setattr(GeolocationService, "search_clinics", down)
    result = GeolocationService().search(*NAGPUR, 25)
    assert result.source == geo.SOURCE_GEOAPIFY
    assert result.clinics


def test_india_both_empty_is_a_real_empty(monkeypatch):
    """Both live sources answered and both know of nothing, and the snapshot has
    no record either: that is a real empty answer, and the map fallback shows."""
    _geoapify_empty(monkeypatch)
    monkeypatch.setattr(GeolocationService, "search_clinics", lambda self, **kw: [])
    result = GeolocationService().search(*AKOLA, 25)
    assert result.clinics == []
    assert result.unconfirmed is None


def test_india_both_down_says_why(monkeypatch):
    """Neither source answered: that is an outage, and the reason travels."""
    monkeypatch.setattr(geoapify, "get_settings", lambda: _Key())

    def boom(*args, **kwargs):
        raise geoapify.GeoapifyError("timed out", "busy")

    monkeypatch.setattr(geoapify, "search", boom)

    def down(self, **kw):
        raise ClinicSearchError("all Overpass mirrors failed", geo.REASON_UNREACHABLE)

    monkeypatch.setattr(GeolocationService, "search_clinics", down)
    with pytest.raises(ClinicSearchError) as raised:
        GeolocationService().search(*AKOLA, 25)
    assert raised.value.reason == geo.REASON_UNREACHABLE


def test_outside_india_asks_geoapify_first(monkeypatch):
    # A full Geoapify list needs no live-tier top-up; a sparse one does.
    _with_geoapify(monkeypatch, {25.0: [
        _clinic(f"NY Skin {i}", 40.71, -74.00, 0.4 + i) for i in range(12)
    ]})

    def must_not_run(self, **kw):
        raise AssertionError("Geoapify answered, so the live tier is not needed")

    monkeypatch.setattr(GeolocationService, "search_clinics", must_not_run)
    result = GeolocationService().search(40.7128, -74.0060, 25)
    assert result.source == geo.SOURCE_GEOAPIFY


def test_outside_india_falls_to_the_live_tier_when_geoapify_is_empty(monkeypatch):
    """Outside India the fallback runs the other way: Geoapify empty, Overpass asked."""
    _geoapify_empty(monkeypatch)
    found = [_clinic("Berlin Skin", 52.52, 13.40, 0.6)]
    asked = []

    def live(self, **kw):
        asked.append(kw)
        return found

    monkeypatch.setattr(GeolocationService, "search_clinics", live)
    result = GeolocationService().search(*BERLIN, 25)
    assert asked, "an empty Geoapify answer must be confirmed by the live tier"
    assert result.source == geo.SOURCE_LIVE
    assert [c["name"] for c in result.clinics] == ["Berlin Skin"]


def test_india_bounding_box():
    assert geo.in_india(21.1458, 79.0882)   # Nagpur
    assert geo.in_india(19.0760, 72.8777)   # Mumbai
    assert geo.in_india(28.6139, 77.2090)   # Delhi
    assert not geo.in_india(40.7128, -74.0060)  # New York
    assert not geo.in_india(51.5074, -0.1278)   # London
    assert not geo.in_india(-33.8688, 151.2093)  # Sydney


def test_route_carries_both_sources_for_an_indian_point(monkeypatch):
    from fastapi.testclient import TestClient
    from src.api.main import app

    _with_geoapify(monkeypatch, {})
    monkeypatch.setattr(GeolocationService, "search_clinics", lambda self, **kw: [])
    with TestClient(app) as client:
        response = client.get("/clinics?lat=20.7002&lon=77.0082")
    assert response.status_code == 200
    body = response.json()
    assert body["clinics"] == []
    assert body["status"] == "ok"
    assert body["source"] == "geoapify"


# --------------------------------------------------- the bundled cache (India)


def test_snapshot_answers_only_after_both_live_sources(monkeypatch):
    """India: Overpass, then Geoapify, then the snapshot. A public Overpass at
    capacity must not empty the page."""
    _geoapify_empty(monkeypatch)

    def down(self, **kw):
        raise ClinicSearchError("all Overpass mirrors failed", geo.REASON_BUSY)

    monkeypatch.setattr(GeolocationService, "search_clinics", down)
    result = GeolocationService().search(*NAGPUR, 25)
    assert result.source == geo.SOURCE_SNAPSHOT
    names = [c["name"] for c in result.clinics]
    assert "Corium Skin Clinic" in names and "Mukhi Skin Clinic" in names
    assert result.snapshot == "2026-10-09"
    assert "ODbL" in result.attribution
    assert result.unconfirmed is None


def test_snapshot_never_replaces_a_live_answer(monkeypatch):
    """The live tier wins whenever it answers: the snapshot only adds the rows
    the live answer missed, and never duplicates one it already has."""
    _with_geoapify(monkeypatch, {})
    # The snapshot holds Corium at 21.1732627, 79.0804945; a live row for the
    # same clinic sits within a few metres of that, not kilometres away.
    found = [_clinic("Corium Skin Clinic", 21.1732627, 79.0804945, 2.61)]
    monkeypatch.setattr(GeolocationService, "search_clinics", lambda self, **kw: found)
    result = GeolocationService().search(*NAGPUR, 25)
    assert result.source == geo.SOURCE_LIVE
    names = [c["name"] for c in result.clinics]
    assert names[0] == "Corium Skin Clinic"
    assert len(names) == len(set(n.lower() for n in names)), "no clinic appears twice"


def test_snapshot_is_not_used_outside_india(monkeypatch):
    """New York: Geoapify, then Overpass, and the India snapshot is never asked."""
    _geoapify_empty(monkeypatch)

    def down(self, **kw):
        raise ClinicSearchError("all Overpass mirrors failed", geo.REASON_UNREACHABLE)

    monkeypatch.setattr(GeolocationService, "search_clinics", down)
    result = GeolocationService().search(40.7128, -74.0060, 25)
    # Geoapify answered (empty) and the live tier failed: unconfirmed, and the
    # India snapshot is never consulted for a point outside its coverage.
    assert result.clinics == []
    assert result.source == geo.SOURCE_GEOAPIFY
    assert result.snapshot is None


def test_route_marks_a_snapshot_answer(monkeypatch):
    from fastapi.testclient import TestClient
    from src.api.main import app

    _geoapify_empty(monkeypatch)

    def down(self, **kw):
        raise ClinicSearchError("all Overpass mirrors failed", geo.REASON_BUSY)

    monkeypatch.setattr(GeolocationService, "search_clinics", down)
    with TestClient(app) as client:
        response = client.get("/clinics?lat=21.1498134&lon=79.0820556")
    assert response.status_code == 200
    body = response.json()
    assert body["source"] == "snapshot"
    assert body["data_snapshot"] == "2026-10-09"
    assert body["status"] == "ok"
    assert len(body["clinics"]) >= 5


def test_a_sparse_neighbourhood_answer_stands_and_is_topped_up(monkeypatch):
    # Two clinics at 10 km: the neighbourhood answer stands (re-running
    # every Geoapify pass at 25/50 km timed the function out live), and the
    # live tier is asked to top the thin list up instead.
    asked = []
    _with_geoapify(monkeypatch, {
        10.0: [_clinic("Near A", *LONDON, 1.0), _clinic("Near B", *LONDON, 2.0)],
        25.0: [_clinic(f"Clinic {i}", *LONDON, float(i)) for i in range(6)],
    })
    def live(self, lat, lon, radius_km, deadline=None):
        asked.append(radius_km)
        return [_clinic("Live C", *LONDON, 3.0)]
    monkeypatch.setattr(GeolocationService, "search_clinics", live)
    result = GeolocationService().search(*LONDON, 10)
    assert [c["name"] for c in result.clinics] == ["Near A", "Near B", "Live C"]
    assert asked and asked[0] == 10.0


def test_a_full_neighbourhood_answer_is_not_widened(monkeypatch):
    asked = []

    def fake_search(lat, lon, radius, limit, deadline=None):
        asked.append(radius)
        return [_clinic(f"Clinic {i}", *LONDON, float(i)) for i in range(6)]

    monkeypatch.setattr(geoapify, "get_settings", lambda: _Key())
    monkeypatch.setattr(geoapify, "search", fake_search)
    result = GeolocationService().search(*LONDON, 10)
    assert asked == [10.0]
    assert result.radius_km == 10.0


def test_a_sparse_geoapify_answer_is_merged_with_overpass(monkeypatch):
    # Live: around Gulberg, Lahore Geoapify knew two clinics 21 km away and
    # that thin list blocked the neighbourhood clinics OpenStreetMap knows.
    _with_geoapify(monkeypatch, {
        10.0: [], 25.0: [_clinic("Far Skin Expo", *LONDON, 20.9)],
        50.0: [_clinic("Far Skin Expo", *LONDON, 20.9)],
    })
    monkeypatch.setattr(
        GeolocationService, "search_clinics",
        lambda self, **kw: [_clinic("Gulberg Skin Clinic", *LONDON, 1.2)],
    )
    result = GeolocationService().search(*LONDON, 25)
    assert [c["name"] for c in result.clinics] == ["Gulberg Skin Clinic", "Far Skin Expo"]


def test_dental_name_beats_a_dermatology_tag():
    tags = {"name": "Manji Dental & Healthcare Centre",
            "healthcare:speciality": "dermatology"}
    assert geo.is_dermatology(tags) is False
    tags = {"name": "City Skin and Dental Clinic",
            "healthcare:speciality": "dermatology"}
    assert geo.is_dermatology(tags) is True


# ------------------------------------------------- the four plan points


def test_frontend_asks_for_the_widest_radius():
    """The page starts at 50 km; the API's maximum is 50 km."""
    from pathlib import Path

    jsx = (Path(__file__).resolve().parents[2] / "frontend" / "src" / "views" / "Clinics.jsx").read_text()
    assert "const SEARCH_RADIUS_KM = 50;" in jsx
    assert "const SEARCH_RADIUS_KM = 10;" not in jsx


def test_result_view_prints_the_answered_radius():
    """The radius on screen comes from the response, never from the request."""
    from pathlib import Path

    jsx = (Path(__file__).resolve().parents[2] / "frontend" / "src" / "views" / "Clinics.jsx").read_text()
    assert '"Within " +' in jsx
    assert 'typeof body.radius_km === "number" ? body.radius_km : SEARCH_RADIUS_KM' in jsx


def test_snapshot_fills_a_thin_live_answer_and_says_so(monkeypatch):
    """Nagpur live gives one clinic; the snapshot adds the rest, marked."""
    _with_geoapify(monkeypatch, {})
    found = [_clinic("Corium Skin Clinic", 21.1732627, 79.0804945, 2.61)]
    monkeypatch.setattr(GeolocationService, "search_clinics", lambda self, **kw: found)
    result = GeolocationService().search(*NAGPUR, 50)
    assert result.source == geo.SOURCE_LIVE
    assert result.snapshot == "2026-10-09"
    assert result.radius_km == 50.0
    names = [c["name"] for c in result.clinics]
    assert names.count("Corium Skin Clinic") == 1, "dedup by name and position"
    assert any(c.get("from_snapshot") for c in result.clinics)


def test_a_full_live_answer_is_not_topped_up(monkeypatch):
    """A full list needs no snapshot rows, so none are added."""
    _with_geoapify(monkeypatch, {})
    found = [
        _clinic(f"Skin Clinic {i}", 21.10 + i * 0.01, 79.05, 1.0 + i) for i in range(12)
    ]
    monkeypatch.setattr(GeolocationService, "search_clinics", lambda self, **kw: found)
    result = GeolocationService().search(*NAGPUR, 50)
    assert len(result.clinics) == 12
    assert not any(c.get("from_snapshot") for c in result.clinics)


# ------------------------------------------------------- the live tier circuit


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


def test_an_open_circuit_falls_through_to_the_snapshot(monkeypatch):
    """Nagpur with the live tier down and Geoapify empty: the snapshot answers,
    and nothing goes to the network."""
    _reset_circuit()
    _with_geoapify(monkeypatch, {})
    svc = GeolocationService()
    svc._open_circuit()

    def no_network(*args, **kwargs):
        raise AssertionError("an open circuit must not make a request")

    monkeypatch.setattr(svc, "_post", no_network)
    result = svc.search(21.1498134, 79.0820556, 50)
    assert result.clinics, "an open circuit must not empty the page"
    assert result.source in (geo.SOURCE_SNAPSHOT, geo.SOURCE_GEOAPIFY)
    _reset_circuit()


def test_the_clinic_request_is_budgeted_as_a_whole():
    """Measured on the deployment 2026-12-23: Geoapify answers a European query
    in 9.5-15.4 s and the surviving live mirror took 10.6 s, so each tier gets a
    share of one bounded request instead of running until the function limit.
    45-52 s cold pages came from an unbounded 20 s deadline plus retries."""
    assert geo.CLINIC_BUDGET_SECONDS <= 40.0, "well inside the 60 s function limit"
    assert geo.GEOAPIFY_TIER_SECONDS + geo.SEARCH_DEADLINE_SECONDS <= geo.CLINIC_BUDGET_SECONDS
    assert geo.MIRROR_TIMEOUT_SECONDS >= 10.0, "the only surviving mirror answered in 10.6 s"
    assert geo.MIRROR_TIMEOUT_SECONDS <= geo.SEARCH_DEADLINE_SECONDS
    assert 30.0 <= geo.CIRCUIT_OPEN_SECONDS <= 300.0


def test_a_dead_overpass_mirror_is_not_listed():
    """kumi.systems answers 200 with an HTML error page (its database is gone) and
    nchc.org.tw no longer resolves; a listed dead mirror only costs a timeout."""
    hosts = " ".join(geo.GeolocationService.OVERPASS_URLS)
    for dead in ("kumi.systems", "nchc.org.tw", "private.coffee"):
        assert dead not in hosts
    assert hosts.startswith("https://overpass-api.de"), "the primary stays first"


def test_an_unconfigured_geoapify_is_logged(monkeypatch, caplog):
    """Without GEOAPIFY_API_KEY the worldwide tier is skipped: that used to
    return None silently, so a misconfigured deployment looked like a world
    with no clinics in it."""
    monkeypatch.setattr(geoapify, "is_configured", lambda: False)
    with caplog.at_level("WARNING", logger="dermassist.geolocation"):
        assert GeolocationService()._geoapify_ladder(*LONDON, [25.0]) is None
    assert any("GEOAPIFY_API_KEY" in record.getMessage() for record in caplog.records)


def test_the_worldwide_tier_gets_only_its_share_of_the_request(monkeypatch):
    """A slow Geoapify must not be handed the whole clinic budget."""
    seen = {}

    def fake_search(lat, lon, radius, limit, deadline=None):
        seen["deadline"] = deadline
        return []

    monkeypatch.setattr(geoapify, "get_settings", lambda: _Key())
    monkeypatch.setattr(geoapify, "search", fake_search)
    monkeypatch.setattr(GeolocationService, "search_clinics", lambda self, **kw: [])
    started = time.monotonic()
    GeolocationService().search(*LONDON, 25)
    assert seen["deadline"] is not None
    assert seen["deadline"] - started <= geo.GEOAPIFY_TIER_SECONDS + 0.5


def test_an_expired_budget_stops_the_live_tier_without_a_request(monkeypatch):
    _reset_circuit()
    svc = GeolocationService()

    def must_not_run(*args, **kwargs):
        raise AssertionError("an expired budget must not touch the network")

    monkeypatch.setattr(svc, "_post", must_not_run)
    with pytest.raises(ClinicSearchError):
        svc.search_clinics(21.1498134, 79.0820556, 50, deadline=time.monotonic() - 1)
    _reset_circuit()


def test_a_sparse_geoapify_answer_survives_a_dead_live_tier(monkeypatch):
    """Lahore: Geoapify knows a couple of clinics while Overpass is down. A
    usable answer must be returned, not turned into a 503."""
    _with_geoapify(monkeypatch, {25.0: [_clinic("Far Skin Expo", *LONDON, 20.9)]})

    def down(self, **kw):
        raise ClinicSearchError("all Overpass mirrors failed", geo.REASON_BUSY)

    monkeypatch.setattr(GeolocationService, "search_clinics", down)
    result = GeolocationService().search(*LONDON, 25)
    assert [c["name"] for c in result.clinics] == ["Far Skin Expo"]
    assert result.unconfirmed is None


def test_the_page_says_which_stage_it_is_at():
    """A cold search asks a public service first: the page must say so instead
    of leaving one line spinning for half a minute."""
    from pathlib import Path

    jsx = (Path(__file__).resolve().parents[2] / "frontend" / "src" / "views" / "Clinics.jsx").read_text()
    assert "Checking the live map data…" in jsx
    assert "falling back to saved map data" in jsx


def test_the_same_clinic_is_not_listed_twice(monkeypatch):
    """Bhopal returned Aarambh Clinic twice at 4.84 km from the snapshot."""
    _reset_circuit()
    _with_geoapify(monkeypatch, {})

    def down(self, **kw):
        raise ClinicSearchError("all Overpass mirrors failed", geo.REASON_BUSY)

    monkeypatch.setattr(GeolocationService, "search_clinics", down)
    result = GeolocationService().search(23.2599, 77.4126, 50)
    names = [c["name"].strip().lower() for c in result.clinics]
    assert len(names) == len(set(names)), f"duplicate clinics in the list: {names}"
    assert result.clinics
