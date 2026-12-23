"""Geoapify is the worldwide live tier: inert without a key, and never able to
break a request when it is configured but failing."""

import json
import time
import urllib.error

import pytest

import src.services.geoapify_provider as geoapify
import src.services.geolocation_service as geo
from src.services.geolocation_service import GeolocationService


class _Settings:
    GEOAPIFY_API_KEY = "test-key-123"


class _FakeResponse:
    def __init__(self, payload):
        self._payload = payload if isinstance(payload, bytes) else json.dumps(payload).encode()

    def read(self, *args):
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


DERM_FEATURE = {
    "type": "Feature",
    "geometry": {"type": "Point", "coordinates": [-0.1278, 51.5074]},
    "properties": {
        "name": "London Skin Clinic",
        "lat": 51.5074,
        "lon": -0.1278,
        "distance": 450,
        "address_line1": "12 Harley Street",
        "address_line2": "London W1G 9PQ, United Kingdom",
        "categories": ["healthcare.clinic_or_praxis.dermatology", "healthcare"],
        "place_id": "abc",
        "datasource": {"raw": {"phone": "+44 20 7000 0000"}},
    },
}

GENERAL_FEATURE = {
    "type": "Feature",
    "geometry": {"type": "Point", "coordinates": [-0.1400, 51.5100]},
    "properties": {
        "name": "Marylebone Hospital",
        "lat": 51.5100,
        "lon": -0.1400,
        "distance": 1200,
        "address_line1": "1 Marylebone Road",
        "categories": ["healthcare.hospital"],
        "place_id": "def",
    },
}


def _patch(monkeypatch, features_by_call):
    calls = []

    def fake_urlopen(url, timeout=None):
        calls.append(url)
        # Fill/name passes run in parallel, so route by the request itself:
        # dermatology category -> first list, fill categories -> second,
        # name searches -> empty unless a test patches _request directly.
        if "name=" in url:
            feats = []
        elif "dermatology" in url:
            feats = features_by_call[0]
        elif len(features_by_call) > 1:
            feats = features_by_call[1]
        else:
            feats = []
        return _FakeResponse({"type": "FeatureCollection", "features": feats})

    monkeypatch.setattr(geoapify.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(geoapify, "get_settings", lambda: _Settings())
    return calls


def test_unset_key_is_inert(monkeypatch):
    class _Empty:
        GEOAPIFY_API_KEY = None

    monkeypatch.setattr(geoapify, "get_settings", lambda: _Empty())
    assert geoapify.is_configured() is False
    with pytest.raises(geoapify.GeoapifyError):
        geoapify.search(51.5074, -0.1278, 10, 12)


def test_placeholder_key_counts_as_unset(monkeypatch):
    class _Placeholder:
        GEOAPIFY_API_KEY = "your_geoapify_api_key_here"

    monkeypatch.setattr(geoapify, "get_settings", lambda: _Placeholder())
    assert geoapify.is_configured() is False


def test_request_uses_documented_parameters(monkeypatch):
    calls = _patch(monkeypatch, [[DERM_FEATURE], []])
    geoapify.search(51.5074, -0.1278, 10, 12)
    first = calls[0]
    assert first.startswith("https://api.geoapify.com/v2/places?")
    assert "categories=healthcare.clinic_or_praxis.dermatology" in first
    assert "filter=circle%3A-0.1278%2C51.5074%2C10000" in first
    assert "bias=proximity%3A-0.1278%2C51.5074" in first
    assert "limit=12" in first
    assert "apiKey=test-key-123" in first
    # The fill request asks for the wider healthcare set.
    assert any("categories=healthcare.clinic_or_praxis%2Chealthcare.hospital" in c for c in calls)


def test_response_maps_onto_clinic_items(monkeypatch):
    general = json.loads(json.dumps(GENERAL_FEATURE))
    general["properties"]["name"] = "Marylebone General Practice"
    _patch(monkeypatch, [[DERM_FEATURE], [general]])
    out = geoapify.search(51.5074, -0.1278, 10, 12)
    assert [c["name"] for c in out] == ["London Skin Clinic", "Marylebone General Practice"]
    derm, general = out
    assert derm["is_dermatology"] is True
    assert derm["category"] == "Dermatology"
    assert derm["distance_km"] == 0.45
    assert derm["address"].startswith("12 Harley Street")
    assert derm["phone"] == "+44 20 7000 0000"
    assert derm["directions_url"].startswith("https://www.google.com/maps/dir/")
    assert general["is_dermatology"] is False
    assert general["category"] == "Hospital"


def test_fill_pass_drops_places_that_do_not_treat_skin(monkeypatch):
    """A hospital or an eye centre is not a skin doctor, even as a fallback."""
    hospital = json.loads(json.dumps(GENERAL_FEATURE))
    eye = json.loads(json.dumps(GENERAL_FEATURE))
    eye["properties"]["name"] = "Bhiwapurkar Eye Hospital"
    eye["properties"]["lat"] = 51.52
    _patch(monkeypatch, [[], [hospital, eye]])
    out = geoapify.search(51.5074, -0.1278, 25, 12)
    assert out == []


def test_http_error_becomes_geoapify_error(monkeypatch):
    def fake_urlopen(url, timeout=None):
        raise urllib.error.HTTPError(url, 429, "Too Many Requests", {}, None)

    monkeypatch.setattr(geoapify.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(geoapify, "get_settings", lambda: _Settings())
    with pytest.raises(geoapify.GeoapifyError):
        geoapify.search(51.5074, -0.1278, 10, 12)


def test_failing_geoapify_falls_through_to_overpass(monkeypatch):
    monkeypatch.setattr(geoapify, "get_settings", lambda: _Settings())

    def boom(*args, **kwargs):
        raise geoapify.GeoapifyError("HTTP 429 from Geoapify")

    monkeypatch.setattr(geoapify, "search", boom)
    svc = GeolocationService()
    monkeypatch.setattr(svc, "_query", lambda query, *a, **k: {"elements": [
        {"type": "node", "lat": 51.5074, "lon": -0.1278,
         "tags": {"healthcare": "doctor", "healthcare:speciality": "dermatology", "name": "London Skin Clinic"}},
    ]})
    result = svc.search(51.5074, -0.1278, 10)
    assert result.source == geo.SOURCE_LIVE
    assert [c["name"] for c in result.clinics] == ["London Skin Clinic"]


def test_configured_geoapify_answers_before_overpass(monkeypatch):
    monkeypatch.setattr(geoapify, "get_settings", lambda: _Settings())
    # A full list (MAX_RESULTS) needs no Overpass top-up.
    monkeypatch.setattr(geoapify, "search", lambda lat, lon, radius, limit, deadline=None: [
        {"name": "Geo Clinic", "lat": lat, "lon": lon, "distance_km": 0.4 + i, "address": None,
         "phone": None, "category": "Dermatology", "is_dermatology": True,
         "directions_url": "https://www.google.com/maps/dir/?api=1&destination=51.5,-0.1"}
        for i in range(12)
    ])
    svc = GeolocationService()

    def overpass_must_not_run(*args, **kwargs):
        raise AssertionError("Overpass should not run while Geoapify answers")

    monkeypatch.setattr(svc, "search_clinics", overpass_must_not_run)
    result = svc.search(51.5074, -0.1278, 10)
    assert result.source == geo.SOURCE_GEOAPIFY
    assert [c["name"] for c in result.clinics] == ["Geo Clinic"] * 12


def test_geoapify_never_badges_a_place_dermatology_without_the_category(monkeypatch):
    """A clinic whose name says "skin" but whose category does not is not a
    dermatologist, and it must not rank above one that is."""
    feature = {
        "type": "Feature",
        "geometry": {"type": "Point", "coordinates": [0.0, 0.0]},
        "properties": {
            "name": "City Skin and General Clinic",
            "lat": 51.5074, "lon": -0.1278, "distance": 100,
            "categories": ["healthcare.clinic_or_praxis"],
        },
    }
    _patch(monkeypatch, [[feature], []])
    out = geoapify.search(51.5074, -0.1278, 25, 12)
    assert out and out[0]["is_dermatology"] is False


def test_geoapify_skips_the_fill_query_when_dermatology_fills_the_list(monkeypatch):
    features = []
    for i in range(12):
        feature = json.loads(json.dumps(DERM_FEATURE))
        feature["properties"]["name"] = "London Skin Clinic " + str(i)
        feature["properties"]["lat"] = 51.5074 + i * 0.001
        features.append(feature)
    calls = _patch(monkeypatch, [features])
    out = geoapify.search(51.5074, -0.1278, 25, 12)
    assert len(calls) == 1
    assert len(out) == 12




def test_a_dental_centre_is_never_a_dermatologist(monkeypatch):
    # Live Lahore result: "Manji Dental & Healthcare Centre" badged
    # Dermatologist from a stray OSM category. The name wins.
    monkeypatch.setattr(geoapify, "get_settings", lambda: _Settings())

    def fake_request(categories, lat, lon, radius_m, limit, key, name=None, timeout=None):
        if "dermatology" in categories:
            return [{"properties": {
                "name": "Manji Dental & Healthcare Centre", "lat": lat, "lon": lon,
                "categories": ["healthcare.clinic_or_praxis.dermatology"],
                "formatted": "16 Sir Aga Khan Road, Lahore, Pakistan",
            }}]
        return []

    monkeypatch.setattr(geoapify, "_request", fake_request)
    assert geoapify.search(31.46, 74.27, 10) == []


def test_name_pass_finds_skin_clinic_the_categories_miss(monkeypatch):
    # Lahore: category passes know almost nothing; OSM names the skin
    # clinics plainly. The name pass must surface them, ranked with the
    # dermatologists but badged "Skin clinic", not "Dermatologist".
    monkeypatch.setattr(geoapify, "get_settings", lambda: _Settings())

    def fake_request(categories, lat, lon, radius_m, limit, key, name=None, timeout=None):
        if name == "skin":
            return [{"properties": {
                "name": "Cavalry Institute of Skin Disorders",
                "lat": lat + 0.01, "lon": lon,
                "categories": ["healthcare.clinic_or_praxis"],
                "formatted": "Lahore, Pakistan",
            }}]
        return []

    monkeypatch.setattr(geoapify, "_request", fake_request)
    out = geoapify.search(31.5056, 74.3460, 10)
    assert [c["name"] for c in out] == ["Cavalry Institute of Skin Disorders"]
    assert out[0]["is_dermatology"] is False
    assert out[0]["category"] == "Skin clinic"


def test_a_timed_out_pass_keeps_what_another_pass_found(monkeypatch):
    """A slow category pass must not throw away the clinics a name pass found:
    around Lahore the dermatology category knows nothing."""
    monkeypatch.setattr(geoapify, "get_settings", lambda: _Settings())

    def fake_request(categories, lat, lon, radius_m, limit, key, name=None, timeout=None):
        if "dermatology" in categories:
            raise geoapify.GeoapifyError("Geoapify request failed: timed out", geoapify.REASON_BUSY)
        if name == "skin":
            return [{"properties": {
                "name": "Cavalry Institute of Skin Disorders",
                "lat": lat + 0.01, "lon": lon,
                "categories": ["healthcare.clinic_or_praxis"],
                "formatted": "Lahore, Pakistan",
            }}]
        return []

    monkeypatch.setattr(geoapify, "_request", fake_request)
    out = geoapify.search(31.5056, 74.3460, 10)
    assert [c["name"] for c in out] == ["Cavalry Institute of Skin Disorders"]


def test_every_pass_failing_is_an_outage_not_an_empty_area(monkeypatch):
    """When no pass answered, the caller must hear "could not answer", so it can
    say the source is down instead of claiming the area has no clinics."""
    monkeypatch.setattr(geoapify, "get_settings", lambda: _Settings())

    def fake_request(*args, **kwargs):
        raise geoapify.GeoapifyError("Geoapify request failed: timed out", geoapify.REASON_BUSY)

    monkeypatch.setattr(geoapify, "_request", fake_request)
    with pytest.raises(geoapify.GeoapifyError):
        geoapify.search(51.5074, -0.1278, 10)


def test_a_pass_gets_only_the_time_left_in_the_request(monkeypatch):
    """Measured 2026-12-23: one pass took 9.5-15.4 s, so every pass is handed the
    time left in the clinic request, never the full per-request timeout."""
    seen = []
    monkeypatch.setattr(geoapify, "get_settings", lambda: _Settings())

    def fake_request(categories, lat, lon, radius_m, limit, key, name=None, timeout=None):
        seen.append(timeout)
        return []

    monkeypatch.setattr(geoapify, "_request", fake_request)
    geoapify.search(51.5074, -0.1278, 10, deadline=time.monotonic() + 4.0)
    assert seen and all(value <= 4.0 for value in seen), seen


def test_an_exhausted_budget_is_an_error_not_an_empty_answer(monkeypatch):
    monkeypatch.setattr(geoapify, "get_settings", lambda: _Settings())

    def must_not_run(*args, **kwargs):
        raise AssertionError("no request may go out once the budget is gone")

    monkeypatch.setattr(geoapify, "_request", must_not_run)
    with pytest.raises(geoapify.GeoapifyError):
        geoapify.search(51.5074, -0.1278, 10, deadline=time.monotonic() - 1)
