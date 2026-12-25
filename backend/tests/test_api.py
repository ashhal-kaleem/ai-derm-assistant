import io
from PIL import Image
from fastapi.testclient import TestClient
from src.api.main import app

client = TestClient(app)


def test_health_check():
    response = client.get("/health")
    assert response.status_code == 200
    data = response.json()
    assert "status" in data
    assert "onnx_model_loaded" in data
    assert "groq_configured" in data
    # The deployment must identify the exact model configuration it serves:
    # validated metrics apply only to the full ensemble, so a compact or
    # unavailable model has to be visible in /health, not inferred.
    assert isinstance(data["model_version"], str) and data["model_version"]
    assert data["model_mode"] in {"full_ensemble", "compact", "worker", "unavailable"}
    assert set(data["active_members"]) <= set(data["expected_members"])
    if data["model_mode"] == "full_ensemble":
        assert data["active_members"] == data["expected_members"]
        assert data["degraded"] is False
        assert data["status"] == "healthy"
    elif data["model_mode"] in {"compact", "unavailable"}:
        assert data["degraded"] is True
        assert data["status"] == "degraded"


def test_predict_endpoint_valid_image():
    # Create synthetic test image
    img = Image.new("RGB", (224, 224), color=(180, 100, 80))
    buf = io.BytesIO()
    img.save(buf, format="JPEG")
    buf.seek(0)

    files = {"file": ("test_lesion.jpg", buf, "image/jpeg")}
    response = client.post("/predict?generate_summary=false&save_to_cloud=false", files=files)

    assert response.status_code == 200
    data = response.json()
    assert "predicted_class" in data
    assert "class_name" in data
    assert "confidence" in data
    assert len(data["probabilities"]) == 7
    assert len(data["all_probs"]) == 7
    assert data["heatmap_b64"].startswith("data:image/jpeg;base64,")
    for legacy in ("top_class", "saliency_heatmap_base64", "calibrated_confidence"):
        assert legacy not in data
    # The response must say which model served it, so compact mode can be told
    # apart from the full ensemble without reading the deployment config.
    assert isinstance(data.get("model_version"), str) and data["model_version"]


def test_anonymous_predict_persists_scan():
    """A free, no-login scan must still be recorded.

    save_to_cloud defaults to true. Before this was fixed the route skipped
    persistence for anonymous callers, so nothing was ever written.
    """
    img = Image.new("RGB", (224, 224), color=(180, 100, 80))
    buf = io.BytesIO()
    img.save(buf, format="JPEG")
    buf.seek(0)

    files = {"file": ("test_lesion.jpg", buf, "image/jpeg")}
    response = client.post("/predict?generate_summary=false&save_to_cloud=true", files=files)

    assert response.status_code == 200
    # No auth header was sent. A saved record means record_scan ran, which is
    # the whole point: anonymous scans must persist.
    assert response.json().get("scan_id")


def test_predict_endpoint_invalid_file_type():
    buf = io.BytesIO(b"Not an image")
    files = {"file": ("document.pdf", buf, "application/pdf")}
    response = client.post("/predict", files=files)
    assert response.status_code == 400


def test_clinical_summary_endpoint():
    payload = {
        "top_class": "mel",
        "top_name": "Melanoma",
        "risk_level": "MALIGNANT",
        "calibrated_confidence": 0.85,
        "temperature": 1.2,
        "uncertainty_score": 0.15,
    }
    response = client.post("/clinical-summary", json=payload)
    assert response.status_code == 200
    data = response.json()
    assert "clinical_summary" in data
    assert len(data["clinical_summary"]) > 0


def test_history_endpoint():
    from src.api.dependencies import get_current_user

    # Unauthenticated requests must fail closed with 401
    unauth = client.get("/history?limit=5")
    assert unauth.status_code == 401

    app.dependency_overrides[get_current_user] = lambda: {"id": "user-1", "email": "u1@example.com", "access_token": "tok"}
    try:
        response = client.get("/history?limit=5")
        assert response.status_code == 200
        data = response.json()
        assert isinstance(data, list)
    finally:
        app.dependency_overrides.pop(get_current_user, None)


def test_legacy_api_v1_routes_removed():
    assert client.post("/api/v1/predict").status_code == 404


def test_predict_summary_never_reads_calmer_than_the_badge():
    """End-to-end guard on the exact failure seen in production.

    A benign class routed to yellow showed the badge "Monitor" while the note
    said "harmless ... no immediate danger". Whichever path produces the note -
    live model or static fallback - it has to agree with the tier in the same
    response.
    """
    from src.services.groq_service import validate_summary

    img = Image.new("RGB", (224, 224), color=(180, 100, 80))
    buf = io.BytesIO()
    img.save(buf, format="JPEG")
    buf.seek(0)

    files = {"file": ("test_lesion.jpg", buf, "image/jpeg")}
    response = client.post("/predict?save_to_cloud=false", files=files)

    assert response.status_code == 200
    data = response.json()
    zone = data["risk_level"]
    note = data.get("llm_explanation") or ""

    assert note, "the response must always carry a note, static or generated"
    lowered = note.lower()
    for phrase in ("harmless", "no danger", "no immediate danger", "you are safe"):
        assert phrase not in lowered, f"reassuring absolute in a {zone} note: {phrase}"
    assert zone in lowered, f"note does not name the displayed tier {zone}"
    assert validate_summary(note, zone), f"note failed validation for tier {zone}: {note}"


def test_heatmap_endpoint_rejects_unknown_class():
    img = Image.new("RGB", (224, 224), color=(180, 100, 80))
    buf = io.BytesIO()
    img.save(buf, format="JPEG")
    buf.seek(0)
    files = {"file": ("test_lesion.jpg", buf, "image/jpeg")}
    response = client.post("/heatmap", files=files, data={"target_class": "not-a-class"})
    assert response.status_code == 400
