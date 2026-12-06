from __future__ import annotations

import io
import threading
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select, text
from sqlalchemy.orm import Session

from evidenceos.api.app import create_app
from evidenceos.config import Settings
from evidenceos.domain.enums import (
    AuditOutcome,
    IngestionErrorCategory,
    ProcessingStatus,
    SecurityAction,
)
from evidenceos.extraction.service import ExtractionProcessor
from evidenceos.indexing.embeddings import DeterministicEmbeddingProvider
from evidenceos.indexing.service import IndexingProcessor
from evidenceos.intake.outbox import OutboxRelay
from evidenceos.intake.services import PlaceholderProcessor
from evidenceos.intake.storage import ObjectAlreadyExists, ObjectMetadata, ObjectStorageError
from evidenceos.persistence.models import (
    Chunk,
    Document,
    DocumentVersion,
    ExtractedTable,
    ExtractionBlock,
    ExtractionRun,
    IndexingRun,
    IngestionJob,
    IngestionOutbox,
    Page,
    SecurityAuditEvent,
    UploadRequest,
)
from evidenceos.persistence.security_repositories import SecurityRepository
from evidenceos.persistence.session import create_session_factory
from evidenceos.reranking.provider import DeterministicReranker

pytestmark = pytest.mark.integration
PDF = b"%PDF-1.7\nsynthetic intake fixture"


class MemoryStorage:
    def __init__(self) -> None:
        self.objects: dict[str, tuple[bytes, ObjectMetadata, str]] = {}
        self.lock = threading.Lock()
        self.fail_writes = False

    def ensure_bucket(self) -> None:
        return None

    def put_immutable(
        self, key: str, body: object, *, metadata: ObjectMetadata, media_type: str
    ) -> None:
        if self.fail_writes:
            raise ObjectStorageError("object storage write failed")
        reader = body
        reader.seek(0)  # type: ignore[attr-defined]
        data = reader.read()  # type: ignore[attr-defined]
        with self.lock:
            if key in self.objects:
                raise ObjectAlreadyExists("exists")
            self.objects[key] = (data, metadata, media_type)

    def inspect(self, key: str) -> ObjectMetadata:
        try:
            return self.objects[key][1]
        except KeyError as exc:
            raise ObjectStorageError("object storage verification failed") from exc

    def read_bytes(self, key: str, max_bytes: int) -> bytes:
        try:
            value = self.objects[key][0]
        except KeyError as exc:
            raise ObjectStorageError("object storage read failed") from exc
        if len(value) > max_bytes:
            raise ObjectStorageError("object exceeds processing size limit")
        return value

    def delete_if_owned(self, key: str, upload_id: str) -> bool:
        with self.lock:
            current = self.objects.get(key)
            if current is None or current[1].upload_id != upload_id:
                return False
            del self.objects[key]
            return True


@pytest.fixture
def intake_context(
    p02_engine: Engine, p02_database_url: str
) -> Iterator[tuple[TestClient, Engine, MemoryStorage]]:
    with p02_engine.begin() as connection:
        connection.execute(text("TRUNCATE users, organizations CASCADE"))
    storage = MemoryStorage()
    settings = Settings(
        _env_file=None,
        environment="test",
        postgres_dsn=p02_database_url,
        auth_signing_secret="integration-test-signing-secret-value",
    )
    application = create_app(
        settings=settings,
        session_factory=create_session_factory(p02_engine),
        object_storage=storage,
        embedding_provider=DeterministicEmbeddingProvider(),
        reranker=DeterministicReranker(),
    )
    with TestClient(application) as client:
        yield client, p02_engine, storage
    with p02_engine.begin() as connection:
        connection.execute(text("TRUNCATE users, organizations CASCADE"))


def register(client: TestClient, email: str) -> dict[str, str]:
    response = client.post(
        "/auth/register",
        json={
            "email": email,
            "display_name": email.split("@")[0],
            "password": "correct horse battery",
        },
    )
    assert response.status_code == 201
    return response.json()


def login(client: TestClient, email: str) -> str:
    response = client.post(
        "/auth/token",
        data={"username": email, "password": "correct horse battery"},
    )
    assert response.status_code == 200
    return str(response.json()["access_token"])


def auth(token: str, key: str | None = None) -> dict[str, str]:
    result = {"Authorization": f"Bearer {token}"}
    if key is not None:
        result["Idempotency-Key"] = key
    return result


def setup_project(client: TestClient) -> tuple[dict[str, str], str, str]:
    user = register(client, "editor@example.com")
    token = login(client, user["email"])
    organization = client.post(
        "/organizations",
        json={"name": "Intake Tenant", "slug": "intake-tenant"},
        headers=auth(token),
    ).json()
    project = client.post(
        f"/organizations/{organization['id']}/projects",
        json={"name": "Intake Project", "slug": "intake-project"},
        headers=auth(token),
    ).json()
    return user, token, project["id"]


def upload_document(
    client: TestClient,
    token: str,
    project_id: str,
    *,
    key: str = "upload-request-0001",
    content: bytes = PDF,
    title: str = "Specification",
) -> object:
    return client.post(
        f"/projects/{project_id}/documents",
        headers=auth(token, key),
        data={"title": title, "role": "project_specification"},
        files={"file": ("spec.pdf", io.BytesIO(content), "application/pdf")},
    )


def test_p13_read_only_access_job_and_original_contracts(
    intake_context: tuple[TestClient, Engine, MemoryStorage],
) -> None:
    client, _, _ = intake_context
    _, owner_token, project_id = setup_project(client)
    upload = upload_document(client, owner_token, project_id)
    assert upload.status_code == 201
    payload = upload.json()
    version_id = payload["version"]["id"]
    job_id = payload["ingestion_job"]["id"]
    access = client.get(f"/projects/{project_id}/my-access", headers=auth(owner_token))
    assert access.status_code == 200
    assert access.json() == {
        "organization_role": "owner",
        "project_role": "editor",
        "can_create_project": True,
        "can_edit_content": True,
        "can_review_requirements": False,
    }
    organization_id = payload["document"]["organization_id"]
    organization_access = client.get(
        f"/organizations/{organization_id}/my-access", headers=auth(owner_token)
    )
    assert organization_access.status_code == 200
    assert organization_access.json() == {"role": "owner", "can_create_project": True}
    job = client.get(f"/document-versions/{version_id}/ingestion-job", headers=auth(owner_token))
    assert job.status_code == 200 and job.json()["id"] == job_id
    original = client.get(f"/document-versions/{version_id}/original", headers=auth(owner_token))
    assert original.status_code == 200 and original.content == PDF
    assert original.headers["cache-control"] == "no-store"
    assert original.headers["x-content-type-options"] == "nosniff"

    viewer = register(client, "p13-viewer@example.com")
    viewer_token = login(client, viewer["email"])
    client.post(
        f"/organizations/{organization_id}/members",
        json={"user_id": viewer["id"], "role": "member"},
        headers=auth(owner_token),
    )
    client.post(
        f"/projects/{project_id}/members",
        json={"user_id": viewer["id"], "role": "viewer"},
        headers=auth(owner_token),
    )
    viewer_access = client.get(f"/projects/{project_id}/my-access", headers=auth(viewer_token))
    assert viewer_access.status_code == 200
    assert viewer_access.json()["can_edit_content"] is False
    assert viewer_access.json()["can_review_requirements"] is False
    assert (
        client.get(
            f"/document-versions/{version_id}/original", headers=auth(viewer_token)
        ).status_code
        == 200
    )

    outsider = register(client, "p13-outsider@example.com")
    outsider_token = login(client, outsider["email"])
    assert (
        client.get(f"/projects/{project_id}/my-access", headers=auth(outsider_token)).status_code
        == 404
    )
    assert (
        client.get(
            f"/document-versions/{version_id}/original", headers=auth(outsider_token)
        ).status_code
        == 404
    )
    assert (
        client.get(
            f"/document-versions/{version_id}/ingestion-job", headers=auth(outsider_token)
        ).status_code
        == 404
    )


def test_p05_extraction_provenance_api_reprocessing_and_tenant_isolation(
    intake_context: tuple[TestClient, Engine, MemoryStorage],
    p02_database_url: str,
) -> None:
    client, engine, storage = intake_context
    _, token, project_id = setup_project(client)
    fixture = (
        Path(__file__).parents[1] / "fixtures" / "p05" / "native-text-table.pdf"
    ).read_bytes()
    response = upload_document(client, token, project_id, content=fixture, key="p05-native-fixture")
    assert response.status_code == 201, response.text
    payload = response.json()
    version_id = payload["version"]["id"]
    job_id = payload["ingestion_job"]["id"]
    settings = Settings(
        _env_file=None,
        environment="test",
        postgres_dsn=p02_database_url,
        auth_signing_secret="integration-test-signing-secret-value",
    )
    processor = ExtractionProcessor(settings, create_session_factory(engine), storage)
    assert processor.process(UUID(job_id)) == "ready"

    pages = client.get(f"/document-versions/{version_id}/pages", headers=auth(token))
    assert pages.status_code == 200
    assert pages.json()[0]["extraction_method"] == "native"
    assert "42 bar" in pages.json()[0]["text"]
    blocks = client.get(f"/document-versions/{version_id}/blocks?limit=2", headers=auth(token))
    assert blocks.status_code == 200
    assert len(blocks.json()) == 2
    assert blocks.json()[0]["page_number"] == 1
    tables = client.get(f"/document-versions/{version_id}/tables", headers=auth(token))
    assert tables.status_code == 200
    table = client.get(
        f"/document-versions/{version_id}/tables/{tables.json()[0]['id']}",
        headers=auth(token),
    )
    assert table.status_code == 200
    assert any(cell["text"] == "42 bar" for cell in table.json()["cells"])
    report = client.get(f"/document-versions/{version_id}/extraction-report", headers=auth(token))
    assert report.status_code == 200
    assert report.json()["parsed_pages"] == 1
    assert report.json()["table_count"] >= 1

    with engine.connect() as connection:
        organization_id = connection.scalar(
            select(DocumentVersion.organization_id).where(DocumentVersion.id == UUID(version_id))
        )
    assert organization_id is not None
    for role in ("reviewer", "viewer"):
        reader = register(client, f"p05-{role}@example.com")
        reader_token = login(client, reader["email"])
        assert (
            client.post(
                f"/organizations/{organization_id}/members",
                headers=auth(token),
                json={"user_id": reader["id"], "role": "member"},
            ).status_code
            == 201
        )
        assert (
            client.post(
                f"/projects/{project_id}/members",
                headers=auth(token),
                json={"user_id": reader["id"], "role": role},
            ).status_code
            == 201
        )
        for route in ("pages", "blocks", "tables", "extraction-report"):
            assert (
                client.get(
                    f"/document-versions/{version_id}/{route}", headers=auth(reader_token)
                ).status_code
                == 200
            )
        assert (
            client.post(
                f"/document-versions/{version_id}/reprocess", headers=auth(reader_token)
            ).status_code
            == 403
        )

    outsider = register(client, "p05-outsider@example.com")
    outsider_token = login(client, outsider["email"])
    denied = client.get(f"/document-versions/{version_id}/pages", headers=auth(outsider_token))
    assert denied.status_code == 404

    reprocess = client.post(f"/document-versions/{version_id}/reprocess", headers=auth(token))
    assert reprocess.status_code == 200
    assert reprocess.json()["status"] == "queued"
    assert processor.process(UUID(job_id)) == "ready"
    with engine.connect() as connection:
        assert (
            connection.scalar(
                select(func.count())
                .select_from(ExtractionRun)
                .where(ExtractionRun.active.is_(True))
            )
            == 1
        )
        assert connection.scalar(
            select(func.count())
            .select_from(ExtractionBlock)
            .where(ExtractionBlock.document_version_id == UUID(version_id))
        ) == len(client.get(f"/document-versions/{version_id}/blocks", headers=auth(token)).json())

    # A failed reprocess never removes the last valid active evidence set.
    queued = client.post(f"/document-versions/{version_id}/reprocess", headers=auth(token))
    assert queued.status_code == 200
    with engine.connect() as connection:
        storage_key = connection.scalar(
            select(DocumentVersion.storage_key).where(DocumentVersion.id == UUID(version_id))
        )
    assert storage_key is not None
    original = storage.objects[storage_key]
    storage.objects[storage_key] = (b"corrupted", original[1], original[2])
    assert processor.process(UUID(job_id)) == "failed"
    failed_job = client.get(f"/ingestion-jobs/{job_id}", headers=auth(token))
    assert failed_job.status_code == 200
    assert failed_job.json()["error_code"] == "OBJECT_CONTENT_MISMATCH"
    assert "error_message" not in failed_job.json()
    assert "corrupted" not in failed_job.text
    with engine.connect() as connection:
        assert (
            connection.scalar(
                select(func.count())
                .select_from(ExtractionRun)
                .where(ExtractionRun.active.is_(True))
            )
            == 1
        )
        assert (
            connection.scalar(
                select(func.count())
                .select_from(ExtractedTable)
                .where(ExtractedTable.document_version_id == UUID(version_id))
            )
            >= 1
        )


def test_idempotent_upload_duplicate_policy_and_monotonic_versions(
    intake_context: tuple[TestClient, Engine, MemoryStorage],
) -> None:
    client, engine, storage = intake_context
    _, token, project_id = setup_project(client)
    first = upload_document(client, token, project_id)
    assert first.status_code == 201, first.text
    replay = upload_document(client, token, project_id)
    assert replay.status_code == 201
    assert replay.json()["replayed"] is True
    assert replay.json()["version"]["id"] == first.json()["version"]["id"]
    conflict = upload_document(client, token, project_id, content=b"%PDF-1.7\nchanged")
    assert conflict.status_code == 409

    document_id = first.json()["document"]["id"]
    duplicate = client.post(
        f"/documents/{document_id}/versions",
        headers=auth(token, "upload-version-0001"),
        files={"file": ("same.pdf", io.BytesIO(PDF), "application/pdf")},
    )
    assert duplicate.status_code == 201
    assert duplicate.json()["version"]["id"] == first.json()["version"]["id"]
    changed = client.post(
        f"/documents/{document_id}/versions",
        headers=auth(token, "upload-version-0002"),
        files={"file": ("changed.pdf", io.BytesIO(b"%PDF-1.7\nrevision"), "application/pdf")},
    )
    assert changed.status_code == 201
    assert changed.json()["version"]["version_number"] == 2

    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(Document)) == 1
        assert session.scalar(select(func.count()).select_from(DocumentVersion)) == 2
        assert session.scalar(select(func.count()).select_from(IngestionJob)) == 2
        assert session.scalar(select(func.count()).select_from(IngestionOutbox)) == 2
        assert session.scalar(select(func.count()).select_from(UploadRequest)) == 3
    assert len(storage.objects) == 2
    assert all("spec.pdf" not in key and "changed.pdf" not in key for key in storage.objects)


def test_placeholder_is_idempotent_needs_review_and_creates_no_derived_content(
    intake_context: tuple[TestClient, Engine, MemoryStorage],
) -> None:
    client, engine, storage = intake_context
    _, token, project_id = setup_project(client)
    response = upload_document(client, token, project_id)
    job_id = UUID(response.json()["ingestion_job"]["id"])
    processor = PlaceholderProcessor(create_session_factory(engine), storage)

    assert processor.process(job_id) == "needs_review"
    assert processor.process(job_id) == "duplicate"
    status_response = client.get(f"/ingestion-jobs/{job_id}", headers=auth(token))
    assert status_response.json()["status"] == "needs_review"
    assert status_response.json()["error_code"] == "PARSER_NOT_IMPLEMENTED"
    with Session(engine) as session:
        job = session.get(IngestionJob, job_id)
        assert job is not None and job.attempt_count == 1
        assert session.scalar(select(func.count()).select_from(Page)) == 0
        assert session.scalar(select(func.count()).select_from(Chunk)) == 0

    retry = client.post(f"/ingestion-jobs/{job_id}/retry", headers=auth(token))
    assert retry.status_code == 200
    assert retry.json()["status"] == "queued"
    assert processor.process(job_id) == "needs_review"
    with Session(engine) as session:
        job = session.get(IngestionJob, job_id)
        assert job is not None and job.attempt_count == 2


def test_concurrent_same_key_and_concurrent_versions_do_not_duplicate(
    intake_context: tuple[TestClient, Engine, MemoryStorage],
) -> None:
    client, engine, storage = intake_context
    _, token, project_id = setup_project(client)
    with ThreadPoolExecutor(max_workers=2) as executor:
        responses = list(
            executor.map(
                lambda _: upload_document(client, token, project_id, key="concurrent-upload-01"),
                range(2),
            )
        )
    assert [response.status_code for response in responses] == [201, 201]
    assert len({response.json()["version"]["id"] for response in responses}) == 1
    document_id = responses[0].json()["document"]["id"]

    def version_upload(index: int) -> object:
        return client.post(
            f"/documents/{document_id}/versions",
            headers=auth(token, f"concurrent-version-{index:02d}"),
            files={
                "file": (
                    f"revision-{index}.pdf",
                    io.BytesIO(f"%PDF-1.7\nrevision-{index}".encode()),
                    "application/pdf",
                )
            },
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        versions = list(executor.map(version_upload, (1, 2)))
    assert [response.status_code for response in versions] == [201, 201]
    assert sorted(response.json()["version"]["version_number"] for response in versions) == [2, 3]
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(DocumentVersion)) == 3
        assert session.scalar(select(func.count()).select_from(IngestionJob)) == 3
        assert session.scalar(select(func.count()).select_from(IngestionOutbox)) == 3
    assert len(storage.objects) == 3


def test_storage_and_database_failures_leave_no_false_success_or_orphan(
    intake_context: tuple[TestClient, Engine, MemoryStorage], monkeypatch: pytest.MonkeyPatch
) -> None:
    client, engine, storage = intake_context
    _, token, project_id = setup_project(client)
    storage.fail_writes = True
    unavailable = upload_document(client, token, project_id, key="storage-failure-01")
    assert unavailable.status_code == 503
    storage.fail_writes = False

    def fail_audit(*args: object, **kwargs: object) -> None:
        del args, kwargs
        raise RuntimeError("simulated database-side audit failure")

    monkeypatch.setattr(SecurityRepository, "append_audit", fail_audit)
    with pytest.raises(RuntimeError, match="audit failure"):
        upload_document(client, token, project_id, key="database-failure-01")
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(Document)) == 0
        assert session.scalar(select(func.count()).select_from(DocumentVersion)) == 0
        assert session.scalar(select(func.count()).select_from(IngestionJob)) == 0
    assert storage.objects == {}


def test_worker_detects_integrity_mismatch_and_cancellation_race(
    intake_context: tuple[TestClient, Engine, MemoryStorage],
) -> None:
    client, engine, storage = intake_context
    _, token, project_id = setup_project(client)
    uploaded = upload_document(client, token, project_id).json()
    job_id = UUID(uploaded["ingestion_job"]["id"])
    key = next(iter(storage.objects))
    data, metadata, media_type = storage.objects[key]
    storage.objects[key] = (
        data,
        ObjectMetadata(metadata.byte_size, "0" * 64, metadata.upload_id),
        media_type,
    )
    processor = PlaceholderProcessor(create_session_factory(engine), storage)
    assert processor.process(job_id) == "failed"
    with Session(engine) as session:
        job = session.get(IngestionJob, job_id)
        assert job is not None and job.error_code == "OBJECT_INTEGRITY_MISMATCH"

    second = upload_document(
        client, token, project_id, key="cancellation-race-01", title="Race"
    ).json()
    second_job = UUID(second["ingestion_job"]["id"])
    started, release = threading.Event(), threading.Event()
    original_inspect = storage.inspect

    def blocking_inspect(object_key: str) -> ObjectMetadata:
        started.set()
        assert release.wait(timeout=5)
        return original_inspect(object_key)

    storage.inspect = blocking_inspect  # type: ignore[method-assign]
    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(processor.process, second_job)
        assert started.wait(timeout=5)
        assert (
            client.post(f"/ingestion-jobs/{second_job}/cancel", headers=auth(token)).status_code
            == 200
        )
        release.set()
        assert future.result(timeout=5) == "cancelled"


def test_outbox_failure_remains_pending_then_recovers(
    intake_context: tuple[TestClient, Engine, MemoryStorage],
) -> None:
    client, engine, _ = intake_context
    _, token, project_id = setup_project(client)
    upload_document(client, token, project_id)

    class Publisher:
        failing = True

        def publish(self, job_id: UUID) -> str:
            del job_id
            if self.failing:
                raise ConnectionError("broker unavailable")
            return "task-1"

    publisher = Publisher()
    relay = OutboxRelay(create_session_factory(engine), publisher)
    assert relay.dispatch() == 0
    with Session(engine) as session:
        row = session.scalars(select(IngestionOutbox)).one()
        assert row.dispatched_at is None
        row.available_at = row.created_at
        session.commit()
    publisher.failing = False
    assert relay.dispatch() == 1
    assert relay.dispatch() == 0


def test_outbox_exhaustion_is_terminal_visible_and_audited(
    intake_context: tuple[TestClient, Engine, MemoryStorage],
) -> None:
    client, engine, _ = intake_context
    _, token, project_id = setup_project(client)
    uploaded = upload_document(client, token, project_id).json()

    class FailingPublisher:
        def publish(self, job_id: UUID) -> str:
            del job_id
            raise ConnectionError("broker unavailable")

    assert (
        OutboxRelay(create_session_factory(engine), FailingPublisher(), max_attempts=1).dispatch()
        == 0
    )
    with Session(engine) as session:
        row = session.scalars(select(IngestionOutbox)).one()
        job = session.get(IngestionJob, UUID(uploaded["ingestion_job"]["id"]))
        audit = session.scalars(
            select(SecurityAuditEvent).where(
                SecurityAuditEvent.action == SecurityAction.INGESTION_TERMINAL_FAILURE
            )
        ).one()
        assert row.terminal_at is not None
        assert job is not None and job.status == ProcessingStatus.FAILED
        assert job.error_category == IngestionErrorCategory.DISPATCH
        assert job.error_code == "BROKER_PUBLICATION_EXHAUSTED"
        assert audit.outcome == AuditOutcome.FAILURE
        assert audit.metadata_json == {"error_code": "BROKER_PUBLICATION_EXHAUSTED"}


def test_content_authorization_and_cross_tenant_hiding(
    intake_context: tuple[TestClient, Engine, MemoryStorage],
) -> None:
    client, engine, storage = intake_context
    editor, token, project_id = setup_project(client)
    uploaded = upload_document(client, token, project_id).json()
    document_id = uploaded["document"]["id"]

    viewer = register(client, "viewer@example.com")
    owner_only = register(client, "owner-only@example.com")
    outsider = register(client, "outsider@example.com")
    viewer_token = login(client, viewer["email"])
    owner_only_token = login(client, owner_only["email"])
    outsider_token = login(client, outsider["email"])
    organization_id = uploaded["document"]["organization_id"]
    for target, role in ((viewer, "member"), (owner_only, "owner")):
        assert (
            client.post(
                f"/organizations/{organization_id}/members",
                headers=auth(token),
                json={"user_id": target["id"], "role": role},
            ).status_code
            == 201
        )
    assert (
        client.post(
            f"/projects/{project_id}/members",
            headers=auth(token),
            json={"user_id": viewer["id"], "role": "viewer"},
        ).status_code
        == 201
    )

    assert client.get(f"/documents/{document_id}", headers=auth(viewer_token)).status_code == 200
    assert (
        upload_document(client, viewer_token, project_id, key="viewer-upload-01").status_code == 403
    )
    assert len(storage.objects) == 1
    assert (
        client.get(f"/documents/{document_id}", headers=auth(owner_only_token)).status_code == 403
    )
    cross = client.get(f"/documents/{document_id}", headers=auth(outsider_token))
    missing = client.get(f"/documents/{uuid4()}", headers=auth(outsider_token))
    assert (
        (cross.status_code, cross.json())
        == (missing.status_code, missing.json())
        == (
            404,
            {"detail": "resource not found"},
        )
    )
    assert client.get(f"/documents/{document_id}").status_code == 401
    assert editor["id"] != viewer["id"]
    with Session(engine) as session:
        denial = session.scalars(
            select(SecurityAuditEvent).where(
                SecurityAuditEvent.actor_user_id == UUID(viewer["id"]),
                SecurityAuditEvent.action == SecurityAction.AUTHORIZATION_DENIED,
            )
        ).first()
        assert denial is not None and denial.outcome == AuditOutcome.DENIED
        assert "filename" not in denial.metadata_json


def test_authorization_boundary_precedes_body_validation_and_shared_routes_enforce_roles(
    intake_context: tuple[TestClient, Engine, MemoryStorage],
) -> None:
    client, _, storage = intake_context
    _, editor_token, project_id = setup_project(client)
    uploaded = upload_document(client, editor_token, project_id).json()
    document_id = uploaded["document"]["id"]
    version_id = uploaded["version"]["id"]
    job_id = uploaded["ingestion_job"]["id"]
    organization_id = uploaded["document"]["organization_id"]

    viewer = register(client, "matrix-viewer@example.com")
    viewer_token = login(client, viewer["email"])
    assert (
        client.post(
            f"/organizations/{organization_id}/members",
            headers=auth(editor_token),
            json={"user_id": viewer["id"], "role": "member"},
        ).status_code
        == 201
    )
    assert (
        client.post(
            f"/projects/{project_id}/members",
            headers=auth(editor_token),
            json={"user_id": viewer["id"], "role": "viewer"},
        ).status_code
        == 201
    )

    read_routes = (
        f"/projects/{project_id}/documents",
        f"/documents/{document_id}",
        f"/documents/{document_id}/versions",
        f"/document-versions/{version_id}",
        f"/ingestion-jobs/{job_id}",
    )
    assert all(
        client.get(route, headers=auth(viewer_token)).status_code == 200 for route in read_routes
    )
    before = len(storage.objects)
    forbidden_upload = upload_document(
        client,
        viewer_token,
        project_id,
        key="unauthorized-invalid-body-01",
        content=b"not even a PDF",
    )
    assert forbidden_upload.status_code == 403
    assert len(storage.objects) == before
    assert (
        client.post(
            f"/documents/{document_id}/versions",
            headers=auth(viewer_token, "viewer-version-01"),
            files={"file": ("x.pdf", io.BytesIO(PDF), "application/pdf")},
        ).status_code
        == 403
    )
    assert (
        client.post(f"/ingestion-jobs/{job_id}/retry", headers=auth(viewer_token)).status_code
        == 403
    )
    assert (
        client.post(f"/ingestion-jobs/{job_id}/cancel", headers=auth(viewer_token)).status_code
        == 403
    )
    assert all(client.get(route).status_code == 401 for route in read_routes)

    assert client.post("/auth/logout", headers=auth(viewer_token)).status_code == 200
    assert all(
        client.get(route, headers=auth(viewer_token)).status_code == 401 for route in read_routes
    )


def test_same_checksum_across_documents_and_missing_object_terminal_failure(
    intake_context: tuple[TestClient, Engine, MemoryStorage],
) -> None:
    client, engine, storage = intake_context
    _, token, project_id = setup_project(client)
    first = upload_document(client, token, project_id, key="logical-document-a").json()
    second = upload_document(
        client, token, project_id, key="logical-document-b", title="Independent identity"
    ).json()
    assert first["document"]["id"] != second["document"]["id"]
    assert first["version"]["checksum_sha256"] == second["version"]["checksum_sha256"]
    assert len(storage.objects) == 2

    job_id = UUID(second["ingestion_job"]["id"])
    second_key = next(key for key in storage.objects if second["version"]["id"] in key)
    del storage.objects[second_key]
    processor = PlaceholderProcessor(create_session_factory(engine), storage)
    with pytest.raises(ObjectStorageError):
        processor.process(job_id)
    processor.fail_dependency(
        job_id, IngestionErrorCategory.TRANSIENT_DEPENDENCY, "STORAGE_RETRY_EXHAUSTED"
    )
    with Session(engine) as session:
        job = session.get(IngestionJob, job_id)
        terminal_audit = session.scalars(
            select(SecurityAuditEvent).where(
                SecurityAuditEvent.resource_id == job_id,
                SecurityAuditEvent.action == SecurityAction.INGESTION_TERMINAL_FAILURE,
            )
        ).one()
        assert job is not None and job.status == ProcessingStatus.FAILED
        assert job.error_code == "STORAGE_RETRY_EXHAUSTED"
        assert terminal_audit.metadata_json == {"error_code": "STORAGE_RETRY_EXHAUSTED"}


def test_cancel_is_idempotent_and_prevents_worker_execution(
    intake_context: tuple[TestClient, Engine, MemoryStorage],
) -> None:
    client, engine, storage = intake_context
    _, token, project_id = setup_project(client)
    uploaded = upload_document(client, token, project_id).json()
    job_id = uploaded["ingestion_job"]["id"]
    first = client.post(f"/ingestion-jobs/{job_id}/cancel", headers=auth(token))
    second = client.post(f"/ingestion-jobs/{job_id}/cancel", headers=auth(token))
    assert first.status_code == second.status_code == 200
    assert (
        PlaceholderProcessor(create_session_factory(engine), storage).process(UUID(job_id))
        == "ignored"
    )
    with Session(engine) as session:
        version = session.get(DocumentVersion, UUID(uploaded["version"]["id"]))
        assert version is not None and version.processing_status == ProcessingStatus.CANCELLED


def test_p06_retrieval_endpoint_authorization_and_isolation_matrix(
    intake_context: tuple[TestClient, Engine, MemoryStorage],
    p02_database_url: str,
) -> None:
    client, engine, storage = intake_context
    editor, editor_token, project_id = setup_project(client)
    fixture = (
        Path(__file__).parents[1] / "fixtures" / "p05" / "native-text-table.pdf"
    ).read_bytes()
    uploaded = upload_document(
        client,
        editor_token,
        project_id,
        content=fixture,
        key="p06-authorization-matrix",
    ).json()
    version_id = uploaded["version"]["id"]
    organization_id = uploaded["document"]["organization_id"]
    settings = Settings(
        _env_file=None,
        environment="test",
        postgres_dsn=p02_database_url,
        auth_signing_secret="integration-test-signing-secret-value",
    )
    factory = create_session_factory(engine)
    extraction = ExtractionProcessor(settings, factory, storage)
    assert extraction.process(UUID(uploaded["ingestion_job"]["id"])) == "ready"
    with Session(engine) as session:
        indexing_run_id = session.scalar(
            select(IndexingRun.id).where(IndexingRun.document_version_id == UUID(version_id))
        )
    assert indexing_run_id is not None
    assert (
        IndexingProcessor(factory, DeterministicEmbeddingProvider()).process(indexing_run_id)
        == "ready"
    )

    tokens: dict[str, str] = {"editor": editor_token}
    for role in ("viewer", "reviewer"):
        user = register(client, f"p06-matrix-{role}@example.com")
        tokens[role] = login(client, user["email"])
        assert (
            client.post(
                f"/organizations/{organization_id}/members",
                headers=auth(editor_token),
                json={"user_id": user["id"], "role": "member"},
            ).status_code
            == 201
        )
        assert (
            client.post(
                f"/projects/{project_id}/members",
                headers=auth(editor_token),
                json={"user_id": user["id"], "role": role},
            ).status_code
            == 201
        )

    owner_only = register(client, "p06-owner-only@example.com")
    owner_only_token = login(client, owner_only["email"])
    assert (
        client.post(
            f"/organizations/{organization_id}/members",
            headers=auth(editor_token),
            json={"user_id": owner_only["id"], "role": "owner"},
        ).status_code
        == 201
    )

    unrelated_project = client.post(
        f"/organizations/{organization_id}/projects",
        headers=auth(editor_token),
        json={"name": "Unrelated", "slug": "p06-unrelated"},
    ).json()
    other = register(client, "p06-other-tenant@example.com")
    other_token = login(client, other["email"])
    other_organization = client.post(
        "/organizations",
        headers=auth(other_token),
        json={"name": "Other P06 Tenant", "slug": "other-p06-tenant"},
    ).json()
    other_project = client.post(
        f"/organizations/{other_organization['id']}/projects",
        headers=auth(other_token),
        json={"name": "Other P06 Project", "slug": "other-p06-project"},
    ).json()
    other_upload = upload_document(
        client, other_token, other_project["id"], key="p06-other-version"
    ).json()

    status_route = f"/document-versions/{version_id}/indexing-status"
    index_route = f"/document-versions/{version_id}/index"
    lexical_route = f"/projects/{project_id}/retrieval/lexical"
    dense_route = f"/projects/{project_id}/retrieval/dense"
    search_route = f"/projects/{project_id}/retrieval/search"
    query = {"query": "42 bar", "top_k": 5}
    for route, method in (
        (status_route, "get"),
        (index_route, "post"),
        (lexical_route, "post"),
        (dense_route, "post"),
    ):
        response = getattr(client, method)(
            route, **({"json": query} if "retrieval" in route else {})
        )
        assert response.status_code == 401

    for role in ("viewer", "reviewer", "editor"):
        headers = auth(tokens[role])
        assert client.get(status_route, headers=headers).status_code == 200
        lexical = client.post(lexical_route, headers=headers, json=query)
        dense = client.post(dense_route, headers=headers, json=query)
        assert lexical.status_code == dense.status_code == 200
        for configuration in ("lexical", "dense", "fused", "fused_reranked"):
            unified = client.post(
                search_route,
                headers=headers,
                json={**query, "configuration": configuration},
            )
            assert unified.status_code == 200
            assert unified.json()["method"] == configuration
        assert all(
            "embedding" not in hit and "vector" not in hit
            for response in (lexical, dense)
            for hit in response.json()["hits"]
        )
        assert "storage_key" not in lexical.text
        assert "organization_id" not in lexical.text
        expected_index_status = 200 if role == "editor" else 403
        assert client.post(index_route, headers=headers).status_code == expected_index_status

    assert client.get(status_route, headers=auth(owner_only_token)).status_code == 403
    assert client.post(lexical_route, headers=auth(owner_only_token), json=query).status_code == 403
    assert (
        client.post(
            search_route,
            headers=auth(owner_only_token),
            json={**query, "configuration": "fused"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/projects/{unrelated_project['id']}/retrieval/lexical",
            headers=auth(tokens["viewer"]),
            json=query,
        ).status_code
        == 404
    )
    assert (
        client.post(
            search_route,
            headers=auth(tokens["viewer"]),
            json={
                **query,
                "configuration": "fused",
                "filters": {"document_version_ids": [other_upload["version"]["id"]]},
            },
        ).status_code
        == 404
    )
    assert (
        client.post(
            f"/projects/{other_project['id']}/retrieval/lexical",
            headers=auth(editor_token),
            json=query,
        ).status_code
        == 404
    )
    assert (
        client.get(
            f"/document-versions/{other_upload['version']['id']}/indexing-status",
            headers=auth(editor_token),
        ).status_code
        == 404
    )
    assert (
        client.post(
            lexical_route,
            headers=auth(tokens["viewer"]),
            json={
                **query,
                "allowed_document_version_ids": [other_upload["version"]["id"]],
            },
        ).status_code
        == 404
    )

    assert client.post("/auth/logout", headers=auth(tokens["viewer"])).status_code == 200
    for route, method in ((status_route, "get"), (lexical_route, "post")):
        response = getattr(client, method)(
            route,
            headers=auth(tokens["viewer"]),
            **({"json": query} if method == "post" else {}),
        )
        assert response.status_code == 401
