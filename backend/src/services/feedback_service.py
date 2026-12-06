"""Feedback aggregation for model-monitoring signals."""

from collections import Counter
from threading import RLock
from typing import Dict, Optional

from src.domain.models import CLASS_NAMES

VALID_CLASSES = frozenset(CLASS_NAMES)


class FeedbackService:
    """Aggregate user feedback in-process; durable persistence remains optional."""

    def __init__(self) -> None:
        self._lock = RLock()
        self._counts: Counter[str] = Counter()
        self._class_pairs: Counter[str] = Counter()

    def record(
        self,
        feedback: str,
        predicted_class: str,
        corrected_class: Optional[str] = None,
    ) -> Dict[str, object]:
        feedback = feedback.upper().strip()
        if feedback not in {"CORRECT", "INCORRECT", "UNCERTAIN"}:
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
            self._counts[feedback] += 1
            if feedback == "INCORRECT" and corr_norm:
                self._class_pairs[f"{pred_norm}->{corr_norm}"] += 1
            return self.summary()

    def summary(self) -> Dict[str, object]:
        with self._lock:
            return {
                "counts": dict(self._counts),
                "incorrect_class_pairs": dict(self._class_pairs),
                "total": sum(self._counts.values()),
            }
