"""The clinic finder against Google Places (New): request shape, mapping, failures."""

import io
import json
import socket
import urllib.error

import pytest

import src.services.places_service as places
from src.services.places_service import (
    ATTRIBUTION,
    FIELD_MASK,
    MAX_RESULTS,
    PlacesError,
    PlacesService,
)
from src.services.places_usage import PlacesUsage, month_key


class _Response:
    def __init__(self, payload, status=200):
        self._payload = payload
        self.status = status

    def read(self):
        if isinstance(self._payload, bytes):
            return self._payload
        return json.dumps(self._payload).encode()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _Result:
    def __init__(self, data):
        self.data = data


class _Table:
    def __init__(self, store, fail):
        self._store = store
        self._fail = fail
        self._month = None
        self._pending = None

    def select(self, *_args, **_kwargs):
        return self

    def eq(self, _column, value):
        self._month = value
        return self

    def limit(self, *_args):
        return self

    def upsert(self, row):
        self._pending = row
        return self

    def execute(self):
        if self._fail:
            raise RuntimeError("supabase is down")
        if self._pending is not None:
            self._store[self._pending["month"]] = self._pending["calls"]
            return _Result([self._pending])
        value = self._store.get(self._month)
        return _Result([] if value is None else [{"calls": value}])


class _Client:
    """Minimal stand-in for the Supabase client PlacesUsage talks to."""

    def __init__(self, store=None, fail=False):
        self.store = {} if store is None else store
        self.fail = fail

    def table(self, _name):
        return _Table(self.store, self.fail)


def _http_error(code, body):
    return urllib.error.HTTPError(
        "https://places.googleapis.com/v1/places:searchText",
        code,
        "error",
        {},
        io.BytesIO(json.dumps(body).encode()),
    )


def _place(name, lat, lon, address="Somewhere", place_id="p1"):
    return {
        "id": place_id,
        "displayName": {"text": name},
        "formattedAddress": address,
        "location": {"latitude": lat, "longitude": lon},
        "types": ["doctor", "health"],
        "googleMapsUri": "https://maps.google.com/?cid=" + place_id,
    }


@pytest.fixture()
def captured(monkeypatch):
    """Patch urlopen and record the request it was given."""
    calls = {"requests": [], "payload": None}

    def fake_urlopen(request, timeout=None):
        calls["requests"].append(request)
        calls["payload"] = json.loads(request.data.decode())
        calls["timeout"] = timeout
        return _Response(calls["response"])

    calls["response"] = {"places": []}
    monkeypatch.setattr(places.urllib.request, "urlopen", fake_urlopen)
    return calls


def test_search_maps_places_and_puts_dermatology_first(captured):
    captured["response"] = {
        "places": [
            _place("City Hospital", 31.5304, 74.3587, place_id="p2"),
            _place("Sparsh Skin Clinic", 31.5204, 74.3787, place_id="p1"),
            _place("Far Derma Care", 31.9000, 74.3587, place_id="p3"),  # ~42 km away
        ]
    }
    usage = PlacesUsage(client=_Client(), cap=100)
    result = PlacesService(api_key="test-key", usage=usage).search(31.5204, 74.3587, 25)

    assert [c["name"] for c in result.clinics] == ["Sparsh Skin Clinic", "City Hospital"]
    assert result.clinics[0]["is_dermatology"] is True
    assert result.clinics[1]["is_dermatology"] is False
    assert result.clinics[0]["distance_km"] == pytest.approx(1.9, abs=0.2)
    assert result.clinics[0]["maps_url"] == "https://maps.google.com/?cid=p1"
    assert result.source == "google"
    assert result.attribution == ATTRIBUTION
    assert result.radius_km == 25.0


def test_request_carries_the_pro_field_mask_and_a_restricting_box(captured):
    PlacesService(api_key="test-key", usage=PlacesUsage(client=_Client())).search(
        19.9975, 73.7898, 10
    )
    request = captured["requests"][0]
    mask = request.get_header("X-goog-fieldmask") or request.get_header("X-Goog-FieldMask")
    assert mask == FIELD_MASK
    # Enterprise-tier fields must never ride along: they move the whole call up a SKU.
    for enterprise_field in ("nationalPhoneNumber", "rating", "userRatingCount", "websiteUri"):
        assert enterprise_field not in mask
    payload = captured["payload"]
    assert payload["maxResultCount"] == MAX_RESULTS
    # Text Search only accepts a rectangle under locationRestriction; a circle
    # there is an INVALID_ARGUMENT (found against the live API on 2026-12-25).
    box = payload["locationRestriction"]["rectangle"]
    assert set(box) == {"low", "high"}
    assert box["low"]["latitude"] < 19.9975 < box["high"]["latitude"]
    assert box["low"]["longitude"] < 73.7898 < box["high"]["longitude"]
    # 10 km is about 0.09 degrees of latitude either way.
    assert box["high"]["latitude"] - box["low"]["latitude"] == pytest.approx(0.18, abs=0.01)


def test_empty_places_is_an_empty_list(captured):
    captured["response"] = {"places": []}
    result = PlacesService(api_key="k", usage=PlacesUsage(client=_Client())).search(1, 2, 25)
    assert result.clinics == []


def test_quota_status_becomes_the_quota_reason(captured, monkeypatch):
    def boom(request, timeout=None):
        raise _http_error(429, {"error": {"status": "RESOURCE_EXHAUSTED", "message": "Quota exceeded"}})

    monkeypatch.setattr(places.urllib.request, "urlopen", boom)
    with pytest.raises(PlacesError) as exc:
        PlacesService(api_key="k", usage=PlacesUsage(client=_Client())).search(1, 2, 25)
    assert exc.value.reason == "quota"
    assert "allowance" in exc.value.user_message.lower()


def test_key_failure_becomes_a_google_error(captured, monkeypatch):
    def boom(request, timeout=None):
        raise _http_error(403, {"error": {"status": "PERMISSION_DENIED", "message": "API key invalid"}})

    monkeypatch.setattr(places.urllib.request, "urlopen", boom)
    with pytest.raises(PlacesError) as exc:
        PlacesService(api_key="k", usage=PlacesUsage(client=_Client())).search(1, 2, 25)
    assert exc.value.reason == "google_error"


def test_timeout_becomes_unreachable(captured, monkeypatch):
    def boom(request, timeout=None):
        raise socket.timeout("timed out")

    monkeypatch.setattr(places.urllib.request, "urlopen", boom)
    with pytest.raises(PlacesError) as exc:
        PlacesService(api_key="k", usage=PlacesUsage(client=_Client())).search(1, 2, 25)
    assert exc.value.reason == "unreachable"


def test_missing_key_raises_before_any_call(captured):
    with pytest.raises(PlacesError) as exc:
        PlacesService(api_key="", usage=PlacesUsage(client=_Client())).search(1, 2, 25)
    assert exc.value.reason == "not_configured"
    assert captured["requests"] == []


def test_monthly_cap_stops_the_call_before_google(captured):
    client = _Client(store={month_key(): 32000})
    with pytest.raises(PlacesError) as exc:
        PlacesService(api_key="k", usage=PlacesUsage(client=client, cap=32000)).search(1, 2, 25)
    assert exc.value.reason == "quota"
    assert captured["requests"] == []


def test_a_successful_call_is_counted(captured):
    client = _Client()
    PlacesService(api_key="k", usage=PlacesUsage(client=client)).search(1, 2, 25)
    assert client.store[month_key()] == 1


def test_a_broken_counter_fails_open(captured):
    captured["response"] = {"places": [_place("Skin Clinic", 31.5204, 74.3587)]}
    client = _Client(fail=True)
    result = PlacesService(api_key="k", usage=PlacesUsage(client=client)).search(31.5204, 74.3587, 25)
    assert [c["name"] for c in result.clinics] == ["Skin Clinic"]


def test_unreadable_response_becomes_a_google_error(captured, monkeypatch):
    monkeypatch.setattr(
        places.urllib.request, "urlopen", lambda request, timeout=None: _Response(b"<html>nope</html>")
    )
    with pytest.raises(PlacesError) as exc:
        PlacesService(api_key="k", usage=PlacesUsage(client=_Client())).search(1, 2, 25)
    assert exc.value.reason == "google_error"
