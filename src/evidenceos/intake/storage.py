from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from evidenceos.config import Settings
from evidenceos.intake.validation import BinaryStream


class ObjectStorageError(RuntimeError):
    """Redacted S3-compatible storage failure."""


class ObjectAlreadyExists(ObjectStorageError):
    pass


@dataclass(frozen=True)
class ObjectMetadata:
    byte_size: int
    checksum_sha256: str
    upload_id: str


class ObjectStorage(Protocol):
    def ensure_bucket(self) -> None: ...
    def put_immutable(
        self, key: str, body: BinaryStream, *, metadata: ObjectMetadata, media_type: str
    ) -> None: ...
    def inspect(self, key: str) -> ObjectMetadata: ...
    def read_bytes(self, key: str, max_bytes: int) -> bytes: ...
    def delete_if_owned(self, key: str, upload_id: str) -> bool: ...
    def delete(self, key: str) -> None: ...


class S3ObjectStorage:
    def __init__(self, settings: Settings) -> None:
        self.bucket = settings.object_storage_bucket
        self._managed_bucket = settings.object_storage_use_iam
        options: dict[str, object] = {}
        if settings.object_storage_access_key and settings.object_storage_secret_key:
            options = {
                "aws_access_key_id": settings.object_storage_access_key.get_secret_value(),
                "aws_secret_access_key": settings.object_storage_secret_key.get_secret_value(),
            }
        self.client = boto3.client(
            "s3",
            endpoint_url=(
                str(settings.object_storage_endpoint_url)
                if settings.object_storage_endpoint_url is not None
                else None
            ),
            region_name=settings.object_storage_region,
            use_ssl=settings.object_storage_secure,
            **options,
            config=Config(
                connect_timeout=settings.object_storage_connect_timeout_seconds,
                read_timeout=settings.object_storage_read_timeout_seconds,
                retries={"max_attempts": settings.object_storage_max_retries, "mode": "standard"},
                s3={"addressing_style": "path"},
            ),
        )

    def ensure_bucket(self) -> None:
        try:
            self.client.head_bucket(Bucket=self.bucket)
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code", ""))
            if code not in {"404", "NoSuchBucket", "NotFound"}:
                raise ObjectStorageError("object storage unavailable") from exc
            if self._managed_bucket:
                raise ObjectStorageError("configured bucket is unavailable") from exc
            try:
                self.client.create_bucket(Bucket=self.bucket)
            except (BotoCoreError, ClientError) as create_exc:
                raise ObjectStorageError("object storage unavailable") from create_exc
        except BotoCoreError as exc:
            raise ObjectStorageError("object storage unavailable") from exc

    def put_immutable(
        self, key: str, body: BinaryStream, *, metadata: ObjectMetadata, media_type: str
    ) -> None:
        body.seek(0)
        try:
            self.client.put_object(
                Bucket=self.bucket,
                Key=key,
                Body=body,
                ContentLength=metadata.byte_size,
                ContentType=media_type,
                Metadata={
                    "sha256": metadata.checksum_sha256,
                    "upload-id": metadata.upload_id,
                },
                IfNoneMatch="*",
            )
        except ClientError as exc:
            status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
            if status in {409, 412}:
                raise ObjectAlreadyExists("immutable object already exists") from exc
            raise ObjectStorageError("object storage write failed") from exc
        except BotoCoreError as exc:
            raise ObjectStorageError("object storage write failed") from exc

    def inspect(self, key: str) -> ObjectMetadata:
        try:
            response = self.client.head_object(Bucket=self.bucket, Key=key)
            metadata = response.get("Metadata", {})
            return ObjectMetadata(
                byte_size=int(response["ContentLength"]),
                checksum_sha256=str(metadata.get("sha256", "")),
                upload_id=str(metadata.get("upload-id", "")),
            )
        except (BotoCoreError, ClientError, KeyError, TypeError, ValueError) as exc:
            raise ObjectStorageError("object storage verification failed") from exc

    def read_bytes(self, key: str, max_bytes: int) -> bytes:
        try:
            response = self.client.get_object(Bucket=self.bucket, Key=key)
            body = response["Body"]
            try:
                content = body.read(max_bytes + 1)
            finally:
                body.close()
            if len(content) > max_bytes:
                raise ObjectStorageError("object exceeds processing size limit")
            return bytes(content)
        except ObjectStorageError:
            raise
        except (BotoCoreError, ClientError, KeyError, TypeError) as exc:
            raise ObjectStorageError("object storage read failed") from exc

    def delete_if_owned(self, key: str, upload_id: str) -> bool:
        current = self.inspect(key)
        if current.upload_id != upload_id:
            return False
        try:
            self.client.delete_object(Bucket=self.bucket, Key=key)
            return True
        except (BotoCoreError, ClientError) as exc:
            raise ObjectStorageError("object storage cleanup failed") from exc

    def delete(self, key: str) -> None:
        """Idempotent removal; S3-compatible DELETE also revokes issued GET URLs."""
        try:
            self.client.delete_object(Bucket=self.bucket, Key=key)
        except (BotoCoreError, ClientError) as exc:
            raise ObjectStorageError("object storage cleanup failed") from exc
