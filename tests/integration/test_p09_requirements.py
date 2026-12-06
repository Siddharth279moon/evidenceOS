from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import Engine, create_engine, inspect, select, text

from evidenceos.domain.enums import (
    DocumentRole,
    OrganizationRole,
    ProcessingStatus,
    ProjectRole,
    ReviewAction,
)
from evidenceos.persistence.models import (
    Document,
    DocumentVersion,
    ExtractionBlock,
    ExtractionRun,
    OrganizationMembership,
    Page,
    ProjectMembership,
    RequirementEvidence,
    ReviewEvent,
    User,
)
from evidenceos.persistence.session import create_session_factory
from evidenceos.requirements.service import (
    RequirementService,
    RequirementSubmission,
    ReviewConflict,
    ReviewSubmission,
)
from evidenceos.security.context import AuthenticatedPrincipal
from evidenceos.security.errors import PermissionDenied, ResourceNotFound

from .conftest import create_test_database, drop_test_database, migrate
from .test_persistence import seed_tenant

pytestmark = pytest.mark.integration


def principal(user: User) -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal(
        user.id, uuid4(), user.email, user.display_name, datetime.now(UTC)
    )


def test_pdf_docx_extraction_review_replay_export_and_tenant_isolation(p02_engine: Engine) -> None:
    factory = create_session_factory(p02_engine)
    with factory.begin() as session:
        editor, organization, project = seed_tenant(session, uuid4().hex)
        reviewer = User(email=f"reviewer-{uuid4().hex}@example.test", display_name="Reviewer")
        viewer = User(email=f"viewer-{uuid4().hex}@example.test", display_name="Viewer")
        session.add_all([reviewer, viewer])
        session.flush()
        for user, role in ((reviewer, ProjectRole.REVIEWER), (viewer, ProjectRole.VIEWER)):
            session.add(
                OrganizationMembership(
                    organization_id=organization.id,
                    user_id=user.id,
                    role=OrganizationRole.MEMBER,
                )
            )
            session.add(
                ProjectMembership(
                    organization_id=organization.id,
                    project_id=project.id,
                    user_id=user.id,
                    role=role,
                )
            )
        document = Document(
            organization_id=organization.id,
            project_id=project.id,
            title="Synthetic specification",
            role=DocumentRole.PROJECT_SPECIFICATION,
        )
        session.add(document)
        session.flush()
        pdf = DocumentVersion(
            organization_id=organization.id,
            project_id=project.id,
            document_id=document.id,
            version_number=1,
            filename="synthetic.pdf",
            media_type="application/pdf",
            storage_key=f"synthetic/{uuid4()}",
            checksum_sha256="a" * 64,
            byte_size=100,
            processing_status=ProcessingStatus.READY,
        )
        docx = DocumentVersion(
            organization_id=organization.id,
            project_id=project.id,
            document_id=document.id,
            version_number=2,
            filename="synthetic.docx",
            media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            storage_key=f"synthetic/{uuid4()}",
            checksum_sha256="b" * 64,
            byte_size=100,
            processing_status=ProcessingStatus.READY,
        )
        session.add_all([pdf, docx])
        session.flush()
        runs = []
        for version in (pdf, docx):
            run = ExtractionRun(
                organization_id=organization.id,
                project_id=project.id,
                document_version_id=version.id,
                status=ProcessingStatus.READY,
                active=True,
                parser_name="synthetic",
                parser_version="1",
                configuration_fingerprint="c" * 64,
                source_checksum_sha256=version.checksum_sha256,
                started_at=datetime.now(UTC),
                completed_at=datetime.now(UTC),
            )
            session.add(run)
            session.flush()
            runs.append(run)
        page = Page(
            organization_id=organization.id,
            project_id=project.id,
            document_version_id=pdf.id,
            extraction_run_id=runs[0].id,
            page_number=1,
            text="Pump pressure must be 10 bar.",
        )
        block = ExtractionBlock(
            organization_id=organization.id,
            project_id=project.id,
            document_version_id=docx.id,
            extraction_run_id=runs[1].id,
            structural_path="body/p[1]",
            source_locator="body/p[1]",
            block_order=1,
            block_kind="paragraph",
            text="Pump pressure shall be 12 bar.",
            original_text="Pump pressure shall be 12 bar.",
            extraction_method="native",
            parser_version="1",
            quality_state="high",
            section_path_json=[],
        )
        session.add_all([page, block])
    service = RequirementService(factory)
    editor_principal, reviewer_principal, viewer_principal = (
        principal(editor),
        principal(reviewer),
        principal(viewer),
    )
    assert service.set_aliases(
        editor_principal, project.id, {"PUMP PRESSURE": "Pump pressure"}
    ) == {"pump pressure": "Pump pressure"}
    first = service.extract(editor_principal, project.id, pdf.id)
    second = service.extract(editor_principal, project.id, docx.id)
    assert len(first) == len(second) == 1
    assert first[0].page_id == page.id and first[0].extraction_block_id is None
    assert second[0].page_id is None and second[0].structural_path == "body/p[1]"
    assert not first[0].source_current and second[0].source_current
    assert first[0].normalized_value == "1000000"
    assert second[0].normalized_value == "1200000"
    assert service.extract(editor_principal, project.id, pdf.id)[0].id == first[0].id
    assert (
        service.reconciliation(editor_principal, project.id, "Unknown term")["state"]
        == "not_specified"
    )
    assert (
        service.reconciliation(editor_principal, project.id, "Pump pressure")["state"] == "conflict"
    )
    with pytest.raises(ReviewConflict, match="frozen"):
        service.set_aliases(editor_principal, project.id, {"pump pressure": "Other term"})
    with pytest.raises(ResourceNotFound):
        service.create(
            editor_principal,
            project.id,
            RequirementSubmission(
                document_version_id=docx.id,
                page_id=page.id,
                requirement_key="wrong-version",
                canonical_name="Pump pressure",
                raw_text=page.text,
                subject="Pump pressure",
                raw_value="10",
                raw_unit="bar",
                modality="must",
                quote=page.text,
                char_start=0,
                char_end=len(page.text),
            ),
        )
    with factory() as session:
        spans = session.scalars(
            select(RequirementEvidence).where(
                RequirementEvidence.requirement_id.in_([first[0].id, second[0].id])
            )
        ).all()
        assert len(spans) == 2
        assert {span.quote for span in spans} == {
            "Pump pressure must be 10 bar.",
            "Pump pressure shall be 12 bar.",
        }
    edited = service.review(
        reviewer_principal,
        first[0].id,
        ReviewSubmission(
            action=ReviewAction.EDIT,
            reason="verified correction",
            canonical_name="Pump pressure",
            value="11",
            unit="bar",
        ),
    )
    approved = service.review(
        reviewer_principal,
        first[0].id,
        ReviewSubmission(
            action=ReviewAction.APPROVE,
            expected_previous_event_id=edited.last_event_id,
        ),
    )
    assert approved.review_state == "approved" and approved.effective_value == "11"
    assert service.get(reviewer_principal, first[0].id).effective_value == "11"
    with pytest.raises(ReviewConflict, match="concurrent review"):
        service.review(
            reviewer_principal,
            first[0].id,
            ReviewSubmission(
                action=ReviewAction.REJECT,
                reason="stale",
                expected_previous_event_id=edited.last_event_id,
            ),
        )
    with pytest.raises(PermissionDenied):
        service.review(viewer_principal, first[0].id, ReviewSubmission(action=ReviewAction.APPROVE))
    with pytest.raises(PermissionDenied):
        service.create(
            viewer_principal,
            project.id,
            RequirementSubmission(
                document_version_id=pdf.id,
                page_id=page.id,
                requirement_key="viewer",
                canonical_name="Pump pressure",
                raw_text=page.text,
                subject="Pump pressure",
                raw_value="10",
                raw_unit="bar",
                modality="must",
                quote=page.text,
                char_start=0,
                char_end=len(page.text),
            ),
        )
    with factory() as session:
        event = session.scalar(select(ReviewEvent).where(ReviewEvent.requirement_id == first[0].id))
        assert event is not None
        with pytest.raises(Exception, match="review events are append-only"):
            session.execute(
                text("UPDATE review_events SET reason='changed' WHERE id=:id"), {"id": event.id}
            )
        session.rollback()
        with pytest.raises(Exception, match="review events are append-only"):
            session.execute(text("DELETE FROM review_events WHERE id=:id"), {"id": event.id})
        session.rollback()
    exported = service.export(editor_principal, project.id, format="json")
    assert '"review_state": "approved"' in exported
    assert '"export_status": "stale"' in exported
    assert '"review_state": "unreviewed"' in exported
    assert '"reconciliation_state": "conflict"' in exported
    assert "review_state" in service.export(editor_principal, project.id, format="csv")
    with factory.begin() as session:
        outsider, _, _ = seed_tenant(session, uuid4().hex)
    with pytest.raises(ResourceNotFound):
        service.get(principal(outsider), first[0].id)


def test_p09_disposable_migration_upgrade_downgrade_reupgrade() -> None:
    name, url = create_test_database()
    try:
        migrate(url, "head")
        engine = create_engine(url.replace("postgresql://", "postgresql+psycopg://", 1))
        inspector = inspect(engine)
        assert "extraction_block_id" in {
            column["name"] for column in inspector.get_columns("requirement_evidence")
        }
        assert "requirement_aliases_json" in {
            column["name"] for column in inspector.get_columns("projects")
        }
        engine.dispose()
        migrate(url, "f84a2d1c907e")
        engine = create_engine(url.replace("postgresql://", "postgresql+psycopg://", 1))
        inspector = inspect(engine)
        assert "extraction_block_id" not in {
            column["name"] for column in inspector.get_columns("requirement_evidence")
        }
        assert "requirement_aliases_json" not in {
            column["name"] for column in inspector.get_columns("projects")
        }
        engine.dispose()
        migrate(url, "head")
        engine = create_engine(url.replace("postgresql://", "postgresql+psycopg://", 1))
        assert "requirement_aliases_json" in {
            column["name"] for column in inspect(engine).get_columns("projects")
        }
        engine.dispose()
    finally:
        drop_test_database(name)
