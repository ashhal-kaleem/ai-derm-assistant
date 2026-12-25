"""Standalone inference worker: health shape and fail-closed auth.

The worker is a public endpoint when deployed; without a token in
production it must refuse /infer rather than serve as an open inference
API. Locally the model files are LFS pointers, so the engine is
unavailable and health must say so (degraded), not look healthy.
"""

import io

from fastapi.testclient import TestClient
from PIL import Image

from src.api import worker


def _image_bytes():
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), color=(180, 120, 90)).save(buf, format="JPEG")
    return buf.getvalue()


def test_worker_health_reports_model_configuration():
    client = TestClient(worker.worker_app)
    data = client.get("/health").json()
    assert data["model_mode"] in {"full_ensemble", "full_ensemble_selective_int8", "compact", "unavailable"}
    assert set(data["active_members"]) <= set(data["expected_members"])
    if data["model_mode"] in {"full_ensemble", "full_ensemble_selective_int8"}:
        assert data["degraded"] is False
        assert data["status"] == "healthy"
    else:
        assert data["degraded"] is True
        assert data["status"] == "degraded"


def test_worker_infer_fails_closed_without_token_in_production(monkeypatch):
    monkeypatch.setattr(worker.settings, "INFERENCE_WORKER_TOKEN", None)
    monkeypatch.setattr(worker.settings, "ENVIRONMENT", "production")
    client = TestClient(worker.worker_app)
    response = client.post(
        "/infer",
        files={"file": ("lesion.jpg", _image_bytes(), "image/jpeg")},
        data={"metadata_json": "{}"},
    )
    assert response.status_code == 503


def test_worker_infer_rejects_wrong_token(monkeypatch):
    monkeypatch.setattr(worker.settings, "INFERENCE_WORKER_TOKEN", "correct-token")
    monkeypatch.setattr(worker.settings, "ENVIRONMENT", "production")
    client = TestClient(worker.worker_app)
    response = client.post(
        "/infer",
        files={"file": ("lesion.jpg", _image_bytes(), "image/jpeg")},
        data={"metadata_json": "{}"},
        headers={"Authorization": "Bearer wrong-token"},
    )
    assert response.status_code == 401


def test_selective_int8_variant_mode_is_not_plain_full_ensemble():
    """All three members with one quantized must not claim the validated
    fp32 configuration identity in /health."""
    from src.infrastructure.ensemble_engine import V3EnsembleEngine

    engine = object.__new__(V3EnsembleEngine)
    engine.worker_url = None
    engine.sessions = {"a": object(), "b": object(), "c": object()}
    engine.active_members = [{"name": n} for n in ("a", "b", "c")]
    engine.config = {
        "members": [{"name": n} for n in ("a", "b", "c")],
        "serving_variant": "selective_int8",
    }
    assert engine.mode == "full_ensemble_selective_int8"
    assert engine.degraded is False
