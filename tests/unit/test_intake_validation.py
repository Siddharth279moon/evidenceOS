from __future__ import annotations

import io
import struct
import zipfile

import pytest

from evidenceos.config import Settings
from evidenceos.intake.validation import (
    DOCX_MEDIA_TYPE,
    PDF_MEDIA_TYPE,
    UploadValidationError,
    stream_and_validate,
)


def settings(**values: object) -> Settings:
    defaults: dict[str, object] = {
        "upload_max_bytes": 4096,
        "upload_spool_max_bytes": 1024,
        "docx_max_entries": 10,
        "docx_max_uncompressed_bytes": 4096,
        "docx_max_entry_bytes": 2048,
        "docx_max_compression_ratio": 20,
    }
    defaults.update(values)
    return Settings(_env_file=None, **defaults)


def docx(entries: list[tuple[str, bytes]] | None = None) -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, content in entries or [
            ("[Content_Types].xml", b"<Types/>"),
            ("word/document.xml", b"<document/>"),
        ]:
            archive.writestr(name, content)
    return output.getvalue()


def validate(data: bytes, filename: str, media_type: str, **limits: object) -> None:
    upload = stream_and_validate(io.BytesIO(data), filename, media_type, settings(**limits))
    upload.close()


def test_valid_pdf_and_minimal_docx() -> None:
    validate(b"%PDF-1.7\nsynthetic", "spec.pdf", PDF_MEDIA_TYPE)
    validate(docx(), "spec.docx", DOCX_MEDIA_TYPE)


@pytest.mark.parametrize(
    ("data", "filename", "media_type", "message"),
    [
        (b"", "empty.pdf", PDF_MEDIA_TYPE, "empty"),
        (b"x" * 4097, "large.pdf", PDF_MEDIA_TYPE, "byte limit"),
        (b"%PDF-", "bad.txt", "text/plain", "unsupported upload filename"),
        (b"%PDF-", "bad.pdf", "text/plain", "media type"),
        (b"not-pdf", "bad.pdf", PDF_MEDIA_TYPE, "signature"),
        (docx(), "bad.pdf", PDF_MEDIA_TYPE, "signature"),
        (b"PK\x03\x04ordinary", "bad.docx", DOCX_MEDIA_TYPE, "DOCX container"),
        (b"%PDF-", "archive.pdf.exe", PDF_MEDIA_TYPE, "unsupported upload filename"),
        (b"%PDF-", "../spec.pdf", PDF_MEDIA_TYPE, "filename"),
        (b"%PDF-", "folder\\spec.pdf", PDF_MEDIA_TYPE, "filename"),
        (b"%PDF-", "bad\x00.pdf", PDF_MEDIA_TYPE, "filename"),
        (b"%PDF-", "bad\n.pdf", PDF_MEDIA_TYPE, "filename"),
        (b"%PDF-", "x" * 252 + ".pdf", PDF_MEDIA_TYPE, "filename"),
    ],
)
def test_invalid_streams_and_names(
    data: bytes, filename: str, media_type: str, message: str
) -> None:
    with pytest.raises(UploadValidationError, match=message):
        validate(data, filename, media_type)


@pytest.mark.parametrize(
    ("entries", "message"),
    [
        ([("word/document.xml", b"x")], "invalid DOCX"),
        ([("[Content_Types].xml", b"x"), ("../word/document.xml", b"x")], "unsafe"),
        ([("[Content_Types].xml", b"x"), ("/word/document.xml", b"x")], "unsafe"),
        (
            [
                ("[Content_Types].xml", b"x"),
                ("word/document.xml", b"x"),
                ("WORD/DOCUMENT.XML", b"x"),
            ],
            "duplicate",
        ),
    ],
)
def test_unsafe_docx_entries(entries: list[tuple[str, bytes]], message: str) -> None:
    with pytest.raises(UploadValidationError, match=message):
        validate(docx(entries), "bad.docx", DOCX_MEDIA_TYPE)


def test_backslash_docx_path_is_rejected() -> None:
    payload = docx().replace(b"word/document.xml", b"word\\document.xml")
    with pytest.raises(UploadValidationError, match="unsafe"):
        validate(payload, "bad.docx", DOCX_MEDIA_TYPE)


def test_docx_entry_count_size_total_and_compression_limits() -> None:
    many = [("[Content_Types].xml", b"x"), ("word/document.xml", b"x")] + [
        (f"word/{index}.xml", b"x") for index in range(9)
    ]
    with pytest.raises(UploadValidationError, match="too many"):
        validate(docx(many), "bad.docx", DOCX_MEDIA_TYPE)
    with pytest.raises(UploadValidationError, match="entry exceeds"):
        validate(
            docx([("[Content_Types].xml", b"x"), ("word/document.xml", b"x" * 1200)]),
            "bad.docx",
            DOCX_MEDIA_TYPE,
            docx_max_entry_bytes=1024,
        )
    with pytest.raises(UploadValidationError, match="uncompressed"):
        validate(
            docx([("[Content_Types].xml", b"x" * 700), ("word/document.xml", b"x" * 700)]),
            "bad.docx",
            DOCX_MEDIA_TYPE,
            docx_max_entry_bytes=1024,
            docx_max_uncompressed_bytes=1024,
            docx_max_compression_ratio=1000,
        )
    with pytest.raises(UploadValidationError, match="compression ratio"):
        validate(
            docx([("[Content_Types].xml", b"x"), ("word/document.xml", b"0" * 800)]),
            "bad.docx",
            DOCX_MEDIA_TYPE,
            docx_max_compression_ratio=2,
        )


def test_encrypted_docx_entry_is_rejected_from_metadata() -> None:
    payload = bytearray(docx())
    local = payload.find(b"PK\x03\x04")
    central = payload.find(b"PK\x01\x02")
    local_flags = struct.unpack_from("<H", payload, local + 6)[0] | 1
    central_flags = struct.unpack_from("<H", payload, central + 8)[0] | 1
    struct.pack_into("<H", payload, local + 6, local_flags)
    struct.pack_into("<H", payload, central + 8, central_flags)
    with pytest.raises(UploadValidationError, match="encrypted"):
        validate(bytes(payload), "encrypted.docx", DOCX_MEDIA_TYPE)
