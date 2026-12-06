from __future__ import annotations

import hashlib
import io
from uuid import uuid4

import httpx
import pytest

from evidenceos.config import Settings
from evidenceos.intake.storage import (
    ObjectAlreadyExists,
    ObjectMetadata,
    ObjectStorageError,
    S3ObjectStorage,
)

pytestmark = pytest.mark.integration


def test_minio_private_immutable_write_metadata_and_cleanup() -> None:
    settings = Settings(_env_file=None)
    storage = S3ObjectStorage(settings)
    storage.ensure_bucket()
    upload_id = str(uuid4())
    key = f"integration/{uuid4()}/original"
    payload = b"%PDF-1.7\nobject storage fixture"
    metadata = ObjectMetadata(len(payload), hashlib.sha256(payload).hexdigest(), upload_id)
    storage.put_immutable(key, io.BytesIO(payload), metadata=metadata, media_type="application/pdf")
    try:
        assert storage.inspect(key) == metadata
        with pytest.raises(ObjectAlreadyExists):
            storage.put_immutable(
                key,
                io.BytesIO(b"replacement"),
                metadata=ObjectMetadata(11, "a" * 64, str(uuid4())),
                media_type="application/pdf",
            )
        assert storage.inspect(key) == metadata
        public = httpx.get(
            f"{str(settings.object_storage_endpoint_url).rstrip('/')}/"
            f"{settings.object_storage_bucket}/{key}",
            timeout=3,
        )
        assert public.status_code in {401, 403}
        assert storage.delete_if_owned(key, "different-attempt") is False
    finally:
        assert storage.delete_if_owned(key, upload_id) is True


def test_object_storage_outage_is_redacted_and_recovery_is_available() -> None:
    unavailable = S3ObjectStorage(
        Settings(
            _env_file=None,
            object_storage_endpoint_url="http://127.0.0.1:9",
            object_storage_connect_timeout_seconds=0.1,
            object_storage_read_timeout_seconds=0.1,
            object_storage_max_retries=0,
        )
    )
    with pytest.raises(ObjectStorageError, match="unavailable") as caught:
        unavailable.ensure_bucket()
    assert "127.0.0.1" not in str(caught.value)
    S3ObjectStorage(Settings(_env_file=None)).ensure_bucket()


def test_disposable_presigned_url_stops_working_after_idempotent_delete() -> None:
    settings = Settings(_env_file=None)
    storage = S3ObjectStorage(settings)
    storage.ensure_bucket()
    key = f"integration/p11-signed-url/{uuid4()}/original"
    payload = b"synthetic signed URL deletion probe"
    storage.put_immutable(
        key,
        io.BytesIO(payload),
        metadata=ObjectMetadata(len(payload), hashlib.sha256(payload).hexdigest(), str(uuid4())),
        media_type="application/octet-stream",
    )
    url = storage.client.generate_presigned_url(
        "get_object", Params={"Bucket": storage.bucket, "Key": key}, ExpiresIn=60
    )
    try:
        assert httpx.get(url, timeout=3).content == payload
        storage.delete(key)
        assert httpx.get(url, timeout=3).status_code in {404, 403}
        storage.delete(key)
    finally:
        storage.delete(key)
