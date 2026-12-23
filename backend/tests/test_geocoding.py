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
    seen = {}

    def fake_urlopen(request, timeout=None):
        seen["url"] = request.full_url if hasattr(request, "full_url") else str(request)
        seen["headers"] = dict(getattr(request, "headers", {}))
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
    assert result == {"lat": 21.1458, "lon": 79.0882, "label": "Nagpur"}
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


def _with_geoapify_key(monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(
        geocoding, "get_settings",
        lambda: SimpleNamespace(GEOAPIFY_API_KEY="test-key-123"),
    )


def test_geocode_prefers_geoapify_when_key_configured(monkeypatch):
    # Nominatim refuses datacentre addresses, so from the deployed backend it
    # 503s every typed place. With the clinic search's Geoapify key present,
    # the typed place must resolve through Geoapify instead.
    _with_geoapify_key(monkeypatch)
    seen = _patch(monkeypatch, {"features": [{
        "properties": {"lat": 24.8608, "lon": 67.0011, "city": "Karachi",
                       "formatted": "Karachi, Sindh, Pakistan"},
    }]})
    result = geocoding.geocode("Karachi")
    assert result == {"lat": 24.8608, "lon": 67.0011, "label": "Karachi"}
    assert "api.geoapify.com/v1/geocode/search" in seen["url"]
    assert "text=Karachi" in seen["url"]


def test_geocode_falls_back_to_nominatim_when_geoapify_fails(monkeypatch):
    _with_geoapify_key(monkeypatch)
    calls = []

    def fake_urlopen(request, timeout=None):
        url = request.full_url
        calls.append(url)
        if "geoapify" in url:
            raise urllib.error.HTTPError(url, 503, "down", {}, None)
        return _FakeResponse([{
            "lat": "21.1458", "lon": "79.0882",
            "display_name": "Nagpur, Maharashtra, India",
        }])

    monkeypatch.setattr(geocoding.urllib.request, "urlopen", fake_urlopen)
    geocoding._CACHE.clear()
    result = geocoding.geocode("Nagpur")
    assert result == {"lat": 21.1458, "lon": 79.0882, "label": "Nagpur"}
    assert len(calls) == 2
