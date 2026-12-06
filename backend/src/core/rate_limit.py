"""In-process sliding-window rate limiting for compute- and quota-sensitive endpoints."""

import threading
import time
from collections import defaultdict, deque
from typing import Callable, Deque, Dict, Optional

from fastapi import HTTPException, Request, status

from src.core.config import get_settings


def get_client_ip(request: Request) -> str:
    """Resolve client IP address, honoring the first X-Forwarded-For hop behind proxies."""
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


class RateLimiter:
    """Thread-safe per-key sliding-window rate limiter."""

    def __init__(self, window_seconds: float = 60.0) -> None:
        self.window = window_seconds
        self._hits: Dict[str, Deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def check(self, key: str, limit: int) -> Optional[int]:
        """Record a request hit. Return None if allowed, or Retry-After seconds if limited."""
        if limit <= 0:
            return None
        now = time.monotonic()
        with self._lock:
            hits = self._hits[key]
            while hits and now - hits[0] >= self.window:
                hits.popleft()
            if len(hits) >= limit:
                return max(1, int(self.window - (now - hits[0])) + 1)
            hits.append(now)
            if len(self._hits) > 10_000:
                stale = [
                    k for k, v in self._hits.items()
                    if not v or (now - v[-1] >= self.window)
                ]
                for k in stale:
                    del self._hits[k]
            return None

    def reset(self) -> None:
        """Clear all recorded rate-limit state."""
        with self._lock:
            self._hits.clear()


rate_limiter = RateLimiter(window_seconds=60.0)


def rate_limit_dependency(bucket: str, limit_getter: Callable[[], int]) -> Callable[[Request], None]:
    """Build a FastAPI dependency enforcing per-IP rate limiting for a named bucket."""

    def _enforce(request: Request) -> None:
        limit = limit_getter()
        key = f"{bucket}|{get_client_ip(request)}"
        retry_after = rate_limiter.check(key, limit)
        if retry_after is not None:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Rate limit exceeded. Please wait a minute before trying again.",
                headers={"Retry-After": str(retry_after)},
            )

    return _enforce


enforce_predict_rate_limit = rate_limit_dependency(
    "predict", lambda: get_settings().PREDICT_RATE_LIMIT_PER_MINUTE
)
enforce_summary_rate_limit = rate_limit_dependency(
    "clinical_summary", lambda: get_settings().PREDICT_RATE_LIMIT_PER_MINUTE
)
enforce_report_rate_limit = rate_limit_dependency(
    "report", lambda: get_settings().REPORT_RATE_LIMIT_PER_MINUTE
)
