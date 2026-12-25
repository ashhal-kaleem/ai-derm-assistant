import base64
import io
import logging
from datetime import datetime, timezone
from typing import Any, Dict, Optional
from PIL import Image, ImageOps

from starlette.concurrency import run_in_threadpool
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status

from src.api.dependencies import (
    get_current_user,
    get_places_service,
    get_groq_service,
    get_history_service,
    get_inference_service,
    get_optional_current_user,
    get_report_service,
    get_feedback_service,
    verify_admin_access,
)
from src.core.config import APP_VERSION, get_settings, is_real_secret
from src.core.rate_limit import enforce_rate_limit, enforce_standard_rate_limit, prediction_slot
from src.core.security import validate_image_payload
from src.api.schemas import (
    ClassProbabilityResponse,
    GeocodeResponse,
    ReverseGeocodeResponse,
    ClinicalSummaryRequest,
    ClinicalSummaryResponse,
    HeatmapResponse,
    ClinicItem,
    ClinicSearchResponse,
    CreateHistoryRequest,
    CreateHistoryResponse,
    HealthResponse,
    LesionHistoryResponse,
    PDFReportRequest,
    PDFReportResponse,
    PredictionResponse,
    FeedbackRequest,
    FeedbackResponse,
)
from src.domain.models import (
    PredictionResult,
    RiskLevel,
    categorize_uncertainty,
    map_risk_tier,
    CLASS_NAMES,
    normalize_anatomical_site,
)
from src.services.geocoding import GeocodeError, geocode, reverse_geocode
from src.services.places_service import EMPTY_MESSAGE, PlacesError, PlacesService
from src.services.groq_service import GroqService
from src.services.history_service import HistoryService
from src.services.inference_service import InferenceService
from src.services.report_service import ReportService
from src.services.feedback_service import FeedbackService
from src.services.quality_service import assess_image_quality

logger = logging.getLogger("dermassist.routes")

MAX_IMAGE_SIDE = 1024
ALLOWED_SEXES = ("male", "female", "other")

# What the patient is told when the model abstains. The result page shows the
# same statement (frontend/js/ui.js, ABSTAIN) and the PDF report prints it in
# the Clinical Analysis section, so the page and the report cannot disagree.
ABSTENTION_GUIDANCE = (
    "This image was inconclusive and no lesion type was assigned. "
    "Please retake the photo in focus with the lesion filling the frame and "
    "have any persistent, changing, bleeding, or suspicious lesion examined "
    "by a dermatologist."
)

router = APIRouter()


def build_patient_metadata(
    age: Optional[int],
    sex: Optional[str],
    anatomical_site: Optional[str],
    history_of_melanoma: Optional[bool] = None,
) -> Dict[str, Any]:
    """Validated, PII-safe patient context (never logged). Unknown values are dropped."""
    meta: Dict[str, Any] = {}
    if age is not None and 1 <= age <= 120:
        meta["age"] = age
    if sex:
        norm_sex = sex.strip().lower()
        if norm_sex in ALLOWED_SEXES:
            meta["sex"] = norm_sex
    if anatomical_site:
        # Only a site the model actually knows is accepted. This field reaches the
        # Groq prompt, so free text must not get through.
        clean_site = normalize_anatomical_site(anatomical_site)
        if clean_site:
            meta["anatomical_site"] = clean_site
    if history_of_melanoma is not None:
        meta["history_of_melanoma"] = bool(history_of_melanoma)
    return meta

@router.api_route("/", methods=["GET", "HEAD"], tags=["Discovery"])
def api_root():
    """Canonical API Service Discovery Manifest for headless clients and developers."""
    settings = get_settings()
    docs_status = "/docs" if (settings.ENABLE_DOCS or settings.ENVIRONMENT != "production") else "disabled_in_production"
    return {
        "service": "DermAssist AI — Clinical Inference Engine",
        "version": APP_VERSION,
        "status": "operational",
        "docs_url": docs_status,
        "endpoints": {
            "predict": "POST /predict",
            "feedback": "POST /feedback",
            "clinical_summary": "POST /clinical-summary",
            "report": "POST /report",
            "history": "POST /history",
            "lesions": "GET /history/lesions",
            "lesion_timeline": "GET /history/{lesion_id}",
            "clinics": "GET /clinics",
            "health": "GET /health"
        },
        "compliance": "Educational & Clinical Triage Assistance (Non-FDA/CE Medical Device)"
    }


@router.api_route("/health", methods=["GET", "HEAD"], response_model=HealthResponse, tags=["Monitoring"])
def health_check():
    """Liveness & Readiness probe for container orchestrators and monitoring."""
    onnx_loaded = False
    model_version = "unknown"
    model_mode = "unavailable"
    active_members = []
    expected_members = []
    degraded = True
    try:
        service = get_inference_service()
        engine = service.engine
        onnx_loaded = engine is not None and engine.session is not None
        if engine is not None:
            model_version = engine.model_version
            model_mode = engine.mode
            active_members = engine.active_member_names
            expected_members = engine.expected_member_names
            degraded = engine.degraded
    except Exception:
        onnx_loaded = False

    supabase_ok = False
    try:
        hist_service = get_history_service()
        supabase_ok = hist_service.client.check_connection()
    except Exception:
        supabase_ok = False

    return HealthResponse(
        status="healthy" if onnx_loaded and not degraded else "degraded",
        onnx_model_loaded=onnx_loaded,
        model_version=model_version,
        model_mode=model_mode,
        active_members=active_members,
        expected_members=expected_members,
        degraded=degraded,
        groq_configured=is_real_secret(get_settings().GROQ_API_KEY),
        supabase_configured=supabase_ok,
        timestamp=datetime.now(timezone.utc).isoformat(),
    )

@router.post("/predict", response_model=PredictionResponse, tags=["Inference"], dependencies=[Depends(enforce_rate_limit)])
async def predict_lesion(
    file: UploadFile = File(..., description="Dermatoscopic skin lesion image file (JPEG/PNG)"),
    generate_summary: bool = Query(True, description="Whether to generate Groq LPU clinical advice"),
    save_to_cloud: bool = Query(True, description="Persist image and prediction to Supabase Cloud"),
    include_heatmap: bool = Query(True, description="Compute the occlusion heatmap inline; false returns the prediction first and the client fetches /heatmap after"),
    age: Optional[int] = Form(None, ge=1, le=120, description="Optional patient age (1-120)"),
    sex: Optional[str] = Form(None, description="Optional patient biological sex ('male', 'female', 'other')"),
    anatomical_site: Optional[str] = Form(None, max_length=64, description="Optional lesion anatomical location"),
    history_of_melanoma: Optional[bool] = Form(None, description="Optional personal or familial history of melanoma"),
    inference_service: InferenceService = Depends(get_inference_service),
    groq_service: GroqService = Depends(get_groq_service),
    history_service: HistoryService = Depends(get_history_service),
    current_user: Optional[Dict[str, str]] = Depends(get_optional_current_user),
):
    """
        Run DermAssist v3 ensemble ONNX inference (image + age/sex/site), temperature calibration, melanoma threshold, and occlusion-sensitivity visualization.
    Conforms directly to PRD v2.0 mobile contract.
    """
    if not file.content_type or not file.content_type.startswith("image/"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid file type. Please upload a valid image (JPEG/PNG).",
        )

    # Read at most limit+1 bytes so an oversized upload is never fully loaded.
    max_bytes = get_settings().MAX_UPLOAD_SIZE_MB * 1024 * 1024
    contents = await file.read(max_bytes + 1)
    is_valid, validation_err = validate_image_payload(contents, max_bytes=max_bytes)
    if not is_valid:
        err_msg = validation_err or "Invalid image payload."
        if "exceeds" in err_msg:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail=err_msg,
            )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=err_msg,
        )

    try:
        raw_img = Image.open(io.BytesIO(contents))
        # Let JPEG decode at reduced scale instead of full 12MP resolution.
        raw_img.draft("RGB", (MAX_IMAGE_SIDE, MAX_IMAGE_SIDE))
        image = ImageOps.exif_transpose(raw_img)
        # Phone photos (12MP+) blow past the 512 MB Render limit during the
        # full-resolution heatmap overlay. The v3 models resize to 448 first, so
        # cap the working image size; predictions are unaffected.
        image.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE), Image.Resampling.BILINEAR)
    except Exception:
        logger.exception("Failed to decode image")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Failed to decode image. Please ensure it is a valid, uncorrupted JPEG/PNG image.",
        )

    quality = assess_image_quality(image)
    if not quality.acceptable:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "code": "IMAGE_QUALITY_INSUFFICIENT",
                "message": quality.reason,
                "sharpness": quality.sharpness,
                "contrast": quality.contrast,
            },
        )

    # Patient metadata feeds the v3 model (age, sex, anatomical site); missing
    # values are encoded exactly like missing values in training.
    patient_meta = build_patient_metadata(age, sex, anatomical_site, history_of_melanoma)
    model_metadata: Dict[str, Any] = {
        "age": patient_meta.get("age"),
        "sex": patient_meta.get("sex"),
        "anatomical_site": patient_meta.get("anatomical_site"),
    }

    try:
        # One model run at a time keeps the instance inside its memory limit.
        async with prediction_slot():
            prediction = await run_in_threadpool(inference_service.predict, image, model_metadata, include_heatmap)
    except HTTPException:
        raise
    except Exception:
        logger.exception("Inference failed")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Image analysis failed. Please try again later.",
        )

    # 1. Map to PRD v2.0 3-Tier Risk Badge (green / yellow / red)
    v2_risk_level, v2_risk_label = map_risk_tier(prediction.top_class)
    if not prediction.is_actionable:
        v2_risk_level, v2_risk_label = "yellow", "Monitor"
    if prediction.routing_zone == "red" and prediction.risk_level.value == "MALIGNANT":
        v2_risk_level, v2_risk_label = "red", "See doctor urgently"
    # Sync routing_zone back: a benign class routed yellow (moderate confidence)
    # must not display a green badge — that would mislead the user.
    if prediction.routing_zone == "yellow" and v2_risk_level == "green":
        v2_risk_level, v2_risk_label = "yellow", "Monitor"
    v2_uncertainty = categorize_uncertainty(prediction.uncertainty_score)
    probs_by_code = {p.code: float(p.probability) for p in prediction.probabilities}
    all_probs = [probs_by_code.get(c, 0.0) for c in CLASS_NAMES]

    # 2. Generate Groq clinical advisory summary
    clinical_summary = None
    if not prediction.is_actionable:
        # An abstention carries the same guidance whether or not a summary was
        # requested: the result page and the PDF report both print this text,
        # so it must never be missing.
        clinical_summary = ABSTENTION_GUIDANCE
    elif generate_summary:
        try:
            clinical_summary = await run_in_threadpool(
                groq_service.generate_clinical_summary,
                prediction,
                patient_metadata=patient_meta if patient_meta else None,
                # The badge the patient sees, not the class-level risk.
                triage_zone=v2_risk_level,
                triage_label=v2_risk_label,
            )
            prediction.clinical_summary = clinical_summary
        except Exception:
            clinical_summary = None

    # 3. Base64 encode occlusion-sensitivity heatmap
    heatmap_b64 = None
    if prediction.saliency_heatmap_bytes:
        heatmap_b64 = base64.b64encode(prediction.saliency_heatmap_bytes).decode("utf-8")

    # 4. Optional cloud persistence (re-encode sanitized RGB image to strip EXIF/GPS metadata)
    saved_record = None
    # Persist whenever the caller asked for it. record_scan handles the
    # not-configured case itself (it falls back to the in-process store), and
    # the app is free to use with no login, so an anonymous request must save
    # too. The old guard here only ever persisted for signed-in users.
    if save_to_cloud:
        try:
            clean_buf = io.BytesIO()
            image.convert("RGB").save(clean_buf, format="JPEG", quality=90)
            sanitized_bytes = clean_buf.getvalue()
            saved_record = await run_in_threadpool(
                history_service.record_scan,
                prediction=prediction,
                image_bytes=sanitized_bytes,
                heatmap_bytes=prediction.saliency_heatmap_bytes,
                head_version=inference_service.engine.head_version,
                user_id=current_user["id"] if current_user else None,
                user_jwt=current_user.get("access_token") if current_user else None,
            )
        except Exception as exc:
            logger.warning(f"Cloud persistence failed (non-fatal): {exc}")

    probs_response = [
        ClassProbabilityResponse(
            class_code=p.code,
            class_name=p.name,
            probability=p.probability,
            risk_level=p.risk_level.value,
        )
        for p in prediction.probabilities
    ]

    return PredictionResponse(
        # PRD v2.0 Canonical Contract
        predicted_class=prediction.top_class,
        class_name=prediction.top_name,
        confidence=prediction.calibrated_confidence,
        risk_level=v2_risk_level,
        risk_label=v2_risk_label,
        all_probs=all_probs,
        uncertainty=v2_uncertainty,
        heatmap_b64=f"data:image/jpeg;base64,{heatmap_b64}" if heatmap_b64 else None,
        llm_explanation=clinical_summary,
        is_actionable=prediction.is_actionable,
        abstention_reason=prediction.abstention_reason,
        routing_zone=prediction.routing_zone,
        scan_id=saved_record.id if saved_record else None,
        quality={
            "acceptable": quality.acceptable,
            "sharpness": quality.sharpness,
            "contrast": quality.contrast,
            "skin_detected": quality.skin_detected,
            "skin_fraction": quality.skin_fraction,
        },
        probabilities=probs_response,
        model_version=(
            inference_service.engine.model_version
            if inference_service.engine is not None
            else "unknown"
        ),
    )


@router.post("/feedback", response_model=FeedbackResponse, tags=["Monitoring"], dependencies=[Depends(enforce_standard_rate_limit)])
def submit_feedback(
    payload: FeedbackRequest,
    feedback_service: FeedbackService = Depends(get_feedback_service),
):
    try:
        return feedback_service.record(payload.feedback, payload.predicted_class, payload.corrected_class)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@router.get("/feedback/summary", response_model=FeedbackResponse, tags=["Monitoring"])
def feedback_summary(
    feedback_service: FeedbackService = Depends(get_feedback_service),
    _admin_verified: bool = Depends(verify_admin_access),
):
    return feedback_service.summary()


@router.post("/report", response_model=PDFReportResponse, tags=["Reports"], dependencies=[Depends(enforce_standard_rate_limit)])
def generate_pdf_report(
    payload: PDFReportRequest,
    report_service: ReportService = Depends(get_report_service),
):
    """
    Generate downloadable vector PDF clinical report for patient-to-doctor consultations.
    """
    try:
        pdf_b64 = report_service.generate_pdf_base64(
            prediction=payload.prediction,
            history=payload.history,
            original_image_b64=payload.image_b64,
        )
        return PDFReportResponse(pdf_b64=pdf_b64)
    except Exception:
        logger.exception("PDF generation failed")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="PDF generation failed. Please try again later.",
        )


@router.get("/history", tags=["History"], dependencies=[Depends(enforce_standard_rate_limit)])
def get_scan_history(
    limit: int = Query(10, ge=1, le=100),
    history_service: HistoryService = Depends(get_history_service),
    current_user: Dict[str, str] = Depends(get_current_user),
):
    """Fetch authenticated user's recent skin lesion scans from Supabase Cloud."""
    return history_service.get_recent_scans(
        limit=limit,
        user_id=current_user["id"],
        user_jwt=current_user.get("access_token"),
    )


@router.post("/history", response_model=CreateHistoryResponse, tags=["History"], dependencies=[Depends(enforce_standard_rate_limit)])
def create_longitudinal_visit(
    payload: CreateHistoryRequest,
    history_service: HistoryService = Depends(get_history_service),
    current_user: Dict[str, str] = Depends(get_current_user),
):
    """
    Save a diagnostic analysis under a named lesion for authenticated longitudinal tracking.
    """
    res = history_service.create_lesion_visit(
        lesion_name=payload.lesion_name,
        prediction=payload.prediction,
        image_b64=payload.image_b64,
        notes=payload.notes,
        device_id=payload.device_id,
        user_id=current_user["id"],
        user_jwt=current_user.get("access_token"),
    )
    return CreateHistoryResponse(visit_id=res["visit_id"], lesion_id=res["lesion_id"])


@router.get("/history/lesions", response_model=list[LesionHistoryResponse], tags=["History"], dependencies=[Depends(enforce_standard_rate_limit)])
def list_user_lesions(
    history_service: HistoryService = Depends(get_history_service),
    current_user: Dict[str, str] = Depends(get_current_user),
):
    """List all tracked lesions and visit timelines for the authenticated user across devices."""
    return history_service.list_user_lesions(
        user_id=current_user["id"],
        user_jwt=current_user.get("access_token"),
    )


@router.get("/history/{lesion_id}", response_model=LesionHistoryResponse, tags=["History"], dependencies=[Depends(enforce_standard_rate_limit)])
def get_lesion_timeline(
    lesion_id: str,
    history_service: HistoryService = Depends(get_history_service),
    current_user: Dict[str, str] = Depends(get_current_user),
):
    """
    Retrieve visit timeline, dates, and risk level progression for an authenticated user's tracked lesion.
    """
    data = history_service.get_lesion_history(
        lesion_id,
        user_id=current_user["id"],
        user_jwt=current_user.get("access_token"),
    )
    if not data:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Lesion with ID '{lesion_id}' not found.",
        )
    return data


@router.get(
    "/clinics",
    response_model=ClinicSearchResponse,
    responses={
        200: {
            "model": ClinicSearchResponse,
            "description": "An empty list with status unavailable when the map source could not answer",
        }
    },
    tags=["Geolocation"],
    dependencies=[Depends(enforce_standard_rate_limit)],
)
def find_nearby_clinics(
    lat: float = Query(..., ge=-90, le=90, description="User latitude"),
    lon: float = Query(..., ge=-180, le=180, description="User longitude"),
    radius_km: float = Query(
        25.0, gt=0, le=50, description="Search radius in kilometers (default 25, max 50)"
    ),
    places: PlacesService = Depends(get_places_service),
):
    """
    Nearby dermatologists and skin clinics from Google Places (New).

    One Text Search call answers the whole list, so there is no tier to wait on
    and nothing to widen. A Google failure or an exhausted monthly allowance comes
    back as 200 with status "unavailable" and a reason: a map source that could not
    answer is not this page failing, and a 5xx turned an honest "we could not
    check" into an error state in the browser. The list is empty in that case,
    never stale and never invented.
    """
    try:
        result = places.search(lat=lat, lon=lon, radius_km=radius_km)
    except PlacesError as exc:
        logger.warning(f"Clinic search unavailable ({exc.reason}): {exc}")
        return ClinicSearchResponse(
            clinics=[],
            status="unavailable",
            message=exc.user_message,
            reason=exc.reason,
        )
    return ClinicSearchResponse(
        clinics=[ClinicItem(**clinic) for clinic in result.clinics],
        message=None if result.clinics else EMPTY_MESSAGE,
        source=result.source,
        attribution=result.attribution,
        radius_km=result.radius_km,
    )


@router.get(
    "/geocode",
    response_model=GeocodeResponse,
    responses={404: {"description": "No place matched"}, 503: {"description": "Geocoder unavailable"}},
    tags=["Geolocation"],
    dependencies=[Depends(enforce_standard_rate_limit)],
)
def geocode_place(q: str = Query(..., min_length=2, max_length=120, description="Town, area or postcode")):
    """Resolve a typed place to coordinates, for a browser that refuses geolocation."""
    try:
        match = geocode(q)
    except GeocodeError as exc:
        logger.warning(f"Geocoder unavailable: {exc}")
        raise HTTPException(status_code=503, detail="The place lookup is unavailable right now.")
    if not match:
        raise HTTPException(status_code=404, detail="Could not find that place.")
    return GeocodeResponse(**match)


@router.get(
    "/reverse-geocode",
    response_model=ReverseGeocodeResponse,
    responses={404: {"description": "No name for that spot"}, 503: {"description": "Geocoder unavailable"}},
    tags=["Geolocation"],
    dependencies=[Depends(enforce_standard_rate_limit)],
)
def reverse_geocode_place(
    lat: float = Query(..., ge=-90, le=90, description="Latitude"),
    lon: float = Query(..., ge=-180, le=180, description="Longitude"),
):
    """Name the city at these coordinates, so the page can show which place it searched from."""
    try:
        match = reverse_geocode(lat, lon)
    except GeocodeError as exc:
        logger.warning(f"Reverse geocoder unavailable: {exc}")
        raise HTTPException(status_code=503, detail="The place lookup is unavailable right now.")
    if not match:
        raise HTTPException(status_code=404, detail="Could not name that spot.")
    return ReverseGeocodeResponse(lat=lat, lon=lon, **match)



@router.post("/heatmap", response_model=HeatmapResponse, tags=["Inference"], dependencies=[Depends(enforce_rate_limit)])
async def heatmap_endpoint(
    file: UploadFile = File(..., description="Same lesion image sent to /predict"),
    target_class: str = Form(..., description="Class code the heatmap explains, from the /predict result"),
    age: Optional[int] = Form(None, ge=1, le=120),
    sex: Optional[str] = Form(None),
    anatomical_site: Optional[str] = Form(None, max_length=64),
    inference_service: InferenceService = Depends(get_inference_service),
):
    """Occlusion heatmap on its own, so /predict can return the result first.

    The occlusion passes are most of compact-mode prediction time; the
    client shows the prediction, then calls this for the overlay. Same
    validation and one-at-a-time slot as /predict. Explainability only:
    nothing here changes the prediction.
    """
    if target_class not in CLASS_NAMES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unknown target_class.")
    if not file.content_type or not file.content_type.startswith("image/"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid file type. Please upload a valid image (JPEG/PNG).")
    max_bytes = get_settings().MAX_UPLOAD_SIZE_MB * 1024 * 1024
    contents = await file.read(max_bytes + 1)
    is_valid, validation_err = validate_image_payload(contents, max_bytes=max_bytes)
    if not is_valid:
        code = status.HTTP_413_CONTENT_TOO_LARGE if validation_err and "exceeds" in validation_err else status.HTTP_400_BAD_REQUEST
        raise HTTPException(status_code=code, detail=validation_err or "Invalid image payload.")
    try:
        raw_img = Image.open(io.BytesIO(contents))
        raw_img.draft("RGB", (MAX_IMAGE_SIDE, MAX_IMAGE_SIDE))
        image = ImageOps.exif_transpose(raw_img)
        image.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE), Image.Resampling.BILINEAR)
    except Exception:
        logger.exception("Failed to decode image")
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Failed to decode image. Please ensure it is a valid, uncorrupted JPEG/PNG image.")
    patient_meta = build_patient_metadata(age, sex, anatomical_site)
    model_metadata: Dict[str, Any] = {
        "age": patient_meta.get("age"),
        "sex": patient_meta.get("sex"),
        "anatomical_site": patient_meta.get("anatomical_site"),
    }
    try:
        async with prediction_slot():
            heatmap_png = await run_in_threadpool(
                inference_service.heatmap_jpeg, image, model_metadata, target_class
            )
    except HTTPException:
        raise
    except Exception:
        logger.exception("Heatmap failed")
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Heatmap generation failed. Please try again later.")
    return HeatmapResponse(
        heatmap_b64="data:image/jpeg;base64," + base64.b64encode(heatmap_png).decode("utf-8")
    )


@router.post("/clinical-summary", response_model=ClinicalSummaryResponse, tags=["Advisory"], dependencies=[Depends(enforce_rate_limit)])
async def generate_summary_endpoint(
    payload: ClinicalSummaryRequest,
    groq_service: GroqService = Depends(get_groq_service),
):
    """
    Generate real-time doctor-ready clinical interpretation using Groq (openai/gpt-oss-120b, fallback gpt-oss-20b).
    """
    try:
        risk_level_enum = RiskLevel(payload.risk_level)
    except ValueError:
        risk_level_enum = RiskLevel.BENIGN

    dummy_pred = PredictionResult(
        top_class=payload.top_class,
        top_name=payload.top_name,
        risk_level=risk_level_enum,
        raw_confidence=payload.calibrated_confidence,
        calibrated_confidence=payload.calibrated_confidence,
        temperature=payload.temperature,
        uncertainty_score=payload.uncertainty_score,
        probabilities=[],
    )

    patient_meta = build_patient_metadata(
        payload.age, payload.sex, payload.anatomical_site, payload.history_of_melanoma
    )

    summary_text = await run_in_threadpool(
        groq_service.generate_clinical_summary,
        dummy_pred,
        patient_metadata=patient_meta if patient_meta else None,
        triage_zone=payload.triage_zone,
        triage_label=payload.triage_label,
        runner_up=(
            {
                "class_code": payload.runner_up_class,
                "name": payload.runner_up_name,
                "probability": payload.runner_up_probability,
            }
            if payload.runner_up_class
            else None
        ),
    )
    return ClinicalSummaryResponse(clinical_summary=summary_text, model=groq_service.model)
