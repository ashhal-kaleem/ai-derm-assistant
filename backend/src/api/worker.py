"""Standalone remote inference worker app for hosting the full 3-model v3 ensemble."""

import hmac
import io
import json
from typing import Any, Dict, Optional

from fastapi import FastAPI, File, Form, Header, HTTPException, UploadFile, status
from PIL import Image, ImageOps
from starlette.concurrency import run_in_threadpool

from src.core.config import get_settings
from src.infrastructure.ensemble_engine import V3EnsembleEngine

settings = get_settings()
engine = V3EnsembleEngine(model_dir=settings.MODEL_V3_DIR, threads=settings.ONNX_THREADS)

worker_app = FastAPI(title="DermAssist AI — v3 Inference Worker", docs_url=None, redoc_url=None)


def _check_worker_auth(authorization: Optional[str]) -> None:
    expected = settings.INFERENCE_WORKER_TOKEN
    if not expected:
        # A public worker without a token is an open inference endpoint
        # anyone can burn. Fail closed in production; local dev may run
        # tokenless.
        if settings.ENVIRONMENT == "production":
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Worker token is not configured.",
            )
        return
    token = ""
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    if not token or not hmac.compare_digest(token.encode("utf-8"), expected.encode("utf-8")):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid worker token.")


@worker_app.get("/health")
def worker_health() -> Dict[str, Any]:
    return {
        "status": "healthy" if engine.loaded and not engine.degraded else "degraded",
        "loaded": engine.loaded,
        "model_version": engine.model_version,
        "model_mode": engine.mode,
        "active_members": engine.active_member_names,
        "expected_members": engine.expected_member_names,
        "degraded": engine.degraded,
    }


@worker_app.post("/infer")
async def infer(
    file: UploadFile = File(...),
    metadata_json: str = Form("{}"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
) -> Dict[str, Any]:
    _check_worker_auth(authorization)
    raw = await file.read(4 * 1024 * 1024 + 1)
    if len(raw) > 4 * 1024 * 1024:
        raise HTTPException(status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail="Image too large.")
    try:
        image = ImageOps.exif_transpose(Image.open(io.BytesIO(raw))).convert("RGB")
    except Exception:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid image.")
    try:
        metadata = json.loads(metadata_json) if metadata_json else {}
    except json.JSONDecodeError:
        metadata = {}
    # CPU-bound: keep it off the event loop so /health stays answerable
    # while a prediction runs.
    logits, saliency = await run_in_threadpool(engine.run_inference, image, metadata)
    return {
        "logits": logits.tolist(),
        "saliency": saliency.tolist(),
        "model_version": engine.model_version,
    }
