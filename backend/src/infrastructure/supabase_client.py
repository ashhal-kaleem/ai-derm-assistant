"""Supabase Cloud Database & Storage Client Adapter for DermAssist AI."""

import os
try:
    from dotenv import load_dotenv
    load_dotenv(".env", override=True)
except ImportError:
    pass
import logging
logger = logging.getLogger(__name__)
import uuid
from typing import Any, Dict, List, Optional

try:
    from supabase import Client, create_client
except ImportError:
    Client = None
    create_client = None


class SupabaseCloudClient:
    """Cloud-First Repository Adapter for Supabase PostgreSQL and Storage buckets."""

    def __init__(self, url: Optional[str] = None, key: Optional[str] = None):
        self.url = url or os.getenv("SUPABASE_URL", "")
        self.key = key or os.getenv("SUPABASE_KEY", "")
        self.client: Optional[Any] = None
        self._memory_store: List[Dict[str, Any]] = []
        self._feedback_store: List[Dict[str, Any]] = []
        self._init_client()

    def __repr__(self) -> str:
        return f"<SupabaseCloudClient url='{self.url}' connected={self.is_connected}>"

    def __str__(self) -> str:
        return self.__repr__()

    def _init_client(self) -> None:
        """Initialize official Supabase client if credentials exist."""
        if self.url and self.key and create_client is not None:
            try:
                self.client = create_client(self.url, self.key)
            except Exception:
                self.client = None

    @property
    def is_connected(self) -> bool:
        """Return True if active cloud connection exists."""
        return self.client is not None

    def upload_media(
        self,
        file_bytes: bytes,
        file_name: str,
        bucket: str = "scans",
        content_type: str = "image/png"
    ) -> Optional[str]:
        """Upload image/heatmap bytes to Supabase Cloud Storage and return public URL.
        Returns None if upload fails or credentials are not configured."""
        if self.client is not None:
            try:
                unique_path = f"{uuid.uuid4()}_{file_name}"
                self.client.storage.from_(bucket).upload(
                    path=unique_path,
                    file=file_bytes,
                    file_options={"content-type": content_type}
                )
                return self.client.storage.from_(bucket).get_public_url(unique_path)
            except Exception as e:
                logger.error(f"Storage upload error: {e}")
        return None

    def insert_scan(self, scan_data: Dict[str, Any]) -> Dict[str, Any]:
        """Persist diagnostic scan record to Supabase 'scans' table."""
        if self.client is not None:
            try:
                response = self.client.table("scans").insert(scan_data).execute()
                if response.data and len(response.data) > 0:
                    return response.data[0]
            except Exception as e:
                logger.error(f"Database insert error: {e}")
        # In-memory tracking for seamless local evaluation
        self._memory_store.insert(0, scan_data)
        return scan_data

    def fetch_recent_scans(self, limit: int = 15) -> List[Dict[str, Any]]:
        """Fetch recent scans ordered by timestamp descending."""
        if self.client is not None:
            try:
                response = (
                    self.client.table("scans")
                    .select("*")
                    .order("created_at", desc=True)
                    .limit(limit)
                    .execute()
                )
                return response.data or []
            except Exception as e:
                logger.error(f"Database fetch error: {e}")
        return self._memory_store[:limit]

    def check_connection(self) -> bool:
        """Verify active database connectivity by probing the scans table."""
        if self.client is not None:
            try:
                res = self.client.table("scans").select("id").limit(1).execute()
                return res is not None
            except Exception:
                return False
        return False

    def insert_lesion_visit(self, visit_data: Dict[str, Any]) -> Dict[str, Any]:
        """Persist a longitudinal lesion visit record to Supabase."""
        if self.client is not None:
            try:
                response = self.client.table("lesion_visits").insert(visit_data).execute()
                if response.data and len(response.data) > 0:
                    return response.data[0]
            except Exception as e:
                logger.error(f"Database insert lesion_visit error: {e}")
        return visit_data

    def fetch_lesion_timeline(self, lesion_id: str) -> List[Dict[str, Any]]:
        """Fetch all historical visits for a specific lesion ordered by date desc."""
        if self.client is not None:
            try:
                response = (
                    self.client.table("lesion_visits")
                    .select("*")
                    .eq("lesion_id", lesion_id)
                    .order("date", desc=True)
                    .execute()
                )
                return response.data or []
            except Exception as e:
                logger.error(f"Database fetch lesion_timeline error: {e}")
        return []

    def insert_feedback(self, feedback_data: Dict[str, Any]) -> Dict[str, Any]:
        """Persist a user screening feedback signal to Supabase 'feedback' table."""
        if self.client is not None:
            try:
                response = self.client.table("feedback").insert(feedback_data).execute()
                if response.data and len(response.data) > 0:
                    return response.data[0]
            except Exception as e:
                logger.warning(f"Feedback persistence error (falling back to memory): {e}")
        self._feedback_store.append(feedback_data)
        return feedback_data

    def fetch_feedback(self, limit: int = 5000) -> List[Dict[str, Any]]:
        """Fetch persisted feedback records from Supabase for startup rehydration."""
        if self.client is not None:
            try:
                response = (
                    self.client.table("feedback")
                    .select("feedback,predicted_class,corrected_class")
                    .order("created_at", desc=True)
                    .limit(limit)
                    .execute()
                )
                return response.data or []
            except Exception as e:
                logger.warning(f"Feedback fetch error (falling back to memory): {e}")
        return list(self._feedback_store)
