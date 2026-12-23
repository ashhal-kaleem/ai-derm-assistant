"""History Service managing Supabase Cloud scans persistence and media storage."""

import threading
import hashlib
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from src.domain.models import PredictionResult, ScanRecord
from src.infrastructure.supabase_client import SupabaseCloudClient


def _active_model_versions():
    """(model_version, config hash) of the engine actually serving predictions."""
    try:
        from src.api.dependencies import get_onnx_engine
        engine = get_onnx_engine()
        return engine.model_version, engine.head_version
    except Exception:
        return "unknown", "unknown"


class HistoryService:
    """Orchestrates cloud scan record storage and retrieval."""

    def __init__(self, client: Optional[SupabaseCloudClient] = None):
        self.client = client or SupabaseCloudClient()
        self._lesion_store: Dict[str, Any] = {}
        self._store_lock = threading.Lock()
    def record_scan(
        self,
        prediction: PredictionResult,
        image_bytes: bytes,
        heatmap_bytes: Optional[bytes] = None,
        head_version: Optional[str] = None,
        user_id: Optional[str] = None,
        user_jwt: Optional[str] = None,
    ) -> ScanRecord:
        """Upload media to Supabase storage and persist scan record in PostgreSQL."""
        model_version, resolved_head_version = _active_model_versions()
        effective_head_version = head_version or resolved_head_version
        record = ScanRecord(
            predicted_class=prediction.top_class,
            raw_confidence=prediction.raw_confidence,
            calibrated_confidence=prediction.calibrated_confidence,
            temperature=prediction.temperature,
            uncertainty_score=prediction.uncertainty_score,
            risk_level=prediction.risk_level.value,
            clinical_summary=prediction.clinical_summary,
            image_sha256=hashlib.sha256(image_bytes).hexdigest(),
            model_version=model_version,
            head_version=effective_head_version,
            routing_zone=prediction.routing_zone,
            inference_ms=prediction.inference_ms,
        )

        # 1. Upload original lesion image to Supabase Storage. The bucket is
        # private, so upload_media returns an object path, not a URL; it is kept
        # in the image_url column and signed at read time.
        image_url = self.client.upload_media(
            file_bytes=image_bytes,
            file_name=f"{record.id}_lesion.jpg",
            bucket="scans",
            content_type="image/jpeg",
            user_jwt=user_jwt,
        )
        record.image_url = image_url or ""

        # 2. Upload occlusion-sensitivity heatmap if present
        if heatmap_bytes:
            heatmap_url = self.client.upload_media(
                file_bytes=heatmap_bytes,
                file_name=f"{record.id}_heatmap.jpg",
                bucket="scans",
                content_type="image/jpeg",
                user_jwt=user_jwt,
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
            # Legacy DB column name; holds the clinical summary text.
            "gemini_summary": record.clinical_summary,
            "feedback": record.feedback,
            "image_sha256": record.image_sha256,
            "model_version": record.model_version,
            "head_version": record.head_version,
            "routing_zone": record.routing_zone,
            "inference_ms": record.inference_ms,
            "created_at": record.created_at
        }
        if user_id:
            payload["user_id"] = user_id
        self.client.insert_scan(payload, user_jwt=user_jwt)
        return record

    def get_recent_scans(
        self,
        limit: int = 10,
        user_id: Optional[str] = None,
        user_jwt: Optional[str] = None,
    ) -> List[ScanRecord]:
        """Fetch latest scan records from Supabase."""
        rows = self.client.fetch_recent_scans(limit=limit, user_id=user_id, user_jwt=user_jwt)
        records: List[ScanRecord] = []
        for r in rows:
            records.append(
                ScanRecord(
                    id=r.get("id", ""),
                    # image_url/heatmap_url hold object paths now; the bucket is
                    # private, so each read mints a short-lived signed URL.
                    image_url=self.client.resolve_media_url(r.get("image_url"), user_jwt=user_jwt) or "",
                    heatmap_url=self.client.resolve_media_url(r.get("heatmap_url"), user_jwt=user_jwt),
                    predicted_class=r.get("predicted_class", ""),
                    raw_confidence=float(r.get("raw_confidence", 0.0)),
                    calibrated_confidence=float(r.get("calibrated_confidence", 0.0)),
                    temperature=float(r.get("temperature", 1.0)),
                    uncertainty_score=float(r.get("uncertainty_score", 0.0)),
                    risk_level=r.get("risk_level", "BENIGN"),
                    clinical_summary=r.get("gemini_summary"),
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
        user_id: Optional[str] = None,
        user_jwt: Optional[str] = None,
    ) -> Dict[str, str]:
        """Record a new longitudinal visit for a named lesion."""
        visit_id = str(uuid.uuid4())
        # Deterministic lesion_id: scoped by authenticated user_id (or device_id)
        # to avoid cross-user collisions on common names while remaining stable.
        normalized = lesion_name.lower().strip()
        if user_id and user_id.strip():
            scope_key = f"uid:{user_id.strip()}::{normalized}"
        elif device_id and device_id.strip():
            scope_key = f"{device_id.strip()}::{normalized}"
        else:
            scope_key = normalized
        lesion_id = "lesion_" + hashlib.sha256(scope_key.encode()).hexdigest()[:12]
        safe_thumb = image_b64 if (image_b64 and len(image_b64) <= 65536) else None

        visit_row: Dict[str, Any] = {
            "visit_id": visit_id,
            "lesion_id": lesion_id,
            "lesion_name": lesion_name,
            "date": datetime.now(timezone.utc).isoformat(),
            "predicted_class": prediction.get("predicted_class", ""),
            "class_name": prediction.get("class_name", ""),
            "confidence": float(prediction.get("confidence") or 0.0),
            "risk_level": prediction.get("risk_level", "green"),
            "risk_label": prediction.get("risk_label", "Benign"),
            "image_thumb": safe_thumb,
            "llm_explanation": prediction.get("llm_explanation"),
            "notes": notes,
            "change_detected": False,
            "change_reasons": [],
        }
        if user_id:
            visit_row["user_id"] = user_id

        store_key = f"{user_id}:{lesion_id}" if user_id else lesion_id
        with self._store_lock:
            previous = self._lesion_store.get(store_key, {}).get("visits", [])
            if not previous:
                # In-memory store is empty (e.g. after a restart). Seed from
                # Supabase so change detection works on the first post-restart visit.
                cloud = self.client.fetch_lesion_timeline(lesion_id, user_id=user_id, user_jwt=user_jwt)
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
            if store_key not in self._lesion_store:
                self._lesion_store[store_key] = {
                    "lesion_id": lesion_id,
                    "lesion_name": lesion_name,
                    "visits": []
                }
            self._lesion_store[store_key]["visits"].insert(0, visit_row)
        self.client.insert_lesion_visit(visit_row, user_jwt=user_jwt)
        return {"visit_id": visit_id, "lesion_id": lesion_id}

    def get_lesion_history(
        self,
        lesion_id: str,
        user_id: Optional[str] = None,
        user_jwt: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """Fetch visit timeline for a named lesion."""
        cloud_visits = self.client.fetch_lesion_timeline(lesion_id, user_id=user_id, user_jwt=user_jwt)
        if cloud_visits:
            lesion_name = cloud_visits[0].get("lesion_name", "Monitored Lesion")
            return {"lesion_id": lesion_id, "lesion_name": lesion_name, "visits": cloud_visits}
        store_key = f"{user_id}:{lesion_id}" if user_id else lesion_id
        return self._lesion_store.get(store_key)

    def list_user_lesions(
        self,
        user_id: str,
        user_jwt: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """List all tracked lesions and their visits for an authenticated user (cross-device)."""
        cloud_rows = self.client.fetch_user_lesion_visits(user_id=user_id, user_jwt=user_jwt)
        if cloud_rows:
            grouped: Dict[str, Dict[str, Any]] = {}
            for row in cloud_rows:
                lid = row.get("lesion_id", "")
                if not lid:
                    continue
                if lid not in grouped:
                    grouped[lid] = {
                        "lesion_id": lid,
                        "lesion_name": row.get("lesion_name", "Monitored Lesion"),
                        "visits": [],
                    }
                grouped[lid]["visits"].append(row)
            lesions = list(grouped.values())
            for item in lesions:
                item["visits"].sort(key=lambda v: v.get("date", ""), reverse=True)
            lesions.sort(key=lambda item: item["visits"][0].get("date", "") if item["visits"] else "", reverse=True)
            return lesions

        prefix = f"{user_id}:"
        with self._store_lock:
            local = [
                {
                    "lesion_id": v["lesion_id"],
                    "lesion_name": v["lesion_name"],
                    "visits": list(v["visits"]),
                }
                for k, v in self._lesion_store.items()
                if k.startswith(prefix) and v.get("visits")
            ]
        local.sort(key=lambda item: item["visits"][0].get("date", ""), reverse=True)
        return local
