"""Feedback aggregation with durable Supabase persistence and in-memory fallback."""

from collections import Counter
from datetime import datetime, timezone
from threading import RLock
from typing import Dict, Optional

from src.domain.models import CLASS_NAMES
from src.infrastructure.supabase_client import SupabaseCloudClient

VALID_CLASSES = frozenset(CLASS_NAMES)
VALID_FEEDBACK = frozenset({"CORRECT", "INCORRECT", "UNCERTAIN"})


class FeedbackService:
    """Aggregate user feedback and persist signals to Supabase when configured."""

    def __init__(self, client: Optional[SupabaseCloudClient] = None) -> None:
        self._lock = RLock()
        self.client = client
        self._counts: Counter[str] = Counter()
        self._class_pairs: Counter[str] = Counter()
        self._hydrated = False

    def _hydrate_from_cloud(self) -> None:
        """Load persisted feedback counts once from Supabase if connected."""
        if self._hydrated or self.client is None or not self.client.is_connected:
            self._hydrated = True
            return
        rows = self.client.fetch_feedback()
        for row in rows:
            fb = str(row.get("feedback", "")).upper().strip()
            pred = str(row.get("predicted_class", "")).lower().strip()
            corr = row.get("corrected_class")
            if fb in VALID_FEEDBACK:
                self._counts[fb] += 1
                if fb == "INCORRECT" and corr and pred in VALID_CLASSES:
                    corr_norm = str(corr).lower().strip()
                    if corr_norm in VALID_CLASSES:
                        self._class_pairs[f"{pred}->{corr_norm}"] += 1
        self._hydrated = True

    def record(
        self,
        feedback: str,
        predicted_class: str,
        corrected_class: Optional[str] = None,
    ) -> Dict[str, object]:
        feedback = feedback.upper().strip()
        if feedback not in VALID_FEEDBACK:
            raise ValueError("feedback must be CORRECT, INCORRECT, or UNCERTAIN")
        pred_norm = predicted_class.lower().strip()
        if pred_norm not in VALID_CLASSES:
            raise ValueError(f"predicted_class must be one of {sorted(VALID_CLASSES)}")
        corr_norm: Optional[str] = None
        if corrected_class is not None:
            corr_norm = corrected_class.lower().strip()
            if corr_norm not in VALID_CLASSES:
                raise ValueError(f"corrected_class must be one of {sorted(VALID_CLASSES)}")

        with self._lock:
            self._hydrate_from_cloud()
            self._counts[feedback] += 1
            if feedback == "INCORRECT" and corr_norm:
                self._class_pairs[f"{pred_norm}->{corr_norm}"] += 1
            if self.client is not None:
                self.client.insert_feedback(
                    {
                        "feedback": feedback,
                        "predicted_class": pred_norm,
                        "corrected_class": corr_norm,
                        "created_at": datetime.now(timezone.utc).isoformat(),
                    }
                )
            return {
                "counts": dict(self._counts),
                "incorrect_class_pairs": dict(self._class_pairs),
                "total": sum(self._counts.values()),
            }

    def summary(self) -> Dict[str, object]:
        with self._lock:
            self._hydrate_from_cloud()
            return {
                "counts": dict(self._counts),
                "incorrect_class_pairs": dict(self._class_pairs),
                "total": sum(self._counts.values()),
            }
