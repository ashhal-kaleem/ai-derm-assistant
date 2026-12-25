"""Automated tests for GroqService and HistoryService."""

from src.domain.models import PredictionResult, RiskLevel
from src.services.groq_service import GroqService
from src.services.history_service import HistoryService


def test_groq_service_static_fallback():
    """Verify GroqService produces a plain-language note when API key is missing."""
    service = GroqService(api_key=None)
    pred = PredictionResult(
        top_class="mel",
        top_name="Melanoma",
        risk_level=RiskLevel.MALIGNANT,
        raw_confidence=0.88,
        calibrated_confidence=0.82,
        temperature=1.25,
        uncertainty_score=0.18,
        probabilities=[]
    )
    summary = service.generate_clinical_summary(pred)
    # Plain-language contract: melanoma named, red tier with urgency,
    # dermatologist next step -- and no enums, percentages or jargon
    # printed at the patient.
    assert "melanoma" in summary.lower()
    assert "red" in summary.lower()
    assert "as soon as possible" in summary.lower()
    assert "dermatologist" in summary.lower()
    assert "MALIGNANT" not in summary
    assert "82.0%" not in summary


def test_history_service_offline_fallback():
    """Verify HistoryService safely records scans and retrieves them in fallback mode."""
    service = HistoryService()
    pred = PredictionResult(
        top_class="nv",
        top_name="Melanocytic Nevi",
        risk_level=RiskLevel.BENIGN,
        raw_confidence=0.92,
        calibrated_confidence=0.90,
        temperature=1.25,
        uncertainty_score=0.08,
        probabilities=[]
    )
    
    img_bytes = b"fake_jpeg_image_content"
    heatmap_bytes = b"fake_heatmap_png_content"
    
    record = service.record_scan(pred, img_bytes, heatmap_bytes)
    assert record.id is not None
    assert record.predicted_class == "nv"
    assert record.risk_level == "BENIGN"
    # When Supabase is not configured, upload returns None — image_url should be empty string, not a fake URL
    assert record.image_url == ""
    assert record.heatmap_url is None
    
    recent = service.get_recent_scans(limit=5)
    assert len(recent) >= 1
    assert recent[0].predicted_class == "nv"


def test_history_service_device_scoping_prevents_collision():
    """Verify device_id isolates identical lesion names across different devices."""
    service = HistoryService()
    pred = {"predicted_class": "nv", "class_name": "Melanocytic Nevi", "confidence": 0.91}
    a = service.create_lesion_visit("Left forearm mole", pred, device_id="device-alpha")
    b = service.create_lesion_visit("Left forearm mole", pred, device_id="device-beta")
    assert a["lesion_id"] != b["lesion_id"]


def test_feedback_service_validates_class_names():
    """Verify FeedbackService rejects arbitrary non-taxonomy class keys."""
    from src.services.feedback_service import FeedbackService

    svc = FeedbackService()
    res = svc.record("CORRECT", "nv")
    assert res["total"] == 1
    try:
        svc.record("INCORRECT", "not_a_class")
        assert False, "Expected ValueError for invalid predicted_class"
    except ValueError:
        pass


def test_feedback_service_persists_and_rehydrates_from_client():
    """Verify FeedbackService writes to and rehydrates from its cloud client."""
    from src.services.feedback_service import FeedbackService

    class FakeCloudClient:
        def __init__(self):
            self.rows = []

        @property
        def is_connected(self):
            return True

        def insert_feedback(self, data):
            self.rows.append(data)
            return data

        def fetch_feedback(self):
            return list(self.rows)

    cloud = FakeCloudClient()
    svc1 = FeedbackService(client=cloud)
    svc1.record("INCORRECT", "nv", "mel")
    svc1.record("CORRECT", "bcc")
    assert len(cloud.rows) == 2

    # Simulate process restart with a fresh FeedbackService instance
    svc2 = FeedbackService(client=cloud)
    summary = svc2.summary()
    assert summary["total"] == 2
    assert summary["counts"] == {"INCORRECT": 1, "CORRECT": 1}
    assert summary["incorrect_class_pairs"] == {"nv->mel": 1}


def test_report_service_abstention_and_xml_escaping():
    """Verify PDF generation handles abstained scans and XML special characters safely."""
    from src.services.report_service import ReportService

    svc = ReportService()
    pdf_b64 = svc.generate_pdf_base64({
        "predicted_class": "mel",
        "class_name": "Melanoma <test & check>",
        "confidence": 0.42,
        "risk_level": "yellow",
        "risk_label": "Monitor & Review",
        "uncertainty": "high",
        "is_actionable": False,
        "llm_explanation": "Inconclusive scan <recheck & verify>.",
    })
    assert len(pdf_b64) > 1000


def test_history_service_preserves_valid_thumb_and_user_isolation():
    service = HistoryService()
    pred = {"predicted_class": "nv", "class_name": "Melanocytic Nevi", "confidence": 0.91}
    thumb = "data:image/jpeg;base64," + ("A" * 200)
    u1 = service.create_lesion_visit("Mole", pred, image_b64=thumb, user_id="uid-1")
    u2 = service.create_lesion_visit("Mole", pred, image_b64=thumb, user_id="uid-2")
    assert u1["lesion_id"] != u2["lesion_id"]

    t1 = service.get_lesion_history(u1["lesion_id"], user_id="uid-1")
    assert t1 is not None
    assert t1["visits"][0]["image_thumb"] == thumb
    assert t1["visits"][0]["change_detected"] is False
    assert t1["visits"][0]["change_reasons"] == []


def test_anonymous_writes_use_service_role_client():
    """A free, no-login scan has no user JWT.

    Under the RLS lockdown the anon key cannot insert into `scans`, so the write
    must go through service_role or the row is silently dropped.
    """
    from src.infrastructure.supabase_client import SupabaseCloudClient

    client = SupabaseCloudClient(url="https://example.supabase.co", key="anon-key",
                                 service_role_key="service-role-key")
    anon = object()
    service = object()
    client.client = anon
    client.service_client = service

    # No JWT: anonymous user, must write as service_role.
    assert client._write_client(None) is service
    # Signed-in user: stays scoped to that user's JWT path.
    assert client._write_client("some-user-jwt") is not service
    # No service_role configured: fall back rather than return None.
    client.service_client = None
    assert client._write_client(None) is anon
