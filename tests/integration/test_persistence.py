from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, create_engine, inspect, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from evidenceos.domain.enums import (
    AnswerState,
    ConfidenceState,
    ConflictType,
    DocumentRole,
    EmbeddingStatus,
    EvaluationSplit,
    ExtractionMethod,
    IndexingStatus,
    MessageRole,
    OrganizationRole,
    ProcessingStatus,
    ProjectRole,
    QueryIntent,
    RequirementModality,
    RetrievalMethod,
    ReviewAction,
    RunStatus,
)
from evidenceos.domain.errors import InvalidTransitionError
from evidenceos.persistence.models import (
    Answer,
    Chunk,
    Citation,
    Conversation,
    Document,
    DocumentVersion,
    EvaluationCase,
    EvaluationDataset,
    EvaluationRun,
    ExtractionRun,
    IndexingRun,
    IngestionJob,
    Message,
    Organization,
    OrganizationMembership,
    Page,
    Project,
    ProjectMembership,
    Requirement,
    RequirementConflict,
    RequirementEvidence,
    RetrievalHit,
    RetrievalRun,
    ReviewEvent,
    User,
)
from evidenceos.persistence.repositories import (
    DocumentRepository,
    EvaluationRunRepository,
    IngestionRepository,
)
from evidenceos.persistence.session import create_session_factory, unit_of_work

from .conftest import create_test_database, drop_test_database, migrate

pytestmark = pytest.mark.integration

EXPECTED_TABLES = {
    "users",
    "organizations",
    "organization_memberships",
    "projects",
    "project_memberships",
    "documents",
    "document_versions",
    "pages",
    "chunks",
    "ingestion_jobs",
    "requirements",
    "requirement_evidence",
    "requirement_conflicts",
    "review_events",
    "conversations",
    "messages",
    "retrieval_runs",
    "retrieval_hits",
    "answers",
    "citations",
    "evaluation_datasets",
    "evaluation_cases",
    "evaluation_runs",
    "evaluation_results",
}

P03_TABLES = {
    "password_credentials",
    "authentication_sessions",
    "security_audit_events",
}

P04_TABLES = {"upload_requests", "ingestion_outbox"}

P08_TABLES = {
    "answer_requests",
    "query_plans",
    "query_subqueries",
    "evidence_packages",
    "evidence_package_items",
    "model_invocations",
    "answer_claims",
    "claim_citations",
    "answer_validation_results",
}


def seed_tenant(session: Session, suffix: str = "one") -> tuple[User, Organization, Project]:
    user = User(email=f"{suffix}@example.test", display_name=suffix)
    organization = Organization(name=f"Organization {suffix}", slug=f"org-{suffix}")
    session.add_all([user, organization])
    session.flush()
    session.add(
        OrganizationMembership(
            organization_id=organization.id,
            user_id=user.id,
            role=OrganizationRole.OWNER,
        )
    )
    project = Project(organization_id=organization.id, name=f"Project {suffix}", slug=suffix)
    session.add(project)
    session.flush()
    session.add(
        ProjectMembership(
            organization_id=organization.id,
            project_id=project.id,
            user_id=user.id,
            role=ProjectRole.EDITOR,
        )
    )
    session.flush()
    return user, organization, project


def seed_document(session: Session) -> tuple[Organization, Project, Document, DocumentVersion]:
    _, organization, project = seed_tenant(session)
    document = Document(
        organization_id=organization.id,
        project_id=project.id,
        title="Specification",
        role=DocumentRole.PROJECT_SPECIFICATION,
    )
    session.add(document)
    session.flush()
    version = DocumentVersion(
        organization_id=organization.id,
        project_id=project.id,
        document_id=document.id,
        version_number=1,
        filename="spec.pdf",
        media_type="application/pdf",
        storage_key=f"documents/{uuid4()}",
        checksum_sha256="a" * 64,
        byte_size=123,
        processing_status=ProcessingStatus.PENDING,
    )
    session.add(version)
    session.flush()
    return organization, project, document, version


def seed_requirement(session: Session, key: str = "REQ-1") -> tuple[Requirement, Page, Chunk]:
    organization, project, _, version = seed_document(session)
    page = Page(
        organization_id=organization.id,
        project_id=project.id,
        document_version_id=version.id,
        page_number=1,
    )
    session.add(page)
    session.flush()
    extraction, indexing = seed_index_context(session, version)
    page.extraction_run_id = extraction.id
    chunk = Chunk(
        organization_id=organization.id,
        project_id=project.id,
        document_version_id=version.id,
        extraction_run_id=extraction.id,
        indexing_run_id=indexing.id,
        page_id=page.id,
        page_number=1,
        chunk_index=0,
        evidence_text="The system must work.",
        embedding_text="The system must work.",
        evidence_token_count=4,
        context_token_count=0,
        total_token_count=4,
        character_count=21,
        content_sha256="b" * 64,
        chunker_version="1.0.0",
        configuration_fingerprint="c" * 64,
        embedding_status=EmbeddingStatus.PENDING,
        extraction_method="native",
        quality_state="high",
    )
    requirement = Requirement(
        organization_id=organization.id,
        project_id=project.id,
        document_version_id=version.id,
        requirement_key=key,
        canonical_name="System operation",
        raw_text="The system must work.",
        statement="The system must work.",
        modality=RequirementModality.MUST,
        document_role=DocumentRole.PROJECT_SPECIFICATION,
        extraction_method=ExtractionMethod.HUMAN,
        confidence=ConfidenceState.HIGH,
    )
    session.add_all([chunk, requirement])
    session.flush()
    return requirement, page, chunk


def seed_index_context(
    session: Session, version: DocumentVersion
) -> tuple[ExtractionRun, IndexingRun]:
    extraction = ExtractionRun(
        organization_id=version.organization_id,
        project_id=version.project_id,
        document_version_id=version.id,
        status=ProcessingStatus.READY,
        active=True,
        parser_name="test",
        parser_version="1",
        configuration_fingerprint="d" * 64,
        source_checksum_sha256=version.checksum_sha256,
        canonical_hash="e" * 64,
        started_at=datetime.now(UTC),
        completed_at=datetime.now(UTC),
    )
    session.add(extraction)
    session.flush()
    indexing = IndexingRun(
        organization_id=version.organization_id,
        project_id=version.project_id,
        document_version_id=version.id,
        extraction_run_id=extraction.id,
        status=IndexingStatus.READY,
        active=True,
        chunker_name="test",
        chunker_version="1.0.0",
        chunker_configuration={},
        chunker_configuration_fingerprint="f" * 64,
        embedding_provider="test",
        embedding_model="test",
        embedding_revision="1",
        embedding_dimension=768,
        embedding_configuration_fingerprint="a" * 64,
        lexical_configuration={},
        index_configuration={},
        completed_at=datetime.now(UTC),
    )
    session.add(indexing)
    session.flush()
    return extraction, indexing


def test_clean_upgrade_downgrade_upgrade_cycle() -> None:
    database_name, database_url = create_test_database()
    try:
        migrate(database_url, "head")
        engine = create_engine(database_url.replace("postgresql://", "postgresql+psycopg://", 1))
        assert set(inspect(engine).get_table_names()) >= EXPECTED_TABLES
        engine.dispose()
        migrate(database_url, "0001_repository_foundation")
        engine = create_engine(database_url.replace("postgresql://", "postgresql+psycopg://", 1))
        assert not (EXPECTED_TABLES & set(inspect(engine).get_table_names()))
        engine.dispose()
        migrate(database_url, "head")
        engine = create_engine(database_url.replace("postgresql://", "postgresql+psycopg://", 1))
        assert set(inspect(engine).get_table_names()) >= EXPECTED_TABLES
        engine.dispose()
    finally:
        drop_test_database(database_name)


def test_p03_migration_downgrades_to_p02_and_reupgrades() -> None:
    database_name, database_url = create_test_database()
    try:
        migrate(database_url, "head")
        engine = create_engine(database_url.replace("postgresql://", "postgresql+psycopg://", 1))
        assert set(inspect(engine).get_table_names()) >= P03_TABLES
        inspector = inspect(engine)
        assert {
            "ix_authentication_sessions_active",
            "ix_authentication_sessions_expires_at",
            "ix_authentication_sessions_user_id",
        } <= {item["name"] for item in inspector.get_indexes("authentication_sessions")}
        assert {
            "ix_security_audit_events_actor_created_at",
            "ix_security_audit_events_organization_created_at",
            "ix_security_audit_events_request_id",
        } <= {item["name"] for item in inspector.get_indexes("security_audit_events")}
        assert "uq_users_email_ci" in {item["name"] for item in inspector.get_indexes("users")}
        assert {
            "ck_authentication_sessions_expiration_after_creation",
            "ck_authentication_sessions_revocation_fields_consistent",
        } <= {item["name"] for item in inspector.get_check_constraints("authentication_sessions")}
        assert inspector.get_foreign_keys("password_credentials")[0]["referred_table"] == "users"
        with engine.connect() as connection:
            assert (
                connection.scalar(
                    text(
                        "SELECT 1 FROM pg_trigger WHERE tgname = "
                        "'trg_security_audit_events_append_only'"
                    )
                )
                == 1
            )
        engine.dispose()

        migrate(database_url, "d02bfae6ca68")
        engine = create_engine(database_url.replace("postgresql://", "postgresql+psycopg://", 1))
        assert not (P03_TABLES & set(inspect(engine).get_table_names()))
        engine.dispose()

        migrate(database_url, "head")
        engine = create_engine(database_url.replace("postgresql://", "postgresql+psycopg://", 1))
        assert set(inspect(engine).get_table_names()) >= P03_TABLES
        engine.dispose()
    finally:
        drop_test_database(database_name)


def test_p04_migration_downgrades_to_p03_and_reupgrades() -> None:
    database_name, database_url = create_test_database()
    try:
        migrate(database_url, "head")
        engine = create_engine(database_url.replace("postgresql://", "postgresql+psycopg://", 1))
        inspector = inspect(engine)
        assert set(inspector.get_table_names()) >= P04_TABLES
        assert "uq_document_versions_document_id_checksum_sha256" in {
            item["name"] for item in inspector.get_unique_constraints("document_versions")
        }
        assert "uq_ingestion_jobs_document_version_id" in {
            item["name"] for item in inspector.get_unique_constraints("ingestion_jobs")
        }
        assert {
            "ck_ingestion_jobs_attempts_within_limit",
            "ck_ingestion_jobs_cancellation_consistent",
            "ck_ingestion_jobs_error_code_required",
            "ck_ingestion_jobs_max_attempts_positive",
            "ck_ingestion_jobs_state_timestamps_consistent",
        } <= {item["name"] for item in inspector.get_check_constraints("ingestion_jobs")}
        engine.dispose()

        migrate(database_url, "c1b69960af52")
        engine = create_engine(database_url.replace("postgresql://", "postgresql+psycopg://", 1))
        assert not (P04_TABLES & set(inspect(engine).get_table_names()))
        assert set(inspect(engine).get_table_names()) >= P03_TABLES
        engine.dispose()

        migrate(database_url, "head")
        engine = create_engine(database_url.replace("postgresql://", "postgresql+psycopg://", 1))
        assert set(inspect(engine).get_table_names()) >= P04_TABLES
        engine.dispose()
    finally:
        drop_test_database(database_name)


def test_p08_migration_downgrades_to_p07_and_reupgrades() -> None:
    database_name, database_url = create_test_database()
    try:
        migrate(database_url, "head")
        engine = create_engine(database_url.replace("postgresql://", "postgresql+psycopg://", 1))
        inspector = inspect(engine)
        assert set(inspector.get_table_names()) >= P08_TABLES
        assert "uq_answer_request_idempotency_scope" in {
            item["name"] for item in inspector.get_unique_constraints("answer_requests")
        }
        assert "query_subquery_id" in {
            item["name"] for item in inspector.get_columns("retrieval_runs")
        }
        assert {"prompt_version", "schema_version", "answer_request_id"} <= {
            item["name"] for item in inspector.get_columns("answers")
        }
        engine.dispose()

        migrate(database_url, "b71f8c24a903")
        engine = create_engine(database_url.replace("postgresql://", "postgresql+psycopg://", 1))
        inspector = inspect(engine)
        assert not (P08_TABLES & set(inspector.get_table_names()))
        assert "query_subquery_id" not in {
            item["name"] for item in inspector.get_columns("retrieval_runs")
        }
        assert "prompt_version" not in {item["name"] for item in inspector.get_columns("answers")}
        engine.dispose()

        migrate(database_url, "head")
        engine = create_engine(database_url.replace("postgresql://", "postgresql+psycopg://", 1))
        assert set(inspect(engine).get_table_names()) >= P08_TABLES
        engine.dispose()
    finally:
        drop_test_database(database_name)


def test_schema_has_pgvector_dimension_and_access_indexes(p02_engine: Engine) -> None:
    inspector = inspect(p02_engine)
    with p02_engine.connect() as connection:
        assert connection.scalar(text("SELECT extversion FROM pg_extension WHERE extname='vector'"))
        vector_type = connection.scalar(
            text(
                "SELECT format_type(a.atttypid, a.atttypmod) FROM pg_attribute a "
                "JOIN pg_class c ON c.oid = a.attrelid "
                "WHERE c.relname='chunks' AND a.attname='embedding'"
            )
        )
    assert vector_type == "vector(768)"
    chunk_indexes = {index["name"] for index in inspector.get_indexes("chunks")}
    assert {"ix_chunks_embedding_hnsw", "ix_chunks_project_id_document_version_id"} <= chunk_indexes
    assert "ix_documents_project_id_role" in {
        index["name"] for index in inspector.get_indexes("documents")
    }
    assert "ix_ingestion_jobs_project_id_status_created_at" in {
        index["name"] for index in inspector.get_indexes("ingestion_jobs")
    }
    assert "ix_retrieval_runs_project_id_created_at" in {
        index["name"] for index in inspector.get_indexes("retrieval_runs")
    }


def test_every_project_scoped_table_carries_tenant_keys(p02_engine: Engine) -> None:
    inspector = inspect(p02_engine)
    project_scoped = EXPECTED_TABLES - {
        "users",
        "organizations",
        "organization_memberships",
        "projects",
    }
    for table_name in project_scoped:
        columns = {column["name"] for column in inspector.get_columns(table_name)}
        assert {"organization_id", "project_id"} <= columns, table_name


def test_native_uuid_and_utc_timestamps(db_session: Session) -> None:
    user = User(email="utc@example.test", display_name="UTC")
    db_session.add(user)
    db_session.flush()
    db_session.refresh(user)
    assert isinstance(user.id, UUID)
    assert user.created_at.tzinfo is not None
    utc_offset = user.created_at.astimezone(UTC).utcoffset()
    assert utc_offset is not None and utc_offset.total_seconds() == 0


def test_duplicate_membership_and_orphan_are_rejected(db_session: Session) -> None:
    user, organization, _ = seed_tenant(db_session)
    db_session.add(
        OrganizationMembership(
            organization_id=organization.id,
            user_id=user.id,
            role=OrganizationRole.MEMBER,
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_orphaned_page_is_rejected(db_session: Session) -> None:
    _, organization, project = seed_tenant(db_session)
    db_session.add(
        Page(
            organization_id=organization.id,
            project_id=project.id,
            document_version_id=uuid4(),
            page_number=1,
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_duplicate_project_membership_is_rejected(db_session: Session) -> None:
    user, organization, project = seed_tenant(db_session)
    db_session.add(
        ProjectMembership(
            organization_id=organization.id,
            project_id=project.id,
            user_id=user.id,
            role=ProjectRole.VIEWER,
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_duplicate_document_version_is_rejected(db_session: Session) -> None:
    organization, project, document, _ = seed_document(db_session)
    db_session.add(
        DocumentVersion(
            organization_id=organization.id,
            project_id=project.id,
            document_id=document.id,
            version_number=1,
            filename="duplicate.pdf",
            media_type="application/pdf",
            storage_key=f"duplicate/{uuid4()}",
            checksum_sha256="c" * 64,
            byte_size=1,
            processing_status=ProcessingStatus.PENDING,
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_duplicate_page_number_is_rejected(db_session: Session) -> None:
    organization, project, _, version = seed_document(db_session)
    for _ in range(2):
        db_session.add(
            Page(
                organization_id=organization.id,
                project_id=project.id,
                document_version_id=version.id,
                page_number=1,
            )
        )
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_invalid_numeric_and_enum_values_are_rejected(db_session: Session) -> None:
    organization, project, _, version = seed_document(db_session)
    with pytest.raises(IntegrityError):
        db_session.execute(
            text(
                "INSERT INTO ingestion_jobs (organization_id, project_id, document_version_id, "
                "status, attempt_count) VALUES (:organization_id, :project_id, :version_id, "
                "'queued', -1)"
            ),
            {
                "organization_id": organization.id,
                "project_id": project.id,
                "version_id": version.id,
            },
        )


def test_invalid_native_enum_value_is_rejected(db_session: Session) -> None:
    organization, project, _, version = seed_document(db_session)
    with pytest.raises(DBAPIError):
        db_session.execute(
            text(
                "INSERT INTO ingestion_jobs (organization_id, project_id, document_version_id, "
                "status, attempt_count) VALUES (:organization_id, :project_id, :version_id, "
                "'not_a_status', 0)"
            ),
            {
                "organization_id": organization.id,
                "project_id": project.id,
                "version_id": version.id,
            },
        )


def test_invalid_retrieval_rank_is_rejected(db_session: Session) -> None:
    requirement, _, chunk = seed_requirement(db_session)
    run = RetrievalRun(
        organization_id=requirement.organization_id,
        project_id=requirement.project_id,
        query_text="What must work?",
        intent=QueryIntent.DIRECT_FACT,
        method=RetrievalMethod.HYBRID,
        configuration={"version": 1},
        status=RunStatus.QUEUED,
    )
    db_session.add(run)
    db_session.flush()
    db_session.add(
        RetrievalHit(
            organization_id=run.organization_id,
            project_id=run.project_id,
            retrieval_run_id=run.id,
            chunk_id=chunk.id,
            rank=0,
            score=0.5,
            method=RetrievalMethod.HYBRID,
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_invalid_evidence_span_is_rejected(db_session: Session) -> None:
    requirement, page, chunk = seed_requirement(db_session)
    db_session.add(
        RequirementEvidence(
            organization_id=requirement.organization_id,
            project_id=requirement.project_id,
            requirement_id=requirement.id,
            document_version_id=page.document_version_id,
            page_id=page.id,
            chunk_id=chunk.id,
            quote="invalid",
            char_start=10,
            char_end=5,
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_conflict_cannot_reference_same_requirement(db_session: Session) -> None:
    requirement, _, _ = seed_requirement(db_session)
    db_session.add(
        RequirementConflict(
            organization_id=requirement.organization_id,
            project_id=requirement.project_id,
            left_requirement_id=requirement.id,
            right_requirement_id=requirement.id,
            conflict_type=ConflictType.VALUE,
            explanation="Impossible self conflict",
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_duplicate_evaluation_dataset_versions_are_rejected(db_session: Session) -> None:
    _, organization, project = seed_tenant(db_session)
    first = EvaluationDataset(
        organization_id=organization.id,
        project_id=project.id,
        name="grounding",
        version=1,
    )
    db_session.add(first)
    db_session.flush()
    db_session.add(
        EvaluationDataset(
            organization_id=organization.id,
            project_id=project.id,
            name="grounding",
            version=1,
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_duplicate_evaluation_case_keys_are_rejected(db_session: Session) -> None:
    _, organization, project = seed_tenant(db_session)
    dataset = EvaluationDataset(
        organization_id=organization.id,
        project_id=project.id,
        name="grounding",
        version=1,
    )
    db_session.add(dataset)
    db_session.flush()
    for _ in range(2):
        db_session.add(
            EvaluationCase(
                organization_id=organization.id,
                project_id=project.id,
                dataset_id=dataset.id,
                case_key="case-001",
                split=EvaluationSplit.DEVELOPMENT,
                query_text="Question",
                expected={"answer": "Expected"},
            )
        )
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_composite_foreign_keys_reject_cross_tenant_ownership(db_session: Session) -> None:
    _, organization_one, _ = seed_tenant(db_session, "one")
    _, _, project_two = seed_tenant(db_session, "two")
    db_session.add(
        Document(
            organization_id=organization_one.id,
            project_id=project_two.id,
            title="Cross tenant",
            role=DocumentRole.OTHER,
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_project_membership_rejects_wrong_organization(db_session: Session) -> None:
    user_one, organization_one, _ = seed_tenant(db_session, "one")
    _, _, project_two = seed_tenant(db_session, "two")
    db_session.add(
        ProjectMembership(
            organization_id=organization_one.id,
            project_id=project_two.id,
            user_id=user_one.id,
            role=ProjectRole.VIEWER,
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_evidence_cannot_cross_tenants(db_session: Session) -> None:
    requirement, page, chunk = seed_requirement(db_session)
    _, organization_two, project_two = seed_tenant(db_session, "two")
    db_session.add(
        RequirementEvidence(
            organization_id=organization_two.id,
            project_id=project_two.id,
            requirement_id=requirement.id,
            document_version_id=page.document_version_id,
            page_id=page.id,
            chunk_id=chunk.id,
            quote="must work",
            char_start=11,
            char_end=20,
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_evaluation_case_cannot_cross_tenants(db_session: Session) -> None:
    _, organization_one, project_one = seed_tenant(db_session, "one")
    _, organization_two, project_two = seed_tenant(db_session, "two")
    dataset = EvaluationDataset(
        organization_id=organization_one.id,
        project_id=project_one.id,
        name="tenant test",
        version=1,
    )
    db_session.add(dataset)
    db_session.flush()
    db_session.add(
        EvaluationCase(
            organization_id=organization_two.id,
            project_id=project_two.id,
            dataset_id=dataset.id,
            case_key="cross-tenant",
            split=EvaluationSplit.HELD_OUT,
            query_text="Question",
            expected={},
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_citation_cannot_reference_another_tenant_chunk(db_session: Session) -> None:
    user, organization, project = seed_tenant(db_session, "answer")
    conversation = Conversation(
        organization_id=organization.id,
        project_id=project.id,
        created_by_user_id=user.id,
    )
    db_session.add(conversation)
    db_session.flush()
    message = Message(
        organization_id=organization.id,
        project_id=project.id,
        conversation_id=conversation.id,
        role=MessageRole.ASSISTANT,
        content="Answer",
    )
    db_session.add(message)
    db_session.flush()
    answer = Answer(
        organization_id=organization.id,
        project_id=project.id,
        message_id=message.id,
        state=AnswerState.SUCCESS,
        content="Grounded answer",
    )
    db_session.add(answer)
    db_session.flush()
    _, foreign_page, foreign_chunk = seed_requirement(db_session, "REQ-foreign")
    db_session.add(
        Citation(
            organization_id=organization.id,
            project_id=project.id,
            answer_id=answer.id,
            document_version_id=foreign_page.document_version_id,
            page_id=foreign_page.id,
            chunk_id=foreign_chunk.id,
            ordinal=1,
            quote="foreign",
            char_start=0,
            char_end=7,
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_document_version_identity_is_database_immutable(db_session: Session) -> None:
    _, _, _, version = seed_document(db_session)
    with pytest.raises(DBAPIError, match="document version identity is immutable"):
        db_session.execute(
            text("UPDATE document_versions SET filename='changed.pdf' WHERE id=:id"),
            {"id": version.id},
        )


def test_document_version_status_transition_is_enforced_in_database(db_session: Session) -> None:
    _, _, _, version = seed_document(db_session)
    with pytest.raises(DBAPIError, match="invalid document version status transition"):
        db_session.execute(
            text("UPDATE document_versions SET processing_status='ready' WHERE id=:id"),
            {"id": version.id},
        )


def test_repository_scopes_reads_and_validates_transitions(db_session: Session) -> None:
    organization, project, _, version = seed_document(db_session)
    repository = DocumentRepository(db_session)
    assert (
        repository.get_version(version.id, organization_id=organization.id, project_id=project.id)
        == version
    )
    assert (
        repository.get_version(version.id, organization_id=uuid4(), project_id=project.id) is None
    )
    assert (
        repository.get_version(uuid4(), organization_id=organization.id, project_id=project.id)
        is None
    )
    repository.transition_version(version, ProcessingStatus.QUEUED)
    assert version.processing_status is ProcessingStatus.QUEUED
    with pytest.raises(InvalidTransitionError):
        repository.transition_version(version, ProcessingStatus.READY)


def test_ingestion_and_evaluation_repository_lifecycles(db_session: Session) -> None:
    organization, project, _, version = seed_document(db_session)
    ingestion = IngestionJob(
        organization_id=organization.id,
        project_id=project.id,
        document_version_id=version.id,
        status=ProcessingStatus.QUEUED,
    )
    ingestion_repository = IngestionRepository(db_session)
    ingestion_repository.add_job(ingestion)
    ingestion_repository.transition(ingestion, ProcessingStatus.RUNNING)
    assert ingestion.attempt_count == 1 and ingestion.started_at is not None
    with pytest.raises(InvalidTransitionError):
        ingestion_repository.transition(ingestion, ProcessingStatus.QUEUED)

    dataset = EvaluationDataset(
        organization_id=organization.id,
        project_id=project.id,
        name="repository",
        version=1,
    )
    db_session.add(dataset)
    db_session.flush()
    evaluation = EvaluationRun(
        organization_id=organization.id,
        project_id=project.id,
        dataset_id=dataset.id,
        status=RunStatus.QUEUED,
        configuration={"version": 1},
    )
    evaluation_repository = EvaluationRunRepository(db_session)
    evaluation_repository.add_run(evaluation)
    evaluation_repository.transition(evaluation, RunStatus.RUNNING)
    evaluation_repository.transition(evaluation, RunStatus.COMPLETED)
    assert evaluation.started_at is not None and evaluation.completed_at is not None


def test_repository_flush_does_not_commit(p02_engine: Engine) -> None:
    session = Session(p02_engine)
    repository = DocumentRepository(session)
    _, organization, project = seed_tenant(session, uuid4().hex)
    document = repository.add(
        Document(
            organization_id=organization.id,
            project_id=project.id,
            title="Uncommitted",
            role=DocumentRole.OTHER,
        )
    )
    with Session(p02_engine) as observer:
        assert observer.scalar(select(Document).where(Document.id == document.id)) is None
    session.rollback()
    session.close()


def test_transaction_rollback_removes_flushed_entities(p02_engine: Engine) -> None:
    user_id: UUID
    with Session(p02_engine) as session:
        user = User(email=f"rollback-{uuid4()}@example.test", display_name="Rollback")
        session.add(user)
        session.flush()
        user_id = user.id
        session.rollback()
    with Session(p02_engine) as observer:
        assert observer.get(User, user_id) is None


def test_failed_multi_record_operation_rolls_back_atomically(p02_engine: Engine) -> None:
    email = f"atomic-{uuid4()}@example.test"
    with Session(p02_engine) as session:
        user = User(email=email, display_name="Atomic")
        organization = Organization(name="Atomic", slug=f"atomic-{uuid4()}")
        session.add_all([user, organization])
        session.flush()
        session.add_all(
            [
                OrganizationMembership(
                    organization_id=organization.id,
                    user_id=user.id,
                    role=OrganizationRole.OWNER,
                ),
                OrganizationMembership(
                    organization_id=organization.id,
                    user_id=user.id,
                    role=OrganizationRole.MEMBER,
                ),
            ]
        )
        with pytest.raises(IntegrityError):
            session.flush()
        session.rollback()
    with Session(p02_engine) as observer:
        assert observer.scalar(select(User).where(User.email == email)) is None


def test_unit_of_work_rolls_back_on_exception(p02_engine: Engine) -> None:
    email = f"uow-{uuid4()}@example.test"
    factory = create_session_factory(p02_engine)
    with (
        pytest.raises(RuntimeError, match="force rollback"),
        unit_of_work(factory) as session,
    ):
        session.add(User(email=email, display_name="Unit of work"))
        session.flush()
        raise RuntimeError("force rollback")
    with Session(p02_engine) as observer:
        assert observer.scalar(select(User).where(User.email == email)) is None


def test_cascade_removes_document_descendants(db_session: Session) -> None:
    _, _, document, version = seed_document(db_session)
    page = Page(
        organization_id=version.organization_id,
        project_id=version.project_id,
        document_version_id=version.id,
        page_number=1,
    )
    db_session.add(page)
    db_session.flush()
    extraction, indexing = seed_index_context(db_session, version)
    page.extraction_run_id = extraction.id
    chunk = Chunk(
        organization_id=version.organization_id,
        project_id=version.project_id,
        document_version_id=version.id,
        extraction_run_id=extraction.id,
        indexing_run_id=indexing.id,
        page_id=page.id,
        page_number=1,
        chunk_index=0,
        evidence_text="Requirement text",
        embedding_text="Requirement text",
        evidence_token_count=2,
        context_token_count=0,
        total_token_count=2,
        character_count=16,
        content_sha256="b" * 64,
        chunker_version="1.0.0",
        configuration_fingerprint="c" * 64,
        embedding_status=EmbeddingStatus.PENDING,
        extraction_method="native",
        quality_state="high",
    )
    db_session.add(chunk)
    db_session.flush()
    version_id = version.id
    page_id = page.id
    chunk_id = chunk.id
    db_session.delete(document)
    db_session.flush()
    db_session.expire_all()
    assert db_session.get(DocumentVersion, version_id) is None
    assert db_session.get(Page, page_id) is None
    assert db_session.get(Chunk, chunk_id) is None


def test_review_events_are_append_only(db_session: Session) -> None:
    user, _, project = seed_tenant(db_session)
    organization, _, version = seed_document_with_existing_project(db_session, project)
    requirement = Requirement(
        organization_id=organization.id,
        project_id=project.id,
        document_version_id=version.id,
        requirement_key="REQ-1",
        canonical_name="System operation",
        raw_text="The system must work.",
        statement="The system must work.",
        modality=RequirementModality.MUST,
        document_role=DocumentRole.OTHER,
        extraction_method=ExtractionMethod.HUMAN,
        confidence=ConfidenceState.HIGH,
    )
    db_session.add(requirement)
    db_session.flush()
    event = ReviewEvent(
        organization_id=organization.id,
        project_id=project.id,
        requirement_id=requirement.id,
        actor_user_id=user.id,
        action=ReviewAction.APPROVE,
        after_state={"review_state": "approved"},
    )
    db_session.add(event)
    db_session.flush()
    with pytest.raises(DBAPIError, match="review events are append-only"):
        db_session.execute(text("DELETE FROM review_events WHERE id=:id"), {"id": event.id})


def test_retrieval_inputs_are_database_immutable(db_session: Session) -> None:
    _, organization, project = seed_tenant(db_session)
    run = RetrievalRun(
        organization_id=organization.id,
        project_id=project.id,
        query_text="Original query",
        intent=QueryIntent.DIRECT_FACT,
        method=RetrievalMethod.HYBRID,
        configuration={"version": 1},
        status=RunStatus.QUEUED,
    )
    db_session.add(run)
    db_session.flush()
    with pytest.raises(DBAPIError, match="retrieval run inputs are immutable"):
        db_session.execute(
            text("UPDATE retrieval_runs SET query_text='changed' WHERE id=:id"), {"id": run.id}
        )


def test_evaluation_inputs_are_database_immutable(db_session: Session) -> None:
    _, organization, project = seed_tenant(db_session)
    dataset = EvaluationDataset(
        organization_id=organization.id,
        project_id=project.id,
        name="immutable",
        version=1,
    )
    db_session.add(dataset)
    db_session.flush()
    with pytest.raises(DBAPIError, match="evaluation_datasets rows are immutable"):
        db_session.execute(
            text("UPDATE evaluation_datasets SET name='changed' WHERE id=:id"),
            {"id": dataset.id},
        )


def seed_document_with_existing_project(
    session: Session, project: Project
) -> tuple[Organization, Document, DocumentVersion]:
    organization = session.get(Organization, project.organization_id)
    assert organization is not None
    document = Document(
        organization_id=organization.id,
        project_id=project.id,
        title="Review document",
        role=DocumentRole.OTHER,
    )
    session.add(document)
    session.flush()
    version = DocumentVersion(
        organization_id=organization.id,
        project_id=project.id,
        document_id=document.id,
        version_number=1,
        filename="review.pdf",
        media_type="application/pdf",
        storage_key=f"review/{uuid4()}",
        checksum_sha256="b" * 64,
        byte_size=10,
        processing_status=ProcessingStatus.PENDING,
    )
    session.add(version)
    session.flush()
    return organization, document, version
