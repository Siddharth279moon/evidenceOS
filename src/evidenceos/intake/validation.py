from __future__ import annotations

import hashlib
import re
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Protocol

from evidenceos.config import Settings

PDF_MEDIA_TYPE = "application/pdf"
DOCX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
ALLOWED_TYPES = {".pdf": PDF_MEDIA_TYPE, ".docx": DOCX_MEDIA_TYPE}
CONTROL_PATTERN = re.compile(r"[\x00-\x1f\x7f]")


class UploadValidationError(ValueError):
    """Safe upload validation failure."""


class BinaryStream(Protocol):
    def read(self, size: int = -1) -> bytes: ...
    def write(self, data: bytes) -> int: ...
    def seek(self, offset: int, whence: int = 0) -> int: ...
    def close(self) -> None: ...


@dataclass
class ValidatedUpload:
    file: BinaryStream
    display_filename: str
    media_type: str
    checksum_sha256: str
    byte_size: int

    def close(self) -> None:
        self.file.close()


def validate_filename(
    filename: str | None, media_type: str | None, settings: Settings
) -> tuple[str, str]:
    if filename is None or not filename or len(filename) > settings.upload_filename_max_length:
        raise UploadValidationError("invalid upload filename")
    if CONTROL_PATTERN.search(filename) or "/" in filename or "\\" in filename:
        raise UploadValidationError("invalid upload filename")
    path = PurePosixPath(filename)
    suffix = path.suffix.casefold()
    if suffix not in ALLOWED_TYPES or "." in path.stem:
        raise UploadValidationError("unsupported upload filename")
    expected = ALLOWED_TYPES[suffix]
    if media_type != expected:
        raise UploadValidationError("unsupported or mismatched media type")
    return filename, expected


def stream_and_validate(
    source: BinaryStream, filename: str | None, media_type: str | None, settings: Settings
) -> ValidatedUpload:
    display_filename, expected_type = validate_filename(filename, media_type, settings)
    output = tempfile.SpooledTemporaryFile(  # noqa: SIM115 - ownership is returned
        max_size=settings.upload_spool_max_bytes, mode="w+b"
    )
    digest = hashlib.sha256()
    size = 0
    try:
        while chunk := source.read(64 * 1024):
            size += len(chunk)
            if size > settings.upload_max_bytes:
                raise UploadValidationError("upload exceeds configured byte limit")
            digest.update(chunk)
            output.write(chunk)
        if size == 0:
            raise UploadValidationError("upload is empty")
        output.seek(0)
        if expected_type == PDF_MEDIA_TYPE:
            if output.read(5) != b"%PDF-":
                raise UploadValidationError("invalid PDF signature")
        else:
            _validate_docx(output, settings)
        output.seek(0)
        return ValidatedUpload(output, display_filename, expected_type, digest.hexdigest(), size)
    except BaseException:
        output.close()
        raise


def _validate_docx(file: BinaryStream, settings: Settings) -> None:
    try:
        with zipfile.ZipFile(file) as archive:
            entries = archive.infolist()
            if len(entries) > settings.docx_max_entries:
                raise UploadValidationError("DOCX archive has too many entries")
            normalized: set[str] = set()
            total_size = 0
            for entry in entries:
                name = entry.orig_filename
                path = PurePosixPath(name)
                if (
                    not name
                    or "\\" in name
                    or name.startswith("/")
                    or re.match(r"^[A-Za-z]:", name)
                    or ".." in path.parts
                    or CONTROL_PATTERN.search(name)
                ):
                    raise UploadValidationError("unsafe DOCX archive path")
                canonical = "/".join(
                    part for part in path.parts if part not in {"", "."}
                ).casefold()
                if canonical in normalized:
                    raise UploadValidationError("duplicate DOCX archive entry")
                normalized.add(canonical)
                if entry.flag_bits & 0x1:
                    raise UploadValidationError("encrypted DOCX entries are not supported")
                if entry.file_size > settings.docx_max_entry_bytes:
                    raise UploadValidationError("DOCX entry exceeds configured limit")
                total_size += entry.file_size
                if total_size > settings.docx_max_uncompressed_bytes:
                    raise UploadValidationError("DOCX archive exceeds uncompressed limit")
                ratio = entry.file_size / max(entry.compress_size, 1)
                if ratio > settings.docx_max_compression_ratio:
                    raise UploadValidationError("DOCX compression ratio exceeds configured limit")
            if not {"[content_types].xml", "word/document.xml"} <= normalized:
                raise UploadValidationError("invalid DOCX container")
    except UploadValidationError:
        raise
    except (OSError, zipfile.BadZipFile, zipfile.LargeZipFile, ValueError) as exc:
        raise UploadValidationError("invalid DOCX container") from exc
