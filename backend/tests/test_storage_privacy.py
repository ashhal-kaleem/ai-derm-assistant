"""The scans bucket is private, so stored media must be signed before serving.

Before this, upload_media returned a public URL and the bucket was public: an
unauthenticated GET of a real object returned 200 with 761,882 bytes of PNG.
These tests pin the two halves of the fix: what gets stored, and how it is
turned back into something viewable.
"""

from src.infrastructure.supabase_client import SupabaseCloudClient

OBJECT = "7c2df7ed-1481-4580-98f1-6184612e60b3_scan.png"
LEGACY_PUBLIC_URL = (
    "https://example.supabase.co/storage/v1/object/public/scans/" + OBJECT
)


def _offline_client() -> SupabaseCloudClient:
    """A client with no credentials, so nothing touches the network."""
    return SupabaseCloudClient(url="", key="", service_role_key="")


def test_object_path_reads_legacy_public_url():
    """Rows written before the bucket was private hold a full public URL."""
    assert SupabaseCloudClient.object_path(LEGACY_PUBLIC_URL) == OBJECT


def test_object_path_keeps_query_string_out():
    assert SupabaseCloudClient.object_path(LEGACY_PUBLIC_URL + "?token=abc") == OBJECT


def test_object_path_accepts_stored_path():
    assert SupabaseCloudClient.object_path(OBJECT) == OBJECT


def test_object_path_rejects_foreign_url():
    """A URL that is not one of our objects cannot be signed, so it is refused."""
    assert SupabaseCloudClient.object_path("https://example.com/a.png") is None
    assert SupabaseCloudClient.object_path(None) is None
    assert SupabaseCloudClient.object_path("") is None


def test_resolve_media_url_without_credentials_returns_none():
    """No client means no signed URL. Better a blank image than a broken link."""
    assert _offline_client().resolve_media_url(LEGACY_PUBLIC_URL) is None


def test_signed_url_returns_none_for_empty_path():
    assert _offline_client().signed_url(None) is None


def test_upload_media_returns_a_path_not_a_public_url():
    """The stored value must not be a public URL: on a private bucket it 400s."""

    class _FakeBucket:
        def __init__(self):
            self.uploaded = None

        def upload(self, path, file, file_options):
            self.uploaded = path
            return None

        def get_public_url(self, path):  # pragma: no cover - must never be called
            raise AssertionError("get_public_url must not be used on a private bucket")

    class _FakeStorage:
        def __init__(self, bucket):
            self._bucket = bucket

        def from_(self, name):
            return self._bucket

    class _FakeClient:
        def __init__(self, bucket):
            self.storage = _FakeStorage(bucket)

    bucket = _FakeBucket()
    client = _offline_client()
    client._write_client = lambda user_jwt=None: _FakeClient(bucket)  # type: ignore[assignment]

    stored = client.upload_media(b"bytes", "abc_lesion.jpg")

    assert stored is not None
    assert "/object/public/" not in stored
    assert stored.endswith("abc_lesion.jpg")
    assert bucket.uploaded == stored
