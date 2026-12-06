"""Disposable P11 deletion, authorization, retry, and derived-layer checks."""

from __future__ import annotations

import io
from collections.abc import Iterator
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from reportlab.pdfgen import canvas
from sqlalchemy import Engine, func, select, text
from sqlalchemy.orm import Session

from evidenceos.answering.schemas import QuestionSubmission
from evidenceos.api.app import create_app
from evidenceos.config import Settings
from evidenceos.domain.enums import ConflictType, MessageRole
from evidenceos.extraction.service import ExtractionProcessor
from evidenceos.indexing.embeddings import DeterministicEmbeddingProvider
from evidenceos.indexing.service import IndexingProcessor
from evidenceos.intake.services import IntakeService
from evidenceos.intake.storage import ObjectStorageError
from evidenceos.persistence.models import (
    Answer,
    Chunk,
    Citation,
    DeletionTask,
    DocumentVersion,
    ExtractionBlock,
    ExtractionRun,
    IndexingOutbox,
    IndexingRun,
    IngestionJob,
    IngestionOutbox,
    Message,
    Page,
    Requirement,
    RequirementConflict,
    RequirementEvidence,
    RetrievalHit,
    RetrievalRun,
    SecurityAuditEvent,
)
from evidenceos.persistence.session import create_session_factory
from evidenceos.reranking.provider import DeterministicReranker
from evidenceos.security.deletion import REDACTED_ANSWER, DeletionService
from evidenceos.security.errors import ResourceNotFound

from .test_intake_api import MemoryStorage, auth, login, register, setup_project
from .test_p08_answering import _service as seeded_answer_service

pytestmark = pytest.mark.integration


class DeletableStorage(MemoryStorage):
    fail_deletes = False

    def delete(self, key: str) -> None:
        if self.fail_deletes:
            raise ObjectStorageError("controlled storage outage")
        with self.lock:
            self.objects.pop(key, None)


@pytest.fixture
def deletion_context(
    p02_engine: Engine, p02_database_url: str
) -> Iterator[tuple[TestClient, Engine, DeletableStorage, Settings]]:
    with p02_engine.begin() as connection:
        connection.execute(text("TRUNCATE users, organizations CASCADE"))
        connection.execute(text("TRUNCATE deletion_tasks"))
    storage = DeletableStorage()
    settings = Settings(
        _env_file=None,
        environment="test",
        postgres_dsn=p02_database_url,
        auth_signing_secret="integration-test-signing-secret-value",
        deletion_cleanup_max_attempts=2,
        retrieval_query_max_chars=64,
        retrieval_top_k_max=5,
    )
    app = create_app(
        settings=settings,
        session_factory=create_session_factory(p02_engine),
        object_storage=storage,
        embedding_provider=DeterministicEmbeddingProvider(),
        reranker=DeterministicReranker(),
    )
    with TestClient(app) as client:
        yield client, p02_engine, storage, settings
    with p02_engine.begin() as connection:
        connection.execute(text("TRUNCATE users, organizations CASCADE"))
        connection.execute(text("TRUNCATE deletion_tasks"))


def synthetic_pdf() -> bytes:
    buffer = io.BytesIO()
    document = canvas.Canvas(buffer)
    document.drawString(72, 720, "Pump pressure must be 10 bar.")
    document.drawString(72, 690, "Pump pressure shall be 12 bar.")
    document.showPage()
    document.save()
    return buffer.getvalue()


def upload(client: TestClient, token: str, project_id: str, key: str) -> dict[str, object]:
    response = client.post(
        f"/projects/{project_id}/documents",
        headers=auth(token, key),
        data={"title": "Synthetic disposal test", "role": "project_specification"},
        files={"file": ("synthetic.pdf", synthetic_pdf(), "application/pdf")},
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_p13_review_history_is_removed_only_by_authorized_deletion(
    deletion_context: tuple[TestClient, Engine, DeletableStorage, Settings],
) -> None:
    client, engine, storage, settings = deletion_context
    _, owner_token, project_id = setup_project(client)
    first = upload(client, owner_token, project_id, "p13-review-first")
    organization_id = first["document"]["organization_id"]
    reviewer = register(client, "p13-delete-reviewer@example.com")
    reviewer_token = login(client, reviewer["email"])
    assert (
        client.post(
            f"/organizations/{organization_id}/members",
            headers=auth(owner_token),
            json={"user_id": reviewer["id"], "role": "member"},
        ).status_code
        == 201
    )
    assert (
        client.post(
            f"/projects/{project_id}/members",
            headers=auth(owner_token),
            json={"user_id": reviewer["id"], "role": "reviewer"},
        ).status_code
        == 201
    )
    factory = create_session_factory(engine)

    def review_version(item: dict[str, object]) -> str:
        version_id = str(item["version"]["id"])
        job_id = UUID(str(item["ingestion_job"]["id"]))
        assert ExtractionProcessor(settings, factory, storage).process(job_id) == "ready"
        extracted = client.post(
            f"/projects/{project_id}/document-versions/{version_id}/requirements/extract",
            headers=auth(owner_token),
        )
        assert extracted.status_code == 200 and extracted.json()
        requirement_id = extracted.json()[0]["id"]
        reviewed = client.post(
            f"/requirements/{requirement_id}/reviews",
            headers=auth(reviewer_token),
            json={"action": "approve", "expected_previous_event_id": None},
        )
        assert reviewed.status_code == 200
        history = client.get(
            f"/requirements/{requirement_id}/reviews", headers=auth(reviewer_token)
        )
        assert history.status_code == 200 and len(history.json()) == 1
        return version_id

    first_version_id = review_version(first)
    deleted_version = client.delete(
        f"/document-versions/{first_version_id}", headers=auth(owner_token)
    )
    assert deleted_version.status_code == 202, deleted_version.text
    second = upload(client, owner_token, project_id, "p13-review-second")
    review_version(second)
    deleted_project = client.delete(f"/projects/{project_id}", headers=auth(owner_token))
    assert deleted_project.status_code == 202, deleted_project.text
    assert client.get(f"/projects/{project_id}", headers=auth(owner_token)).status_code == 404


def test_version_and_project_deletion_propagate_and_retry(
    deletion_context: tuple[TestClient, Engine, DeletableStorage, Settings],
    caplog: pytest.LogCaptureFixture,
) -> None:
    client, engine, storage, settings = deletion_context
    _, owner_token, project_id = setup_project(client)
    first = upload(client, owner_token, project_id, "p11-first-upload")
    version_id = first["version"]["id"]
    job_id = first["ingestion_job"]["id"]
    object_key = next(iter(storage.objects))
    factory = create_session_factory(engine)
    assert ExtractionProcessor(settings, factory, storage).process(UUID(job_id)) == "ready"
    with Session(engine) as session:
        run_id = session.scalar(
            select(IndexingRun.id).where(IndexingRun.document_version_id == UUID(version_id))
        )
    assert run_id is not None
    assert IndexingProcessor(factory, DeterministicEmbeddingProvider()).process(run_id) == "ready"
    extracted = client.post(
        f"/projects/{project_id}/document-versions/{version_id}/requirements/extract",
        headers=auth(owner_token),
    )
    assert extracted.status_code == 200, extracted.text
    assert len(extracted.json()) == 2
    pair = sorted(UUID(item["id"]) for item in extracted.json())
    with factory.begin() as session:
        session.add(
            RequirementConflict(
                organization_id=UUID(first["document"]["organization_id"]),
                project_id=UUID(project_id),
                left_requirement_id=pair[0],
                right_requirement_id=pair[1],
                conflict_type=ConflictType.VALUE,
                explanation="synthetic conflicting values",
            )
        )
    with Session(engine) as session:
        assert session.scalar(
            select(func.count())
            .select_from(Page)
            .where(Page.document_version_id == UUID(version_id))
        )
        assert session.scalar(
            select(func.count())
            .select_from(Chunk)
            .where(Chunk.document_version_id == UUID(version_id))
        )
        assert session.scalar(
            select(func.count())
            .select_from(Requirement)
            .where(Requirement.document_version_id == UUID(version_id))
        )
        assert session.scalar(select(func.count()).select_from(RequirementConflict)) == 1
    second = upload(client, owner_token, project_id, "p11-second-upload")
    second_key = next(key for key in storage.objects if key != object_key)

    intruder = register(client, "p11-intruder@example.com")
    intruder_token = login(client, intruder["email"])
    document_id = first["document"]["id"]
    requirement_id = extracted.json()[0]["id"]
    probes = [
        client.get(f"/documents/{document_id}", headers=auth(intruder_token)),
        client.get(f"/document-versions/{version_id}", headers=auth(intruder_token)),
        client.get(f"/document-versions/{version_id}/pages", headers=auth(intruder_token)),
        client.get(f"/requirements/{requirement_id}", headers=auth(intruder_token)),
        client.get(
            f"/projects/{project_id}/requirements/export?format=json", headers=auth(intruder_token)
        ),
        client.get(f"/citations/{uuid4()}/context", headers=auth(intruder_token)),
        client.post(
            f"/projects/{project_id}/retrieval/lexical",
            headers=auth(intruder_token),
            json={"query": "pump pressure", "top_k": 5},
        ),
        client.post(
            f"/projects/{project_id}/retrieval/dense",
            headers=auth(intruder_token),
            json={"query": "pump pressure", "top_k": 5},
        ),
        client.post(
            f"/projects/{project_id}/retrieval/search",
            headers=auth(intruder_token),
            json={
                "query": "pump pressure",
                "top_k": 5,
                "configuration": "lexical",
                "filters": {"document_version_ids": [version_id]},
            },
        ),
        client.delete(f"/document-versions/{version_id}", headers=auth(intruder_token)),
        client.delete(f"/projects/{project_id}", headers=auth(intruder_token)),
    ]
    missing = client.get(f"/documents/{uuid4()}", headers=auth(intruder_token))
    assert all(item.status_code == missing.status_code == 404 for item in probes), [
        (i, item.status_code, item.text[:120])
        for i, item in enumerate(probes)
        if item.status_code != 404
    ]
    assert all(item.json() == missing.json() for item in probes)
    assert all("Pump pressure must" not in item.text for item in probes)
    oversized_query = client.post(
        f"/projects/{project_id}/retrieval/lexical",
        headers=auth(owner_token),
        json={"query": "s" * 65, "top_k": 5},
    )
    oversized_top_k = client.post(
        f"/projects/{project_id}/retrieval/lexical",
        headers=auth(owner_token),
        json={"query": "pump pressure", "top_k": 6},
    )
    assert oversized_query.status_code == oversized_top_k.status_code == 422
    assert "s" * 65 not in oversized_query.text
    viewer = register(client, "p11-viewer@example.com")
    viewer_token = login(client, viewer["email"])
    org_id = first["document"]["organization_id"]
    assert (
        client.post(
            f"/organizations/{org_id}/members",
            headers=auth(owner_token),
            json={"user_id": viewer["id"], "role": "member"},
        ).status_code
        == 201
    )
    assert (
        client.post(
            f"/projects/{project_id}/members",
            headers=auth(owner_token),
            json={"user_id": viewer["id"], "role": "viewer"},
        ).status_code
        == 201
    )
    assert (
        client.delete(f"/document-versions/{version_id}", headers=auth(viewer_token)).status_code
        == 403
    )
    assert client.delete(f"/projects/{project_id}", headers=auth(viewer_token)).status_code == 403

    storage.fail_deletes = True
    removed = client.delete(f"/document-versions/{version_id}", headers=auth(owner_token))
    assert removed.status_code == 202, removed.text
    task_id = removed.json()["task_id"]
    assert removed.json()["status"] == "pending"
    assert object_key not in removed.text
    assert "Pump pressure must" not in removed.text
    assert object_key in storage.objects
    assert (
        client.get(f"/document-versions/{version_id}", headers=auth(owner_token)).status_code == 404
    )
    assert (
        client.get(
            f"/document-versions/{second['version']['id']}", headers=auth(owner_token)
        ).status_code
        == 200
    )
    after_search = client.post(
        f"/projects/{project_id}/retrieval/lexical",
        headers=auth(owner_token),
        json={"query": "pump pressure", "top_k": 5},
    )
    assert after_search.status_code in {200, 409}
    assert "Pump pressure must" not in after_search.text
    assert (
        client.get(f"/requirements/{requirement_id}", headers=auth(owner_token)).status_code == 404
    )
    assert (
        client.get(f"/document-versions/{version_id}/pages", headers=auth(owner_token)).status_code
        == 404
    )
    assert client.get(f"/deletion-tasks/{task_id}", headers=auth(intruder_token)).status_code == 404
    with Session(engine) as session:
        assert session.get(DocumentVersion, UUID(version_id)) is None
        assert session.get(IndexingRun, run_id) is None
        assert session.get(IngestionJob, UUID(job_id)) is None
        for model in (
            Page,
            ExtractionBlock,
            ExtractionRun,
            Chunk,
            Requirement,
            RequirementEvidence,
        ):
            assert (
                session.scalar(
                    select(func.count())
                    .select_from(model)
                    .where(model.document_version_id == UUID(version_id))
                )
                == 0
            )
        assert session.scalar(select(func.count()).select_from(RetrievalHit)) == 0
        assert session.scalar(select(func.count()).select_from(RequirementConflict)) == 0
        assert session.scalar(select(func.count()).select_from(IndexingOutbox)) == 0
        assert session.scalar(select(func.count()).select_from(IngestionOutbox)) == 1
    exhausted = client.post(f"/deletion-tasks/{task_id}/retry", headers=auth(owner_token))
    assert exhausted.status_code == 200 and exhausted.json()["status"] == "failed"
    storage.fail_deletes = False
    retry = client.post(f"/deletion-tasks/{task_id}/retry", headers=auth(owner_token))
    assert retry.status_code == 200 and retry.json()["status"] == "completed"
    assert object_key not in storage.objects
    assert (
        client.post(f"/deletion-tasks/{task_id}/retry", headers=auth(owner_token)).json()["status"]
        == "completed"
    )
    assert ExtractionProcessor(settings, factory, storage).process(UUID(job_id)) == "ignored"
    assert IndexingProcessor(factory, DeterministicEmbeddingProvider()).process(run_id) == "ignored"

    deleted_project = client.delete(f"/projects/{project_id}", headers=auth(owner_token))
    assert deleted_project.status_code == 202, deleted_project.text
    assert deleted_project.json()["status"] == "completed"
    assert second_key not in storage.objects
    assert client.get(f"/projects/{project_id}", headers=auth(owner_token)).status_code == 404
    assert (
        client.get(
            f"/document-versions/{second['version']['id']}", headers=auth(owner_token)
        ).status_code
        == 404
    )
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(DeletionTask)) == 2
        deletion_audits = session.scalars(
            select(SecurityAuditEvent).where(
                SecurityAuditEvent.action.in_(("delete_document_version", "delete_project"))
            )
        ).all()
        assert len(deletion_audits) == 2
        assert all("Pump pressure" not in str(item.metadata_json) for item in deletion_audits)
    assert "Pump pressure must" not in caplog.text
    assert object_key not in caplog.text


def test_deleting_cited_version_invalidates_answer_and_citation_context(
    p02_engine: Engine,
) -> None:
    answering, factory, _, principal, project = seeded_answer_service(p02_engine)
    conversation = answering.create_conversation(principal, project.id, "P11 synthetic", "p11")
    response = answering.submit(
        principal,
        conversation.id,
        QuestionSubmission(question="What is the maximum pressure?"),
        "p11-citation-key",
        "p11",
    )
    assert response.citations
    citation_id = response.citations[0].citation_id
    with factory() as session:
        version_id = session.scalar(
            select(Citation.document_version_id).where(Citation.id == citation_id)
        )
    assert version_id is not None
    storage = DeletableStorage()
    settings = Settings(_env_file=None, environment="test")
    deletion = DeletionService(
        settings, factory, storage, IntakeService(settings, factory, storage)
    )
    task = deletion.delete_version(principal, version_id, request_id="p11-delete-cited")
    assert task.status == "completed"
    with pytest.raises(ResourceNotFound):
        answering.get_answer(principal, response.answer_id, "p11-after-delete")
    with pytest.raises(ResourceNotFound):
        answering.citation_context(principal, citation_id, "p11-after-delete")
    with factory() as session:
        assert session.get(Answer, response.answer_id) is None
        assert session.get(Citation, citation_id) is None
        assert (
            session.scalar(
                select(func.count())
                .select_from(RetrievalRun)
                .where(RetrievalRun.project_id == project.id)
            )
            == 0
        )
        assistant = session.scalar(
            select(Message).where(Message.id == response.assistant_message_id)
        )
        assert assistant is not None and assistant.role == MessageRole.ASSISTANT
        assert assistant.content == REDACTED_ANSWER
