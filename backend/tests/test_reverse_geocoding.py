"""The page names the centre it searched from, so a wrong city is visible in one
glance instead of hiding in the result addresses. Reverse lookups are keyless
and cached, so naming the centre costs one call a day per ~5 km grid square.
"""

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
    """Answer Nominatim's reverse endpoint with `payload` and Photon with an empty
    result, so a test about Nominatim's behaviour is not also a test about the
    fallback. Returns the list of URLs requested."""
    seen = []

    def fake_urlopen(request, timeout=None):
        url = request.full_url if hasattr(request, "full_url") else str(request)
        seen.append(url)
        if "photon" in url:
            return _FakeResponse({"type": "FeatureCollection", "features": []})
        return _FakeResponse(payload)

    monkeypatch.setattr(geocoding.urllib.request, "urlopen", fake_urlopen)
    geocoding._REVERSE_CACHE.clear()
    return seen


def test_reverse_geocode_names_the_city(monkeypatch):
    seen = _patch(monkeypatch, {
        "display_name": "Nashik, Maharashtra, India",
        "address": {"city": "Nashik", "state": "Maharashtra", "country": "India"},
    })
    assert geocoding.reverse_geocode(19.9975, 73.7898) == {
        "city": "Nashik",
        "label": "Nashik, Maharashtra",
    }
    assert "nominatim.openstreetmap.org/reverse" in seen[0]
    assert "lat=19.997500" in seen[0]
    assert "lon=73.789800" in seen[0]


def test_reverse_geocode_uses_a_town_or_village_when_there_is_no_city(monkeypatch):
    _patch(monkeypatch, {
        "display_name": "Ozar, Nashik, Maharashtra, India",
        "address": {"village": "Ozar", "state": "Maharashtra"},
    })
    assert geocoding.reverse_geocode(20.1, 73.9) == {"city": "Ozar", "label": "Ozar, Maharashtra"}


def test_reverse_geocode_falls_back_to_the_display_name(monkeypatch):
    _patch(monkeypatch, {"display_name": "Niphad, Maharashtra, India", "address": {}})
    assert geocoding.reverse_geocode(20.08, 74.11) == {"city": "Niphad", "label": "Niphad"}


def test_reverse_geocode_is_cached_per_grid_square(monkeypatch):
    seen = _patch(monkeypatch, {
        "display_name": "Nashik, Maharashtra, India",
        "address": {"city": "Nashik", "state": "Maharashtra"},
    })
    first = geocoding.reverse_geocode(19.9975, 73.7898)
    # Same ~5 km square: answered from the cache, no second request.
    second = geocoding.reverse_geocode(19.9990, 73.7900)
    assert first == second
    assert len(seen) == 1
    # A different city is a different square, so it is looked up.
    geocoding.reverse_geocode(21.1458, 79.0882)
    assert len(seen) == 2


def test_reverse_geocode_uses_photon_when_nominatim_fails(monkeypatch):
    def fake_urlopen(request, timeout=None):
        url = request.full_url if hasattr(request, "full_url") else str(request)
        if "photon" in url:
            return _FakeResponse({"features": [{"properties": {"city": "Nagpur", "state": "Maharashtra"}}]})
        raise urllib.error.HTTPError(url, 403, "Forbidden", {}, None)

    monkeypatch.setattr(geocoding.urllib.request, "urlopen", fake_urlopen)
    geocoding._REVERSE_CACHE.clear()
    assert geocoding.reverse_geocode(21.1458, 79.0882) == {
        "city": "Nagpur",
        "label": "Nagpur, Maharashtra",
    }


def test_reverse_geocode_unknown_spot_returns_none(monkeypatch):
    _patch(monkeypatch, {"error": "Unable to geocode"})
    assert geocoding.reverse_geocode(0.0, 0.0) is None


def test_reverse_geocode_raises_when_every_geocoder_fails(monkeypatch):
    def fake_urlopen(request, timeout=None):
        url = request.full_url if hasattr(request, "full_url") else str(request)
        raise urllib.error.HTTPError(url, 503, "Unavailable", {}, None)

    monkeypatch.setattr(geocoding.urllib.request, "urlopen", fake_urlopen)
    geocoding._REVERSE_CACHE.clear()
    with pytest.raises(geocoding.GeocodeError):
        geocoding.reverse_geocode(19.9975, 73.7898)


def test_route_names_the_city(monkeypatch):
    from fastapi.testclient import TestClient
    from src.api.main import app

    monkeypatch.setattr(
        "src.api.routes.reverse_geocode",
        lambda lat, lon: {"city": "Nashik", "label": "Nashik, Maharashtra"},
    )
    with TestClient(app) as client:
        response = client.get("/reverse-geocode?lat=19.9975&lon=73.7898")
    assert response.status_code == 200
    assert response.json() == {
        "lat": 19.9975,
        "lon": 73.7898,
        "city": "Nashik",
        "label": "Nashik, Maharashtra",
    }


def test_route_404_when_the_spot_cannot_be_named(monkeypatch):
    from fastapi.testclient import TestClient
    from src.api.main import app

    monkeypatch.setattr("src.api.routes.reverse_geocode", lambda lat, lon: None)
    with TestClient(app) as client:
        response = client.get("/reverse-geocode?lat=0&lon=0")
    assert response.status_code == 404


def test_route_503_when_the_reverse_geocoder_is_down(monkeypatch):
    from fastapi.testclient import TestClient
    from src.api.main import app

    def boom(lat, lon):
        raise geocoding.GeocodeError("HTTP 429")

    monkeypatch.setattr("src.api.routes.reverse_geocode", boom)
    with TestClient(app) as client:
        response = client.get("/reverse-geocode?lat=19.9975&lon=73.7898")
    assert response.status_code == 503
