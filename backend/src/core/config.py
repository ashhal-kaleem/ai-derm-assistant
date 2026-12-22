from pathlib import Path
from functools import lru_cache
from typing import Any, List, Optional
from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


APP_VERSION = "3.0.0"  # v3 ensemble backend

# Values shipped in .env.example are placeholders, not credentials. A health
# check must not report them as configured.
_PLACEHOLDER_PREFIXES = ("your_", "your-", "changeme", "change-me", "replace_me", "replace-me", "xxx")


def is_real_secret(value: Optional[str]) -> bool:
    """True only when a secret-looking setting holds a real value, not a placeholder."""
    if not value:
        return False
    v = value.strip().lower()
    return bool(v) and not v.startswith(_PLACEHOLDER_PREFIXES)


class Settings(BaseSettings):
    """Centralized Application Configuration (Single Source of Truth)."""

    # Model & Inference
    # DermAssist v3 ensemble (ConvNeXt-V2-T + EfficientNetV2-S + EVA02-S).
    # checkpoints/v3/ holds model_v3.json (classes, preprocessing, temperature,
    # melanoma threshold) and the member .onnx files.
    MODEL_V3_DIR: Optional[str] = None  # default: backend/checkpoints/v3
    ONNX_THREADS: int = 2
    DEFAULT_TEMPERATURE: float = 1.0
    INFERENCE_WORKER_URL: Optional[str] = None  # optional external ONNX worker base URL
    INFERENCE_WORKER_TOKEN: Optional[str] = Field(default=None, repr=False)
    INFERENCE_WORKER_TIMEOUT_SECONDS: float = 25.0
    
    # Groq LPU Clinical Narrative (Secret masked in __repr__)
    GROQ_API_KEY: Optional[str] = Field(default=None, repr=False)
    GROQ_MODEL: str = "openai/gpt-oss-120b"
    GROQ_TIMEOUT_SECONDS: float = 8.0  # per request; on timeout the static summary is used
    
    # Geoapify Places API: the worldwide live tier. Unset means the live tier
    # falls through to Overpass, so a deploy without the key still works.
    GEOAPIFY_API_KEY: Optional[str] = Field(default=None, repr=False)
    GEOAPIFY_TIMEOUT_SECONDS: float = 8.0

    # Supabase Persistence (Secret masked in __repr__)
    SUPABASE_URL: Optional[str] = None
    SUPABASE_KEY: Optional[str] = Field(default=None, repr=False)
    SUPABASE_SERVICE_ROLE_KEY: Optional[str] = Field(default=None, repr=False)
    SUPABASE_BUCKET: str = "scans"
    SUPABASE_JWT_SECRET: Optional[str] = Field(default=None, repr=False)
    
    # Security, Access Control & Hardening
    ALLOWED_ORIGINS: List[str] = [
        "https://ai-derm-assistant.vercel.app",
        "http://localhost:3000",
        "http://localhost:5173",
        "http://127.0.0.1:3000",
        "http://127.0.0.1:5173",
    ]
    ALLOWED_ORIGIN_REGEX: Optional[str] = r"^https://ai-derm-assistant([a-z0-9-]*)\.vercel\.app$"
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
        if isinstance(v, str) and not v.startswith("["):
            parsed = [i.strip() for i in v.split(",") if i.strip()]
            return parsed if parsed else [
                "https://ai-derm-assistant.vercel.app",
                "http://localhost:3000",
                "http://localhost:5173",
            ]
        elif isinstance(v, list):
            return v
        return [
            "https://ai-derm-assistant.vercel.app",
            "http://localhost:3000",
            "http://localhost:5173",
        ]

    model_config = SettingsConfigDict(
        env_file=str(Path(__file__).resolve().parents[2] / ".env"),
        env_file_encoding="utf-8",
        extra="ignore"
    )


@lru_cache()
def get_settings() -> Settings:
    """Return cached application settings singleton."""
    return Settings()
