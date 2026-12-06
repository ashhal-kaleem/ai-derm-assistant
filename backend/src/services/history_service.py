"""History Service managing Supabase Cloud scans persistence and media storage."""

import threading
import hashlib
import os
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from src.core.config import get_settings
from src.domain.models import PredictionResult, ScanRecord
from src.infrastructure.supabase_client import SupabaseCloudClient


class HistoryService:
    """Orchestrates cloud scan record storage and retrieval."""

    def __init__(self, client: Optional[SupabaseCloudClient] = None):
        self.client = client or SupabaseCloudClient()
        self._lesion_store: Dict[str, Any] = {}
        self._store_lock = threading.Lock()
        self._cached_head_version: Optional[str] = None

    def _resolve_head_version(self) -> str:
        if self._cached_head_version is not None:
            return self._cached_head_version
        if os.getenv("DISABLE_HEAD_V2"):
            self._cached_head_version = "base-head"
            return self._cached_head_version
        model_path = get_settings().MODEL_PATH
        candidates = [
            os.path.join(os.path.dirname(model_path), "head_v2.json"),
            os.path.join(os.path.dirname(__file__), "..", "..", "checkpoints", "head_v2.json"),
        ]
        head_version = "base-head"
        for head_path in candidates:
            if os.path.exists(head_path):
                with open(head_path, "rb") as handle:
                    head_version = hashlib.sha256(handle.read()).hexdigest()[:16]
                break
        self._cached_head_version = head_version
        return head_version

    def record_scan(
        self,
        prediction: PredictionResult,
        image_bytes: bytes,
        heatmap_bytes: Optional[bytes] = None,
        head_version: Optional[str] = None,
    ) -> ScanRecord:
        """Upload media to Supabase storage and persist scan record in PostgreSQL."""
        resolved_head_version = head_version or self._resolve_head_version()
        record = ScanRecord(
            predicted_class=prediction.top_class,
            raw_confidence=prediction.raw_confidence,
            calibrated_confidence=prediction.calibrated_confidence,
            temperature=prediction.temperature,
            uncertainty_score=prediction.uncertainty_score,
            risk_level=prediction.risk_level.value,
            clinical_summary=prediction.clinical_summary or prediction.gemini_summary,
            gemini_summary=prediction.clinical_summary or prediction.gemini_summary,
            image_sha256=hashlib.sha256(image_bytes).hexdigest(),
            model_version=get_settings().MODEL_VERSION,
            head_version=resolved_head_version,
            routing_zone=prediction.routing_zone,
            inference_ms=prediction.inference_ms,
        )

        # 1. Upload original lesion image to Supabase Storage
        image_url = self.client.upload_media(
            file_bytes=image_bytes,
            file_name=f"{record.id}_lesion.jpg",
            bucket="scans",
            content_type="image/jpeg"
        )
        record.image_url = image_url or ""

        # 2. Upload analytical CAM heatmap if present
        if heatmap_bytes:
            heatmap_url = self.client.upload_media(
                file_bytes=heatmap_bytes,
                file_name=f"{record.id}_heatmap.png",
                bucket="scans",
                content_type="image/png"
            )
            record.heatmap_url = heatmap_url  # None is fine — nullable column

        # 3. Insert structured row into Supabase 'scans' table
        payload: Dict[str, Any] = {
            "id": record.id,
            "image_url": record.image_url,
            "heatmap_url": record.heatmap_url,
            "predicted_class": record.predicted_class,
            "raw_confidence": record.raw_confidence,
            "calibrated_confidence": record.calibrated_confidence,
            "temperature": record.temperature,
            "uncertainty_score": record.uncertainty_score,
            "risk_level": record.risk_level,
            "gemini_summary": record.gemini_summary,
            "feedback": record.feedback,
            "image_sha256": record.image_sha256,
            "model_version": record.model_version,
            "head_version": record.head_version,
            "routing_zone": record.routing_zone,
            "inference_ms": record.inference_ms,
            "created_at": record.created_at
        }
        self.client.insert_scan(payload)
        return record

    def get_recent_scans(self, limit: int = 10) -> List[ScanRecord]:
        """Fetch latest scan records from Supabase."""
        rows = self.client.fetch_recent_scans(limit=limit)
        records: List[ScanRecord] = []
        for r in rows:
            records.append(
                ScanRecord(
                    id=r.get("id", ""),
                    image_url=r.get("image_url", ""),
                    heatmap_url=r.get("heatmap_url"),
                    predicted_class=r.get("predicted_class", ""),
                    raw_confidence=float(r.get("raw_confidence", 0.0)),
                    calibrated_confidence=float(r.get("calibrated_confidence", 0.0)),
                    temperature=float(r.get("temperature", 1.0)),
                    uncertainty_score=float(r.get("uncertainty_score", 0.0)),
                    risk_level=r.get("risk_level", "BENIGN"),
                    gemini_summary=r.get("gemini_summary"),
                    feedback=r.get("feedback"),
                    image_sha256=r.get("image_sha256"),
                    model_version=r.get("model_version", "unknown"),
                    head_version=r.get("head_version", "unknown"),
                    routing_zone=r.get("routing_zone", "yellow"),
                    inference_ms=float(r.get("inference_ms", 0.0)),
                    created_at=r.get("created_at", "")
                )
            )
        return records

    def create_lesion_visit(
        self,
        lesion_name: str,
        prediction: Dict[str, Any],
        image_b64: Optional[str] = None,
        notes: Optional[str] = None,
        device_id: Optional[str] = None,
    ) -> Dict[str, str]:
        """Record a new longitudinal visit for a named lesion."""
        visit_id = str(uuid.uuid4())
        # Deterministic lesion_id: scoped by device_id when supplied to avoid
        # cross-user collisions on common names while remaining stable per device.
        normalized = lesion_name.lower().strip()
        scope_key = f"{device_id.strip()}::{normalized}" if (device_id and device_id.strip()) else normalized
        lesion_id = "lesion_" + hashlib.sha256(scope_key.encode()).hexdigest()[:12]
        safe_thumb = image_b64 if (image_b64 and len(image_b64) <= 65536) else None

        visit_row = {
            "visit_id": visit_id,
            "lesion_id": lesion_id,
            "lesion_name": lesion_name,
            "date": datetime.now(timezone.utc).isoformat(),
            "predicted_class": prediction.get("predicted_class") or prediction.get("top_class", ""),
            "class_name": prediction.get("class_name") or prediction.get("top_name", ""),
            "confidence": float(prediction.get("confidence") or prediction.get("calibrated_confidence", 0.0)),
            "risk_level": prediction.get("risk_level", "green"),
            "risk_label": prediction.get("risk_label", "Benign"),
            "image_thumb": safe_thumb,
            "llm_explanation": prediction.get("llm_explanation") or prediction.get("clinical_summary"),
            "notes": notes,
            "change_detected": False,
            "change_reasons": [],
        }
        
        with self._store_lock:
            previous = self._lesion_store.get(lesion_id, {}).get("visits", [])
            if not previous:
                # In-memory store is empty (e.g. after a restart). Seed from
                # Supabase so change detection works on the first post-restart visit.
                cloud = self.client.fetch_lesion_timeline(lesion_id)
                if cloud:
                    previous = cloud
            if previous:
                prior = previous[0]
                reasons = []
                if prior.get("predicted_class") != visit_row["predicted_class"]:
                    reasons.append("predicted lesion class changed")
                if {"red": 2, "yellow": 1, "green": 0}.get(visit_row["risk_level"], 0) > {"red": 2, "yellow": 1, "green": 0}.get(prior.get("risk_level"), 0):
                    reasons.append("risk level increased")
                if abs(visit_row["confidence"] - float(prior.get("confidence", 0))) >= 0.20:
                    reasons.append("confidence changed substantially")
                visit_row["change_detected"] = bool(reasons)
                visit_row["change_reasons"] = reasons
            if lesion_id not in self._lesion_store:
                self._lesion_store[lesion_id] = {
                "lesion_id": lesion_id,
                "lesion_name": lesion_name,
                "visits": []
                }
            self._lesion_store[lesion_id]["visits"].insert(0, visit_row)
        self.client.insert_lesion_visit(visit_row)
        return {"visit_id": visit_id, "lesion_id": lesion_id}

    def get_lesion_history(self, lesion_id: str) -> Optional[Dict[str, Any]]:
        """Fetch visit timeline for a named lesion."""
        cloud_visits = self.client.fetch_lesion_timeline(lesion_id)
        if cloud_visits:
            lesion_name = cloud_visits[0].get("lesion_name", "Monitored Lesion")
            return {"lesion_id": lesion_id, "lesion_name": lesion_name, "visits": cloud_visits}
        return self._lesion_store.get(lesion_id)
