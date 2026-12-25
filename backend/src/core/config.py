import json
import logging
from pathlib import Path
from functools import lru_cache
from typing import Annotated, Any, List, Optional
from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


APP_VERSION = "3.0.0"  # v3 ensemble backend

logger = logging.getLogger(__name__)

# Values shipped in .env.example are placeholders, not credentials. A health
# check must not report them as configured.
_PLACEHOLDER_PREFIXES = ("your_", "your-", "changeme", "change-me", "replace_me", "replace-me", "xxx")


def is_real_secret(value: Optional[str]) -> bool:
    """True only when a secret-looking setting holds a real value, not a placeholder."""
    if not value:
        return False
    v = value.strip().lower()
    return bool(v) and not v.startswith(_PLACEHOLDER_PREFIXES)


# No deployed hostname lives in this file. The production origin comes from
# ALLOWED_ORIGINS in the environment; the regex below covers this project's own
# deployments and branch aliases by pattern, so a new deploy still matches
# without anyone editing the repo.
DEFAULT_ALLOWED_ORIGINS: tuple = (
    "http://localhost:3000",
    "http://localhost:5173",
    "http://127.0.0.1:3000",
    "http://127.0.0.1:5173",
)

# Project prefix plus any deployment hash, then the team-scoped aliases Vercel
# gives branch previews. Anchored, no wildcard, no literal deployment URL.
DEFAULT_ALLOWED_ORIGIN_REGEX: str = (
    r"^https://frontend-tan-three-[a-z0-9]+\.vercel\.app$"
    r"|^https://frontend-[a-z0-9]+-ashhal-kaleem1\.vercel\.app$"
    r"|^https://frontend-git-[a-z0-9-]+-ashhal-kaleem1\.vercel\.app$"
)


class Settings(BaseSettings):
    """Centralized Application Configuration (Single Source of Truth)."""

    # Model & Inference
    # DermAssist v3 ensemble (ConvNeXt-V2-T + EfficientNetV2-S + EVA02-S).
    # checkpoints/v3/ holds model_v3.json (classes, preprocessing, temperature,
    # melanoma threshold) and the member .onnx files.
    MODEL_V3_DIR: Optional[str] = None  # default: backend/checkpoints/v3
    # 1 thread measured faster than 2 on the 1-vCPU free hosts this runs
    # on (compact prediction 10.0 s vs 11.9 s local 1-CPU, 2026-12-25);
    # extra threads just contend. Override via env on bigger hosts.
    ONNX_THREADS: int = 1
    DEFAULT_TEMPERATURE: float = 1.0
    INFERENCE_WORKER_URL: Optional[str] = None  # optional external ONNX worker base URL
    INFERENCE_WORKER_TOKEN: Optional[str] = Field(default=None, repr=False)
    # Covers a free-host worker waking from idle plus inference.
    INFERENCE_WORKER_TIMEOUT_SECONDS: float = 90.0
    
    # Groq LPU Clinical Narrative (Secret masked in __repr__)
    GROQ_API_KEY: Optional[str] = Field(default=None, repr=False)
    GROQ_MODEL: str = "openai/gpt-oss-120b"
    GROQ_TIMEOUT_SECONDS: float = 8.0  # per request; on timeout the static summary is used

    # Google Places API (New) for the clinic finder. Server-side only: the key
    # never reaches the browser. Empty means the clinic search reports itself
    # unconfigured instead of failing a request.
    GOOGLE_MAPS_API_KEY: Optional[str] = Field(default=None, repr=False)
    # Monthly guard for Text Search Pro (35,000/month with India pricing).
    PLACES_MONTHLY_CAP: int = 32000
    
    # Supabase Persistence (Secret masked in __repr__)
    SUPABASE_URL: Optional[str] = None
    SUPABASE_KEY: Optional[str] = Field(default=None, repr=False)
    SUPABASE_SERVICE_ROLE_KEY: Optional[str] = Field(default=None, repr=False)
    SUPABASE_BUCKET: str = "scans"
    SUPABASE_JWT_SECRET: Optional[str] = Field(default=None, repr=False)
    
    # Security, Access Control & Hardening
    # CORS allowlist. ALLOWED_ORIGINS is a comma-separated list (or a JSON
    # array) in the environment; the default is the frontend this API serves,
    # plus the local dev origins. A wildcard is never accepted: it is stripped
    # in the validator below, so a bad env value cannot open the API to every
    # site on the internet.
    # NoDecode keeps pydantic-settings from JSON-parsing the env value before
    # the validator sees it: without it a comma-separated list raises at
    # startup and only a JSON array works.
    ALLOWED_ORIGINS: Annotated[List[str], NoDecode] = list(DEFAULT_ALLOWED_ORIGINS)
    # Covers the frontend project's own deployments and branch previews without
    # naming any single hashed deployment URL: those change on every deploy.
    ALLOWED_ORIGIN_REGEX: Optional[str] = DEFAULT_ALLOWED_ORIGIN_REGEX
    ENABLE_DOCS: bool = False  # Lock OpenAPI/Swagger docs in production unless explicitly enabled
    ADMIN_API_KEY: Optional[str] = Field(default=None, repr=False)  # Secret key for admin routes
    FORCE_HTTPS: bool = True  # Enforce HTTPS redirection in production behind proxies
    MAX_UPLOAD_SIZE_MB: int = 4  # Vercel request body limit is 4.5 MB

    # Load protection (one 512 MB instance: one prediction at a time)
    MAX_CONCURRENT_PREDICTIONS: int = 1
    PREDICTION_QUEUE_TIMEOUT_SECONDS: float = 30.0  # wait for a free slot, then 503
    RATE_LIMIT_PER_MINUTE: int = 10  # per client IP, for /predict and /clinical-summary

    # Logging
    LOG_LEVEL: str = "INFO"

    # Server / Runtime
    ENVIRONMENT: str = "production"

    @field_validator("ALLOWED_ORIGINS", mode="before")
    @classmethod
    def assemble_cors_origins(cls, v: Any) -> List[str]:
        """Parse the env value and refuse a wildcard.

        Accepts a comma-separated string or a JSON array. Anything that is not a
        concrete origin is dropped, and an empty result falls back to the
        defaults so a typo cannot silently lock the site out.
        """
        if isinstance(v, str):
            text = v.strip()
            if text.startswith("["):
                try:
                    parsed = json.loads(text)
                except ValueError:
                    parsed = [p.strip() for p in text.split(",")]
            else:
                parsed = [p.strip() for p in text.split(",")]
        elif isinstance(v, (list, tuple)):
            parsed = list(v)
        else:
            parsed = []

        if any(str(o).strip() == "*" for o in parsed):
            logger.warning("ALLOWED_ORIGINS contained '*'; it was dropped. A wildcard is never allowed.")
        cleaned = [
            str(o).strip().rstrip("/")
            for o in parsed
            if str(o).strip() and str(o).strip() != "*"
        ]
        return cleaned or list(DEFAULT_ALLOWED_ORIGINS)

    model_config = SettingsConfigDict(
        env_file=str(Path(__file__).resolve().parents[2] / ".env"),
        env_file_encoding="utf-8",
        extra="ignore"
    )


@lru_cache()
def get_settings() -> Settings:
    """Return cached application settings singleton."""
    return Settings()
