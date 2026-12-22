import asyncio

import pytest
from fastapi import HTTPException

from src.core.config import get_settings
from src.core.rate_limit import RateLimiter, prediction_slot


def test_rate_limiter_blocks_after_limit():
    limiter = RateLimiter(window_seconds=60)
    assert limiter.check("ip", 2) is None
    assert limiter.check("ip", 2) is None
    retry = limiter.check("ip", 2)
    assert retry is not None and retry >= 1
    # Other clients are unaffected
    assert limiter.check("other-ip", 2) is None


def test_rate_limiter_disabled_with_zero_limit():
    limiter = RateLimiter()
    for _ in range(50):
        assert limiter.check("ip", 0) is None


def test_prediction_slot_returns_503_when_busy():
    settings = get_settings()
    orig = (settings.MAX_CONCURRENT_PREDICTIONS, settings.PREDICTION_QUEUE_TIMEOUT_SECONDS)
    settings.MAX_CONCURRENT_PREDICTIONS, settings.PREDICTION_QUEUE_TIMEOUT_SECONDS = 1, 0.05

    async def scenario():
        async with prediction_slot():
            with pytest.raises(HTTPException) as exc:
                async with prediction_slot():
                    pass
            assert exc.value.status_code == 503
        # Slot is free again afterwards
        async with prediction_slot():
            pass

    try:
        asyncio.run(scenario())
    finally:
        settings.MAX_CONCURRENT_PREDICTIONS, settings.PREDICTION_QUEUE_TIMEOUT_SECONDS = orig
        import src.core.rate_limit as rl
        rl._semaphore = None


def test_rate_limiter_prunes_expired_keys():
    limiter = RateLimiter(window_seconds=0.01)
    for i in range(10_005):
        limiter._hits[f"old-{i}"].append(0.0)
    assert limiter.check("fresh-ip", 5) is None
    assert len(limiter._hits) < 100


def test_clinics_endpoint_is_rate_limited():
    """The clinic search can reach a public Overpass API on our behalf.

    Covered coordinates are answered from the bundled snapshot, but a request
    outside that coverage still goes out live, so an unthrottled client could
    exhaust the quota or get the server's IP banned.
    """
    from fastapi.testclient import TestClient
    from src.api.dependencies import get_geolocation_service
    from src.api.main import app
    import src.core.rate_limit as rl

    from src.services.geolocation_service import ClinicSearchResult

    class _StubGeo:
        def search(self, lat: float, lon: float, radius_km: float):
            return ClinicSearchResult(
                clinics=[], source="bundled", attribution="test", snapshot="2026-10-09"
            )

    settings = get_settings()
    original = settings.RATE_LIMIT_PER_MINUTE
    # Standard limit is 3x the base, so a base of 1 allows three calls a minute.
    settings.RATE_LIMIT_PER_MINUTE = 1
    app.dependency_overrides[get_geolocation_service] = lambda: _StubGeo()
    rl.rate_limiter.reset()
    try:
        client = TestClient(app)
        codes = [client.get("/clinics?lat=19.07&lon=72.87").status_code for _ in range(4)]
        assert codes[:3] == [200, 200, 200], codes
        assert codes[3] == 429, codes
    finally:
        settings.RATE_LIMIT_PER_MINUTE = original
        app.dependency_overrides.pop(get_geolocation_service, None)
        rl.rate_limiter.reset()
