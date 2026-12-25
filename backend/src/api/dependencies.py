from functools import lru_cache
from typing import Dict, Optional
from fastapi import Header, HTTPException, status
from src.core.config import get_settings
from src.core.security import verify_admin_key
from src.infrastructure.ensemble_engine import V3EnsembleEngine
from src.infrastructure.supabase_client import SupabaseCloudClient
from src.services.feedback_service import FeedbackService
from src.services.places_service import PlacesService
from src.services.places_usage import PlacesUsage
from src.services.groq_service import GroqService
from src.services.history_service import HistoryService
from src.services.inference_service import InferenceService
from src.services.report_service import ReportService


def verify_admin_access(x_admin_key: Optional[str] = Header(None, alias="X-Admin-Key")) -> bool:
    """Validate administrator key header (X-Admin-Key) against configured secret.

    Fails closed: when ADMIN_API_KEY is not configured, admin routes are disabled.
    """
    settings = get_settings()
    if not settings.ADMIN_API_KEY:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Admin access is not configured on this server.",
        )
    if not x_admin_key or not verify_admin_key(x_admin_key, settings.ADMIN_API_KEY):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing administrator key.",
        )
    return True


def _extract_bearer_token(authorization: Optional[str]) -> Optional[str]:
    if not authorization:
        return None
    parts = authorization.strip().split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
        return None
    return parts[1].strip()


def get_current_user(
    authorization: Optional[str] = Header(None, alias="Authorization"),
) -> Dict[str, str]:
    """Require and verify a Supabase Auth Bearer JWT for user-scoped history endpoints."""
    token = _extract_bearer_token(authorization)
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required. Sign in to access personal history.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    client = get_supabase_client()
    if not client.is_connected:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication service is not configured on this server.",
        )
    user = client.verify_access_token(token)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired authentication token.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return {**user, "access_token": token}


def get_optional_current_user(
    authorization: Optional[str] = Header(None, alias="Authorization"),
) -> Optional[Dict[str, str]]:
    """Verify Bearer JWT if supplied; return None for anonymous screening requests."""
    if not authorization:
        return None
    return get_current_user(authorization)


@lru_cache()
def get_onnx_engine():
    """DermAssist v3 ensemble engine (full ensemble, compact INT8, or remote worker)."""
    settings = get_settings()
    return V3EnsembleEngine(
        model_dir=settings.MODEL_V3_DIR,
        threads=settings.ONNX_THREADS,
        worker_url=settings.INFERENCE_WORKER_URL,
        worker_token=settings.INFERENCE_WORKER_TOKEN,
        worker_timeout=settings.INFERENCE_WORKER_TIMEOUT_SECONDS,
    )


def get_model_version() -> str:
    return get_onnx_engine().model_version


@lru_cache()
def get_inference_service() -> InferenceService:
    settings = get_settings()
    engine = get_onnx_engine()
    temp = (
        engine.calibration_temperature
        if engine.calibration_temperature is not None
        else settings.DEFAULT_TEMPERATURE
    )
    return InferenceService(
        engine=engine,
        temperature=temp,
        mel_threshold=engine.mel_threshold,
    )


@lru_cache()
def get_groq_service() -> GroqService:
    settings = get_settings()
    return GroqService(
        api_key=settings.GROQ_API_KEY,
        model=settings.GROQ_MODEL,
        timeout=settings.GROQ_TIMEOUT_SECONDS,
    )


@lru_cache()
def get_supabase_client() -> SupabaseCloudClient:
    settings = get_settings()
    return SupabaseCloudClient(
        url=settings.SUPABASE_URL,
        key=settings.SUPABASE_KEY,
        service_role_key=settings.SUPABASE_SERVICE_ROLE_KEY,
    )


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
def get_places_service() -> PlacesService:
    """Google Places (New) client, with the monthly counter attached."""
    settings = get_settings()
    return PlacesService(
        api_key=settings.GOOGLE_MAPS_API_KEY,
        usage=PlacesUsage(client=get_supabase_client(), cap=settings.PLACES_MONTHLY_CAP),
    )
