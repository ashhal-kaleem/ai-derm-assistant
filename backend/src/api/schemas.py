from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


class ClassProbabilityResponse(BaseModel):
    class_code: str
    class_name: str
    probability: float
    risk_level: str


class PredictionResponse(BaseModel):
    # PRD v2.0 Canonical Contract
    predicted_class: str
    class_name: str
    confidence: float
    risk_level: str                      # "green" | "yellow" | "red"
    risk_label: str                      # "Benign" | "Monitor" | "See doctor urgently"
    all_probs: List[float] = Field(default_factory=list)
    uncertainty: str = "low"             # "low" | "medium" | "high"
    heatmap_b64: Optional[str] = None
    llm_explanation: Optional[str] = None
    is_actionable: bool = True
    abstention_reason: Optional[str] = None
    routing_zone: str = "yellow"
    scan_id: Optional[str] = None
    quality: Optional[Dict[str, Any]] = None

    probabilities: List[ClassProbabilityResponse] = Field(default_factory=list)

    # Which model actually served this prediction. The engine already tracks it
    # (e.g. "dermassist-v3-ensemble-compact-eva02_small"); without it in the
    # response nobody can tell compact mode from the full ensemble.
    model_version: str = "unknown"


class HeatmapResponse(BaseModel):
    heatmap_b64: str


class ClinicalSummaryRequest(BaseModel):
    top_class: str
    top_name: str
    risk_level: str
    calibrated_confidence: float
    temperature: float = 1.0
    uncertainty_score: float = 0.0
    age: Optional[int] = Field(None, ge=1, le=120, description="Optional patient age in years")
    sex: Optional[str] = Field(None, description="Optional patient biological sex ('male', 'female', 'other')")
    anatomical_site: Optional[str] = Field(None, max_length=64, description="Optional lesion anatomical site")
    history_of_melanoma: Optional[bool] = Field(None, description="Optional personal or familial history of melanoma")
    # The tier the visitor actually sees (green/yellow/red routing zone).
    # Without it the note is written from class-level risk alone and can
    # read calmer than the badge -- the exact failure the validator exists
    # to prevent. Optional for older clients; server derives a safe tier.
    triage_zone: Optional[str] = Field(None, max_length=16)
    triage_label: Optional[str] = Field(None, max_length=64)
    runner_up_class: Optional[str] = Field(None, max_length=16)
    runner_up_name: Optional[str] = Field(None, max_length=80)
    runner_up_probability: Optional[float] = Field(None, ge=0.0, le=1.0)


class ClinicalSummaryResponse(BaseModel):
    clinical_summary: str
    model: Optional[str] = None


class HealthResponse(BaseModel):
    status: str
    onnx_model_loaded: bool
    # Exact model configuration serving this deployment. The validated
    # metrics apply only when model_mode is "full_ensemble"; a compact
    # deployment must be visible here rather than inferred from config.
    model_version: str = "unknown"
    model_mode: str = "unavailable"  # full_ensemble | full_ensemble_selective_int8 | compact | worker | unavailable
    active_members: List[str] = Field(default_factory=list)
    expected_members: List[str] = Field(default_factory=list)
    degraded: bool = True
    groq_configured: bool
    supabase_configured: bool
    timestamp: str


class FeedbackRequest(BaseModel):
    feedback: str
    predicted_class: str
    corrected_class: Optional[str] = None


class FeedbackResponse(BaseModel):
    counts: Dict[str, int]
    incorrect_class_pairs: Dict[str, int]
    total: int


class PDFReportRequest(BaseModel):
    prediction: Dict[str, Any]
    history: Optional[List[Dict[str, Any]]] = None
    # The submitted photo, downscaled by the client. Optional: a report is still
    # generated without it, just with the heatmap alone.
    image_b64: Optional[str] = None


class PDFReportResponse(BaseModel):
    pdf_b64: str


class CreateHistoryRequest(BaseModel):
    lesion_name: str
    prediction: Dict[str, Any]
    image_b64: Optional[str] = None
    notes: Optional[str] = None
    device_id: Optional[str] = Field(None, max_length=128)


class CreateHistoryResponse(BaseModel):
    visit_id: str
    lesion_id: str


class LesionVisitItem(BaseModel):
    visit_id: str
    date: str
    predicted_class: str
    class_name: str
    confidence: float
    risk_level: str
    risk_label: str
    image_thumb: Optional[str] = None
    llm_explanation: Optional[str] = None
    change_detected: bool = False
    change_reasons: List[str] = Field(default_factory=list)


class LesionHistoryResponse(BaseModel):
    lesion_id: str
    lesion_name: str
    visits: List[LesionVisitItem]


class ClinicItem(BaseModel):
    """One clinic row. Deliberately no phone and no rating: both are Google
    Enterprise-tier fields, and the list stays on the Pro tier."""

    name: str
    lat: float
    lon: float
    distance_km: Optional[float] = None
    address: Optional[str] = None
    category: Optional[str] = None
    is_dermatology: bool = False
    directions_url: str
    # The Google Maps listing for this place, when Google returned one.
    maps_url: Optional[str] = None


class GeocodeResponse(BaseModel):
    lat: float
    lon: float
    label: str


class ReverseGeocodeResponse(BaseModel):
    lat: float
    lon: float
    city: str
    label: str


class ClinicSearchResponse(BaseModel):
    clinics: List[ClinicItem]
    status: str = "ok"
    message: Optional[str] = None
    # The source that answered: "google" (Places API New).
    source: Optional[str] = None
    # The attribution Google requires; the page prints it with the data.
    attribution: Optional[str] = None
    # The radius that was searched, so the page never labels a 25 km list as 10 km.
    radius_km: Optional[float] = None
    # Why the search failed, when it did: "quota" means the monthly allowance is
    # spent, "google_error" and "unreachable" are worth retrying later, and
    # "not_configured" means the server has no key.
    reason: Optional[str] = None
