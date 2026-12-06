from __future__ import annotations

import os
from collections.abc import Iterator
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session

from evidenceos.config import get_settings
from evidenceos.persistence.session import psycopg_url

ADMIN_URL = "postgresql://evidenceos:evidenceos_dev_only@localhost:5432/postgres"


def create_test_database() -> tuple[str, str]:
    database_name = f"evidenceos_p02_{uuid4().hex}"
    admin = create_engine(psycopg_url(ADMIN_URL), isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.execute(text(f'CREATE DATABASE "{database_name}"'))
    admin.dispose()
    return database_name, ADMIN_URL.rsplit("/", 1)[0] + f"/{database_name}"


def drop_test_database(database_name: str) -> None:
    admin = create_engine(psycopg_url(ADMIN_URL), isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.execute(
            text(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                "WHERE datname = :database_name AND pid <> pg_backend_pid()"
            ),
            {"database_name": database_name},
        )
        connection.execute(text(f'DROP DATABASE IF EXISTS "{database_name}"'))
    admin.dispose()


def migrate(database_url: str, revision: str) -> None:
    previous = os.environ.get("EVIDENCEOS_POSTGRES_DSN")
    os.environ["EVIDENCEOS_POSTGRES_DSN"] = database_url
    get_settings.cache_clear()
    try:
        if revision == "head":
            command.upgrade(Config("alembic.ini"), revision)
        else:
            command.downgrade(Config("alembic.ini"), revision)
    finally:
        if previous is None:
            os.environ.pop("EVIDENCEOS_POSTGRES_DSN", None)
        else:
            os.environ["EVIDENCEOS_POSTGRES_DSN"] = previous
        get_settings.cache_clear()


@pytest.fixture(scope="session")
def p02_database_url() -> Iterator[str]:
    database_name, database_url = create_test_database()
    migrate(database_url, "head")
    try:
        yield database_url
    finally:
        drop_test_database(database_name)


@pytest.fixture(scope="session")
def p02_engine(p02_database_url: str) -> Iterator[Engine]:
    engine = create_engine(psycopg_url(p02_database_url))
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture
def db_session(p02_engine: Engine) -> Iterator[Session]:
    connection = p02_engine.connect()
    transaction = connection.begin()
    session = Session(bind=connection, expire_on_commit=False)
    try:
        yield session
    finally:
        session.close()
        if transaction.is_active:
            transaction.rollback()
        connection.close()
