from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from evidenceos.api.app import create_app
from evidenceos.config import Settings
from evidenceos.domain.enums import AuditOutcome, SecurityAction, SessionRevocationReason
from evidenceos.persistence.models import (
    AuthenticationSession,
    PasswordCredential,
    Project,
    ProjectMembership,
    SecurityAuditEvent,
    User,
)
from evidenceos.persistence.security_repositories import SecurityRepository
from evidenceos.persistence.session import create_session_factory
from evidenceos.security.passwords import PasswordService

pytestmark = pytest.mark.integration


class FrozenClock:
    def __init__(self, value: datetime) -> None:
        self.value = value

    def now(self) -> datetime:
        return self.value


@pytest.fixture
def api_context(
    p02_engine: Engine, p02_database_url: str
) -> Iterator[tuple[TestClient, Engine, FrozenClock]]:
    with p02_engine.begin() as connection:
        connection.execute(text("TRUNCATE users, organizations CASCADE"))
    clock = FrozenClock(datetime.now(UTC).replace(microsecond=0))
    settings = Settings(
        _env_file=None,
        environment="test",
        postgres_dsn=p02_database_url,
        auth_signing_secret="integration-test-signing-secret-value",
    )
    application = create_app(
        settings=settings,
        session_factory=create_session_factory(p02_engine),
        clock=clock,
    )
    with TestClient(application) as client:
        yield client, p02_engine, clock
    with p02_engine.begin() as connection:
        connection.execute(text("TRUNCATE users, organizations CASCADE"))


def register(
    client: TestClient, email: str, password: str = "correct horse battery"
) -> dict[str, str]:
    response = client.post(
        "/auth/register",
        json={"email": email, "display_name": email.split("@")[0], "password": password},
    )
    assert response.status_code == 201, response.text
    return response.json()


def login(client: TestClient, email: str, password: str = "correct horse battery") -> str:
    response = client.post("/auth/token", data={"username": email, "password": password})
    assert response.status_code == 200, response.text
    return str(response.json()["access_token"])


def authorization(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", "X-Request-ID": "integration-request"}


def test_registration_login_me_logout_and_generic_failures(
    api_context: tuple[TestClient, Engine, FrozenClock],
) -> None:
    client, engine, _ = api_context
    user = register(client, "  User@Example.COM ")
    duplicate = client.post(
        "/auth/register",
        json={
            "email": "user@example.com",
            "display_name": "duplicate",
            "password": "correct horse battery",
        },
    )
    assert duplicate.status_code == 409
    assert "email" not in duplicate.text.casefold()
    invalid = client.post(
        "/auth/register",
        json={
            "email": "not-an-email",
            "display_name": "Invalid",
            "password": "correct horse battery",
        },
    )
    assert invalid.status_code == 422

    wrong = client.post(
        "/auth/token", data={"username": "user@example.com", "password": "wrong password"}
    )
    unknown = client.post(
        "/auth/token", data={"username": "absent@example.com", "password": "wrong password"}
    )
    assert (wrong.status_code, wrong.json()) == (unknown.status_code, unknown.json())
    assert wrong.status_code == 401

    token = login(client, "USER@example.com")
    me = client.get("/auth/me", headers=authorization(token))
    assert me.status_code == 200
    assert me.json()["id"] == user["id"]
    assert me.json()["email"] == "user@example.com"

    with Session(engine) as session:
        credential = session.get(PasswordCredential, UUID(user["id"]))
        assert credential is not None
        assert credential.password_hash.startswith("$argon2id$")
        assert "correct horse battery" not in credential.password_hash
        assert session.scalar(select(func.count()).select_from(AuthenticationSession)) == 1
        assert (
            session.scalar(
                select(func.count())
                .select_from(SecurityAuditEvent)
                .where(SecurityAuditEvent.reason_code == "invalid_registration_input")
            )
            == 1
        )

    assert client.post("/auth/logout", headers=authorization(token)).status_code == 200
    assert client.get("/auth/me", headers=authorization(token)).status_code == 401


def test_missing_malformed_and_revoked_bearer_tokens_and_independent_sessions(
    api_context: tuple[TestClient, Engine, FrozenClock],
) -> None:
    client, engine, _ = api_context
    user = register(client, "sessions@example.com")
    first = login(client, user["email"])
    second = login(client, user["email"])
    assert first != second
    assert client.get("/auth/me").status_code == 401
    assert client.get("/auth/me", headers={"Authorization": "Basic invalid"}).status_code == 401
    assert client.get("/auth/me", headers=authorization("malformed")).status_code == 401
    assert client.post("/auth/logout", headers=authorization(first)).status_code == 200
    assert client.get("/auth/me", headers=authorization(first)).status_code == 401
    assert client.get("/auth/me", headers=authorization(second)).status_code == 200


def test_unknown_account_executes_dummy_argon2_verification(
    api_context: tuple[TestClient, Engine, FrozenClock], monkeypatch: pytest.MonkeyPatch
) -> None:
    client, engine, _ = api_context
    called: list[str] = []
    original = PasswordService.verify_unknown

    def observed(self: PasswordService, password: str) -> None:
        called.append(password)
        original(self, password)

    monkeypatch.setattr(PasswordService, "verify_unknown", observed)
    response = client.post(
        "/auth/token", data={"username": "missing@example.com", "password": "candidate"}
    )
    assert response.status_code == 401
    assert called == ["candidate"]
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(AuthenticationSession)) == 0


def test_registration_can_be_disabled_and_failure_is_audited(
    p02_engine: Engine, p02_database_url: str
) -> None:
    with p02_engine.begin() as connection:
        connection.execute(text("TRUNCATE users, organizations CASCADE"))
    settings = Settings(
        _env_file=None,
        environment="test",
        postgres_dsn=p02_database_url,
        auth_signing_secret="integration-test-signing-secret-value",
        registration_enabled=False,
    )
    client = TestClient(create_app(settings, session_factory=create_session_factory(p02_engine)))
    response = client.post(
        "/auth/register",
        json={
            "email": "disabled@example.com",
            "display_name": "Disabled",
            "password": "correct horse battery",
        },
    )
    assert response.status_code == 403
    assert response.json() == {"detail": "registration unavailable"}
    with Session(p02_engine) as session:
        event = session.scalars(select(SecurityAuditEvent)).one()
        assert event.reason_code == "registration_disabled"
        assert event.actor_user_id is None


def test_registration_rolls_back_user_and_credential_when_audit_fails(
    api_context: tuple[TestClient, Engine, FrozenClock], monkeypatch: pytest.MonkeyPatch
) -> None:
    client, engine, _ = api_context

    def fail_audit(*args: object, **kwargs: object) -> None:
        del args, kwargs
        raise RuntimeError("simulated registration audit failure")

    monkeypatch.setattr(SecurityRepository, "append_audit", fail_audit)
    with pytest.raises(RuntimeError, match="registration audit"):
        client.post(
            "/auth/register",
            json={
                "email": "rollback-registration@example.com",
                "display_name": "Rollback",
                "password": "correct horse battery",
            },
        )
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(User)) == 0
        assert session.scalar(select(func.count()).select_from(PasswordCredential)) == 0


def test_role_matrix_cross_tenant_hiding_and_immediate_membership_revocation(
    api_context: tuple[TestClient, Engine, FrozenClock],
) -> None:
    client, engine, _ = api_context
    owner = register(client, "owner@example.com")
    member = register(client, "member@example.com")
    outsider = register(client, "outsider@example.com")
    owner_token = login(client, owner["email"])
    member_token = login(client, member["email"])
    outsider_token = login(client, outsider["email"])

    organization_response = client.post(
        "/organizations",
        json={"name": "Tenant A", "slug": "tenant-a"},
        headers=authorization(owner_token),
    )
    assert organization_response.status_code == 201
    organization_id = organization_response.json()["id"]
    assert (
        client.post(
            f"/organizations/{organization_id}/members",
            json={"user_id": member["id"], "role": "member"},
            headers=authorization(owner_token),
        ).status_code
        == 201
    )
    project_response = client.post(
        f"/organizations/{organization_id}/projects",
        json={"name": "Project A", "slug": "project-a"},
        headers=authorization(owner_token),
    )
    assert project_response.status_code == 201
    project_id = project_response.json()["id"]
    other_organization = client.post(
        "/organizations",
        json={"name": "Tenant B", "slug": "tenant-b"},
        headers=authorization(outsider_token),
    ).json()
    other_project = client.post(
        f"/organizations/{other_organization['id']}/projects",
        json={"name": "Project B", "slug": "project-b"},
        headers=authorization(outsider_token),
    ).json()

    assert (
        client.patch(
            f"/organizations/{organization_id}",
            json={"name": "Forbidden"},
            headers=authorization(member_token),
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/organizations/{organization_id}/projects",
            json={"name": "Forbidden", "slug": "forbidden"},
            headers=authorization(member_token),
        ).status_code
        == 403
    )
    assert (
        client.get(
            f"/organizations/{organization_id}", headers=authorization(outsider_token)
        ).status_code
        == 404
    )
    cross_tenant = client.get(f"/projects/{project_id}", headers=authorization(outsider_token))
    nonexistent = client.get(f"/projects/{uuid4()}", headers=authorization(outsider_token))
    assert (
        (cross_tenant.status_code, cross_tenant.json())
        == (
            nonexistent.status_code,
            nonexistent.json(),
        )
        == (404, {"detail": "resource not found"})
    )
    assert (
        client.patch(
            f"/projects/{other_project['id']}",
            json={"name": "Cross-tenant mutation"},
            headers=authorization(owner_token),
        ).status_code
        == 404
    )
    assert (
        client.get(
            f"/organizations/{other_organization['id']}/projects/{project_id}",
            headers=authorization(owner_token),
        ).status_code
        == 404
    )
    assert (
        client.patch(
            f"/organizations/{other_organization['id']}/members/{outsider['id']}",
            json={"role": "member"},
            headers=authorization(owner_token),
        ).status_code
        == 404
    )
    assert (
        client.post(
            f"/projects/{project_id}/members",
            json={"user_id": outsider["id"], "role": "viewer"},
            headers=authorization(owner_token),
        ).status_code
        == 404
    )
    outsider_projects = client.get("/projects", headers=authorization(outsider_token)).json()
    assert [item["id"] for item in outsider_projects] == [other_project["id"]]

    assert (
        client.post(
            f"/projects/{project_id}/members",
            json={"user_id": member["id"], "role": "reviewer"},
            headers=authorization(owner_token),
        ).status_code
        == 201
    )
    assert (
        client.get(f"/projects/{project_id}", headers=authorization(member_token)).status_code
        == 200
    )
    assert (
        client.patch(
            f"/projects/{project_id}",
            json={"name": "Reviewer cannot edit"},
            headers=authorization(member_token),
        ).status_code
        == 403
    )
    assert (
        client.delete(
            f"/projects/{project_id}/members/{member['id']}",
            headers=authorization(owner_token),
        ).status_code
        == 204
    )
    assert (
        client.get(f"/projects/{project_id}", headers=authorization(member_token)).status_code
        == 404
    )
    with Session(engine) as session:
        denied_reasons = set(
            session.scalars(
                select(SecurityAuditEvent.reason_code).where(
                    SecurityAuditEvent.outcome == AuditOutcome.DENIED
                )
            )
        )
        assert {"permission_denied", "resource_not_found_or_cross_tenant"} <= denied_reasons


def test_last_active_owner_invariant_and_atomic_project_creation(
    api_context: tuple[TestClient, Engine, FrozenClock],
) -> None:
    client, engine, _ = api_context
    owner = register(client, "owner@example.com")
    token = login(client, owner["email"])
    organization = client.post(
        "/organizations",
        json={"name": "Tenant", "slug": "tenant"},
        headers=authorization(token),
    ).json()

    demotion = client.patch(
        f"/organizations/{organization['id']}/members/{owner['id']}",
        json={"role": "member"},
        headers=authorization(token),
    )
    assert demotion.status_code == 409

    first = client.post(
        f"/organizations/{organization['id']}/projects",
        json={"name": "One", "slug": "one"},
        headers=authorization(token),
    )
    duplicate = client.post(
        f"/organizations/{organization['id']}/projects",
        json={"name": "Duplicate", "slug": "one"},
        headers=authorization(token),
    )
    assert first.status_code == 201
    assert duplicate.status_code == 409
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(Project)) == 1
        assert session.scalar(select(func.count()).select_from(ProjectMembership)) == 1
        assert (
            session.scalar(
                select(func.count())
                .select_from(SecurityAuditEvent)
                .where(SecurityAuditEvent.reason_code == "created_with_editor_membership")
            )
            == 1
        )


def test_inactive_expired_and_administratively_revoked_sessions_are_rejected(
    api_context: tuple[TestClient, Engine, FrozenClock],
) -> None:
    client, engine, clock = api_context
    user = register(client, "session@example.com")
    inactive_token = login(client, user["email"])
    with Session(engine) as session, session.begin():
        persisted = session.get(User, UUID(user["id"]))
        assert persisted is not None
        persisted.is_active = False
    assert client.get("/auth/me", headers=authorization(inactive_token)).status_code == 401

    with Session(engine) as session, session.begin():
        persisted = session.get(User, UUID(user["id"]))
        assert persisted is not None
        persisted.is_active = True
    revoked_token = login(client, user["email"])
    with Session(engine) as session, session.begin():
        authentication_session = session.scalars(
            select(AuthenticationSession).order_by(AuthenticationSession.created_at.desc())
        ).first()
        assert authentication_session is not None
        authentication_session.revoked_at = clock.now()
        authentication_session.revocation_reason = SessionRevocationReason.ADMINISTRATIVE
    assert client.get("/auth/me", headers=authorization(revoked_token)).status_code == 401

    server_expiring_token = login(client, user["email"])
    server_session_id = UUID(
        jwt.decode(server_expiring_token, options={"verify_signature": False})["sid"]
    )
    with Session(engine) as session, session.begin():
        server_session = session.get(AuthenticationSession, server_session_id)
        assert server_session is not None
        server_session.expires_at = clock.now() + timedelta(seconds=30)
    clock.value += timedelta(seconds=31)
    assert client.get("/auth/me", headers=authorization(server_expiring_token)).status_code == 401

    expiring_token = login(client, user["email"])
    clock.value += timedelta(seconds=906)
    assert client.get("/auth/me", headers=authorization(expiring_token)).status_code == 401


def test_audit_write_failure_rolls_back_project_and_membership(
    api_context: tuple[TestClient, Engine, FrozenClock], monkeypatch: pytest.MonkeyPatch
) -> None:
    client, engine, _ = api_context
    owner = register(client, "rollback@example.com")
    token = login(client, owner["email"])
    organization = client.post(
        "/organizations",
        json={"name": "Rollback Tenant", "slug": "rollback-tenant"},
        headers=authorization(token),
    ).json()

    def fail_audit(*args: object, **kwargs: object) -> None:
        del args, kwargs
        raise RuntimeError("simulated audit storage failure")

    monkeypatch.setattr(SecurityRepository, "append_audit", fail_audit)
    with pytest.raises(RuntimeError, match="simulated audit"):
        client.post(
            f"/organizations/{organization['id']}/projects",
            json={"name": "Must Roll Back", "slug": "must-roll-back"},
            headers=authorization(token),
        )
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(Project)) == 0
        assert session.scalar(select(func.count()).select_from(ProjectMembership)) == 0


def test_security_audit_is_append_only_and_redacted(
    api_context: tuple[TestClient, Engine, FrozenClock], caplog: pytest.LogCaptureFixture
) -> None:
    client, engine, _ = api_context
    register(client, "audit@example.com", "never stored plaintext")
    client.post(
        "/auth/token",
        data={"username": "audit@example.com", "password": "wrong credential"},
        headers={"X-Request-ID": "audit-request"},
    )
    token = login(client, "audit@example.com", "never stored plaintext")
    client.get("/auth/me", headers=authorization(token))
    with Session(engine) as session, session.begin():
        SecurityRepository(session).append_audit(
            action=SecurityAction.LOGIN,
            outcome=AuditOutcome.FAILURE,
            reason_code="allowlist_test",
            request_id="allowlist-request",
            resource_type="authentication_session",
            metadata={"password": "must-not-persist", "target_role": "viewer"},
        )
    with Session(engine) as session:
        events = list(session.scalars(select(SecurityAuditEvent)))
        serialized = " ".join(
            f"{event.reason_code} {event.metadata_json} {event.request_id}" for event in events
        )
        assert "never stored plaintext" not in serialized
        assert "wrong credential" not in serialized
        assert "must-not-persist" not in serialized
        allowlist_event = next(event for event in events if event.reason_code == "allowlist_test")
        assert allowlist_event.metadata_json == {"target_role": "viewer"}
        required_event = next(event for event in events if event.reason_code == "authenticated")
        assert required_event.actor_user_id is not None
        assert required_event.action == SecurityAction.LOGIN
        assert required_event.resource_id is not None
        assert required_event.created_at is not None
        assert required_event.outcome == AuditOutcome.SUCCESS
        event_id = events[0].id

    captured = caplog.text
    for forbidden in (
        "never stored plaintext",
        "wrong credential",
        token,
        "integration-test-signing-secret-value",
        "authorization: bearer",
    ):
        assert forbidden.casefold() not in captured.casefold()

    with pytest.raises(DBAPIError, match="append-only"), engine.begin() as connection:
        connection.execute(
            update(SecurityAuditEvent)
            .where(SecurityAuditEvent.id == event_id)
            .values(reason_code="tampered")
        )
    with pytest.raises(DBAPIError, match="append-only"), engine.begin() as connection:
        connection.execute(
            text("DELETE FROM security_audit_events WHERE id = :event_id"),
            {"event_id": event_id},
        )
