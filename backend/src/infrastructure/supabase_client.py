"""Supabase Cloud Database & Storage Client Adapter for DermAssist AI."""

import os
import logging
logger = logging.getLogger(__name__)
import uuid
from typing import Any, Dict, List, Optional

try:
    from supabase import Client, ClientOptions, create_client
except ImportError:
    Client = None
    ClientOptions = None
    create_client = None


class SupabaseCloudClient:
    """Cloud-First Repository Adapter for Supabase PostgreSQL and Storage buckets."""

    def __init__(
        self,
        url: Optional[str] = None,
        key: Optional[str] = None,
        service_role_key: Optional[str] = None,
    ):
        self.url = url or os.getenv("SUPABASE_URL", "")
        self.key = key or os.getenv("SUPABASE_KEY", "")
        self.service_role_key = service_role_key or os.getenv("SUPABASE_SERVICE_ROLE_KEY", "")
        self.client: Optional[Any] = None
        self.service_client: Optional[Any] = None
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
            except Exception as e:
                logger.error(f"Supabase client init failed: {e}")
                self.client = None
        if self.url and self.service_role_key and create_client is not None:
            try:
                self.service_client = create_client(self.url, self.service_role_key)
            except Exception as e:
                logger.warning(f"Supabase service_role client init failed: {e}")
                self.service_client = None

    @property
    def is_connected(self) -> bool:
        """Return True if active cloud connection exists."""
        return self.client is not None

    def _client_for_jwt(self, user_jwt: Optional[str] = None) -> Optional[Any]:
        """Return a PostgREST-authenticated client scoped to the user's JWT when provided."""
        if self.client is None:
            return None
        if not user_jwt or ClientOptions is None or create_client is None:
            return self.client
        return create_client(
            self.url,
            self.key,
            options=ClientOptions(headers={"Authorization": f"Bearer {user_jwt}"}),
        )

    def _write_client(self, user_jwt: Optional[str] = None) -> Optional[Any]:
        """Client for writes.

        A signed-in user's JWT when we have one, otherwise the service_role
        client. The app is free to use with no login, so an anonymous scan has
        no JWT; under the RLS lockdown the anon key cannot insert, and the row
        would be silently dropped. service_role writes from the server keep the
        table locked to browsers while still persisting anonymous scans.
        """
        if user_jwt:
            return self._client_for_jwt(user_jwt)
        return self.service_client or self.client

    def verify_access_token(self, token: str) -> Optional[Dict[str, str]]:
        """Validate a Supabase Auth JWT and return {'id', 'email'} or None."""
        if self.client is None or not token:
            return None
        try:
            res = self.client.auth.get_user(token)
            user = getattr(res, "user", None)
            if user is None or not getattr(user, "id", None):
                return None
            return {"id": str(user.id), "email": str(getattr(user, "email", "") or "")}
        except Exception as exc:
            logger.warning(f"Supabase token verification failed: {type(exc).__name__}")
            return None

    def upload_media(
        self,
        file_bytes: bytes,
        file_name: str,
        bucket: str = "scans",
        content_type: str = "image/png",
        user_jwt: Optional[str] = None,
    ) -> Optional[str]:
        """Upload image/heatmap bytes to Supabase Cloud Storage and return the object path.

        The bucket is private, so a path is what gets stored; it is exchanged for
        a short-lived signed URL at read time by resolve_media_url. Never call
        get_public_url here: on a private bucket that URL returns 400.
        Returns None if upload fails or credentials are not configured.
        """
        db = self._write_client(user_jwt)
        if db is not None:
            try:
                unique_path = f"{uuid.uuid4()}_{file_name}"
                db.storage.from_(bucket).upload(
                    path=unique_path,
                    file=file_bytes,
                    file_options={"content-type": content_type}
                )
                return unique_path
            except Exception as e:
                logger.error(f"Storage upload error: {e}")
        return None

    @staticmethod
    def object_path(value: Optional[str], bucket: str = "scans") -> Optional[str]:
        """Return the storage object path for a stored value.

        Accepts both shapes that exist in the scans table: the object path this
        code writes now, and the legacy public URL written before the bucket was
        made private. Anything else is not resolvable and returns None.
        """
        if not value:
            return None
        marker = f"/object/public/{bucket}/"
        if marker in value:
            return value.split(marker, 1)[1].split("?", 1)[0] or None
        if value.startswith(("http://", "https://")):
            return None
        return value.lstrip("/") or None

    def signed_url(
        self,
        path: Optional[str],
        bucket: str = "scans",
        expires_in: int = 3600,
        user_jwt: Optional[str] = None,
    ) -> Optional[str]:
        """Exchange a private-bucket object path for a short-lived signed URL."""
        if not path:
            return None
        db = self._write_client(user_jwt)
        if db is None:
            return None
        try:
            result = db.storage.from_(bucket).create_signed_url(path, expires_in)
        except Exception as e:
            logger.error(f"Storage signed URL error: {e}")
            return None
        if isinstance(result, dict):
            return (
                result.get("signedURL")
                or result.get("signedUrl")
                or result.get("signed_url")
            )
        return None

    def resolve_media_url(
        self,
        value: Optional[str],
        bucket: str = "scans",
        expires_in: int = 3600,
        user_jwt: Optional[str] = None,
    ) -> Optional[str]:
        """Turn a stored path (or legacy public URL) into a viewable signed URL."""
        return self.signed_url(
            self.object_path(value, bucket),
            bucket=bucket,
            expires_in=expires_in,
            user_jwt=user_jwt,
        )

    def insert_scan(self, scan_data: Dict[str, Any], user_jwt: Optional[str] = None) -> Dict[str, Any]:
        """Persist diagnostic scan record to Supabase 'scans' table."""
        db = self._write_client(user_jwt)
        if db is not None:
            try:
                response = db.table("scans").insert(scan_data).execute()
                if response.data and len(response.data) > 0:
                    return response.data[0]
            except Exception as e:
                logger.error(f"Database insert error: {e}")
        # In-memory tracking for seamless local evaluation
        self._memory_store.insert(0, scan_data)
        return scan_data

    def fetch_recent_scans(
        self,
        limit: int = 15,
        user_id: Optional[str] = None,
        user_jwt: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Fetch recent scans ordered by timestamp descending, scoped by user_id when set."""
        db = self._client_for_jwt(user_jwt)
        if db is not None:
            try:
                query = db.table("scans").select("*")
                if user_id:
                    query = query.eq("user_id", user_id)
                response = query.order("created_at", desc=True).limit(limit).execute()
                return response.data or []
            except Exception as e:
                logger.error(f"Database fetch error: {e}")
        if user_id:
            return [r for r in self._memory_store if r.get("user_id") == user_id][:limit]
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

    def insert_lesion_visit(self, visit_data: Dict[str, Any], user_jwt: Optional[str] = None) -> Dict[str, Any]:
        """Persist a longitudinal lesion visit record to Supabase."""
        db = self._write_client(user_jwt)
        if db is not None:
            try:
                response = db.table("lesion_visits").insert(visit_data).execute()
                if response.data and len(response.data) > 0:
                    return response.data[0]
            except Exception as e:
                logger.error(f"Database insert lesion_visit error: {e}")
        return visit_data

    def fetch_lesion_timeline(
        self,
        lesion_id: str,
        user_id: Optional[str] = None,
        user_jwt: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Fetch all historical visits for a specific lesion ordered by date desc."""
        db = self._client_for_jwt(user_jwt)
        if db is not None:
            try:
                query = db.table("lesion_visits").select("*").eq("lesion_id", lesion_id)
                if user_id:
                    query = query.eq("user_id", user_id)
                response = query.order("date", desc=True).execute()
                return response.data or []
            except Exception as e:
                logger.error(f"Database fetch lesion_timeline error: {e}")
        return []

    def fetch_user_lesion_visits(
        self,
        user_id: str,
        limit: int = 250,
        user_jwt: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Fetch all longitudinal lesion visits owned by user_id, newest first."""
        db = self._client_for_jwt(user_jwt)
        if db is not None:
            try:
                response = (
                    db.table("lesion_visits")
                    .select("*")
                    .eq("user_id", user_id)
                    .order("date", desc=True)
                    .limit(limit)
                    .execute()
                )
                return response.data or []
            except Exception as e:
                logger.error(f"Database fetch user lesion visits error: {e}")
        return []

    def insert_feedback(self, feedback_data: Dict[str, Any]) -> Dict[str, Any]:
        """Persist a user screening feedback signal to Supabase 'feedback' table."""
        db = self.service_client or self.client
        if db is not None:
            try:
                response = db.table("feedback").insert(feedback_data).execute()
                if response.data and len(response.data) > 0:
                    return response.data[0]
            except Exception as e:
                logger.warning(f"Feedback persistence error (falling back to memory): {e}")
        self._feedback_store.append(feedback_data)
        return feedback_data

    def fetch_feedback(self, limit: int = 5000) -> List[Dict[str, Any]]:
        """Fetch persisted feedback records from Supabase for startup rehydration."""
        db = self.service_client or self.client
        if db is not None:
            try:
                response = (
                    db.table("feedback")
                    .select("feedback,predicted_class,corrected_class")
                    .order("created_at", desc=True)
                    .limit(limit)
                    .execute()
                )
                return response.data or []
            except Exception as e:
                logger.warning(f"Feedback fetch error (falling back to memory): {e}")
        return list(self._feedback_store)
