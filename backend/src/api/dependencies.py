from functools import lru_cache
from typing import Optional
from fastapi import Header, HTTPException, status
from src.core.config import get_settings
from src.core.security import verify_admin_key
from src.infrastructure.onnx_engine import ONNXInferenceEngine
from src.infrastructure.supabase_client import SupabaseCloudClient
from src.services.feedback_service import FeedbackService
from src.services.geolocation_service import GeolocationService
from src.services.groq_service import GroqService
from src.services.history_service import HistoryService
from src.services.inference_service import InferenceService
from src.services.report_service import ReportService


def verify_admin_access(x_admin_key: Optional[str] = Header(None, alias="X-Admin-Key")) -> bool:
    """Validate administrator key header (X-Admin-Key) against configured secret.
    Fails closed: if ADMIN_API_KEY is unset, all administrator access is denied."""
    settings = get_settings()
    if not settings.ADMIN_API_KEY:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Administrator access is not configured on this server.",
        )
    if not x_admin_key or not verify_admin_key(x_admin_key, settings.ADMIN_API_KEY):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing administrator key.",
        )
    return True


@lru_cache()
def get_onnx_engine() -> ONNXInferenceEngine:
    settings = get_settings()
    return ONNXInferenceEngine(model_path=settings.MODEL_PATH)


@lru_cache()
def get_inference_service() -> InferenceService:
    settings = get_settings()
    engine = get_onnx_engine()
    temperature = engine.calibration_temperature or settings.DEFAULT_TEMPERATURE
    return InferenceService(engine=engine, temperature=temperature)


@lru_cache()
def get_groq_service() -> GroqService:
    settings = get_settings()
    return GroqService(api_key=settings.GROQ_API_KEY, model=settings.GROQ_MODEL)


@lru_cache()
def get_supabase_client() -> SupabaseCloudClient:
    settings = get_settings()
    return SupabaseCloudClient(url=settings.SUPABASE_URL, key=settings.SUPABASE_KEY)


@lru_cache()
def get_history_service() -> HistoryService:
    return HistoryService(client=get_supabase_client())


@lru_cache()
def get_feedback_service() -> FeedbackService:
    return FeedbackService(client=get_supabase_client())


@lru_cache()
def get_report_service() -> ReportService:
    return ReportService()


@lru_cache()
def get_geolocation_service() -> GeolocationService:
    return GeolocationService()
