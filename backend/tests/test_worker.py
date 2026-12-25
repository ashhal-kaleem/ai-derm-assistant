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
    assert data["model_mode"] in {"full_ensemble", "compact", "unavailable"}
    assert set(data["active_members"]) <= set(data["expected_members"])
    if data["model_mode"] == "full_ensemble":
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
