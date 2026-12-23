"""CORS policy in one place.

The allowlist comes from Settings (ALLOWED_ORIGINS plus ALLOWED_ORIGIN_REGEX),
which reads the environment and strips any wildcard, so this module never has to
decide what is safe. Credentials stay allowed because every accepted origin is a
concrete one.
"""

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from src.core.config import Settings


def configure_cors(app: FastAPI, settings: Settings) -> None:
    """Attach the CORS middleware to the app."""
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.ALLOWED_ORIGINS),
        allow_origin_regex=settings.ALLOWED_ORIGIN_REGEX,
        allow_credentials=True,
        allow_methods=["GET", "POST", "HEAD", "OPTIONS"],
        allow_headers=["*"],
    )
