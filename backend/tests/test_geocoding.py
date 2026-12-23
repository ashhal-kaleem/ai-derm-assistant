"""A refused location must not end the clinic finder: a typed place is resolved
through the same lookup path."""

import json
import urllib.error

import pytest

import src.services.geocoding as geocoding


class _FakeResponse:
    def __init__(self, payload):
        self._payload = payload if isinstance(payload, bytes) else json.dumps(payload).encode()

    def read(self, *args):
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _patch(monkeypatch, payload):
    """Answer Nominatim with `payload` and Photon with an empty result set, so a
    test about Nominatim's behaviour is not also a test about the fallback."""
    seen = {}

    def fake_urlopen(request, timeout=None):
        url = request.full_url if hasattr(request, "full_url") else str(request)
        seen["url"] = url
        seen["headers"] = dict(getattr(request, "headers", {}))
        if "photon" in url:
            return _FakeResponse({"type": "FeatureCollection", "features": []})
        return _FakeResponse(payload)

    monkeypatch.setattr(geocoding.urllib.request, "urlopen", fake_urlopen)
    geocoding._CACHE.clear()
    return seen


def test_geocode_returns_coordinates_and_a_label(monkeypatch):
    seen = _patch(monkeypatch, [{
        "lat": "21.1458", "lon": "79.0882",
        "display_name": "Nagpur, Maharashtra, India",
    }])
    result = geocoding.geocode("Nagpur")
    assert result == {"lat": 21.1458, "lon": 79.0882, "label": "Nagpur, India"}
    assert "nominatim.openstreetmap.org/search" in seen["url"]
    assert "q=Nagpur" in seen["url"]
    # Nominatim asks for a descriptive User-Agent.
    assert any("DermAssist" in str(value) for value in seen["headers"].values())


def test_geocode_with_no_match_returns_none(monkeypatch):
    _patch(monkeypatch, [])
    assert geocoding.geocode("qqqqq nowhere") is None


def test_geocode_caches_repeats(monkeypatch):
    seen = _patch(monkeypatch, [{"lat": "1", "lon": "2", "display_name": "X, Y"}])
    geocoding.geocode("Cache Town")
    seen["url"] = None
    assert geocoding.geocode("cache town") is not None
    assert seen["url"] is None


def test_geocode_http_error_raises(monkeypatch):
    def fake_urlopen(request, timeout=None):
        raise urllib.error.HTTPError("u", 429, "slow down", {}, None)

    monkeypatch.setattr(geocoding.urllib.request, "urlopen", fake_urlopen)
    geocoding._CACHE.clear()
    with pytest.raises(geocoding.GeocodeError):
        geocoding.geocode("Nagpur")


def test_route_returns_a_place(monkeypatch):
    from fastapi.testclient import TestClient
    from src.api.main import app

    monkeypatch.setattr("src.api.routes.geocode", lambda q: {"lat": 21.1458, "lon": 79.0882, "label": "Nagpur"})
    with TestClient(app) as client:
        response = client.get("/geocode?q=Nagpur")
    assert response.status_code == 200
    assert response.json() == {"lat": 21.1458, "lon": 79.0882, "label": "Nagpur"}


def test_route_404_when_nothing_matches(monkeypatch):
    from fastapi.testclient import TestClient
    from src.api.main import app

    monkeypatch.setattr("src.api.routes.geocode", lambda q: None)
    with TestClient(app) as client:
        response = client.get("/geocode?q=zzzzzz")
    assert response.status_code == 404
    assert "Could not find that place" in response.json()["detail"]


def test_route_503_when_the_geocoder_is_down(monkeypatch):
    from fastapi.testclient import TestClient
    from src.api.main import app

    def boom(q):
        raise geocoding.GeocodeError("HTTP 429")

    monkeypatch.setattr("src.api.routes.geocode", boom)
    with TestClient(app) as client:
        response = client.get("/geocode?q=Nagpur")
    assert response.status_code == 503


def _feature(name, lat, lon, country, code, popularity):
    return {"properties": {
        "lat": lat, "lon": lon, "city": name, "country": country,
        "country_code": code, "formatted": f"{name}, {country}",
        "rank": {"popularity": popularity, "importance": popularity / 10},
    }}


def test_geocode_ambiguous_name_picks_the_major_city(monkeypatch):
    # Live bug: "Lahore" resolved to Lahore, Virginia (38.19, -77.96), so the
    # clinic finder showed US clinics. The exact-name candidate that is plainly
    # the bigger place wins, and the label says which Lahore it found.
    _patch(monkeypatch, [
        {"lat": "38.1987457", "lon": "-77.9694418", "name": "Lahore",
         "display_name": "Lahore, Mathews County, Virginia, United States",
         "importance": 0.21, "address": {"country_code": "us"}},
        {"lat": "31.5656822", "lon": "74.3141829", "name": "Lahore",
         "display_name": "Lahore, Punjab, Pakistan",
         "importance": 0.84, "address": {"country_code": "pk"}},
    ])
    result = geocoding.geocode("Lahore")
    assert result == {"lat": 31.5656822, "lon": 74.3141829, "label": "Lahore, Pakistan"}


def test_nominatim_refusing_falls_through_to_photon(monkeypatch):
    """One public geocoder refusing the request must not take typed places with
    it: Nominatim answers 429 and Photon answers the same question."""
    calls = []

    def fake_urlopen(request, timeout=None):
        url = request.full_url
        calls.append(url)
        if "nominatim" in url:
            raise urllib.error.HTTPError(url, 429, "slow down", {}, None)
        return _FakeResponse({"type": "FeatureCollection", "features": [{
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [74.3587, 31.5204]},
            "properties": {"name": "Gulberg", "city": "Lahore", "state": "Punjab",
                           "country": "Pakistan", "countrycode": "PK", "type": "district"},
        }]})

    monkeypatch.setattr(geocoding.urllib.request, "urlopen", fake_urlopen)
    geocoding._CACHE.clear()
    result = geocoding.geocode("Gulberg, Lahore")
    assert result is not None
    assert abs(result["lat"] - 31.5204) < 0.001 and abs(result["lon"] - 74.3587) < 0.001
    assert "Gulberg" in result["label"] and "Pakistan" in result["label"]
    assert len(calls) == 2 and "photon" in calls[1]
