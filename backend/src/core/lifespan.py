import logging
from contextlib import asynccontextmanager
from fastapi import FastAPI

from src.api.dependencies import get_inference_service

logger = logging.getLogger("dermassist.lifespan")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan manager: loads ONNX sessions without blocking cold starts."""
    logger.info("Initializing DermAssist AI Engine...")

    try:
        service = get_inference_service()
        logger.info(f"Inference engine initialized: {type(service.engine).__name__} ({service.engine.model_version})")
    except Exception as exc:
        logger.warning(f"ONNX Model initialization warning (non-fatal): {exc}")

    yield

    logger.info("DermAssist AI Engine shutdown complete.")
