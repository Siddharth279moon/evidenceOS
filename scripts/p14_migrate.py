"""One-off staging migration. ECS injects DB secrets; no password is printed."""

from __future__ import annotations

import os
import subprocess
import sys
from urllib.parse import quote

import psycopg
from psycopg import sql


def _required(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise ValueError(f"{name} must be supplied by the task definition")
    return value


def _admin_dsn() -> str:
    host = _required("EVIDENCEOS_DB_HOST")
    database = _required("EVIDENCEOS_DB_NAME")
    username = quote(_required("EVIDENCEOS_ADMIN_USER"), safe="")
    password = quote(_required("EVIDENCEOS_ADMIN_PASSWORD"), safe="")
    sslmode = os.environ.get("EVIDENCEOS_DB_SSLMODE", "require")
    if sslmode not in {"require", "disable"}:
        raise ValueError("invalid database SSL mode")
    if os.environ.get("EVIDENCEOS_ENVIRONMENT") == "staging" and sslmode != "require":
        raise ValueError("staging migrations require database TLS")
    return f"postgresql://{username}:{password}@{host}:5432/{database}?sslmode={sslmode}"


def run() -> None:
    app_user = _required("EVIDENCEOS_DB_USER")
    app_password = _required("EVIDENCEOS_DB_PASSWORD")
    database = _required("EVIDENCEOS_DB_NAME")
    dsn = _admin_dsn()
    with psycopg.connect(dsn, autocommit=True) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_lock(140014)")
        try:
            cursor.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (app_user,))
            if cursor.fetchone() is None:
                cursor.execute(
                    sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                        sql.Identifier(app_user), sql.Literal(app_password)
                    )
                )
            else:
                cursor.execute(
                    sql.SQL("ALTER ROLE {} PASSWORD {}").format(
                        sql.Identifier(app_user), sql.Literal(app_password)
                    )
                )
            cursor.execute(
                sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
                    sql.Identifier(database), sql.Identifier(app_user)
                )
            )
            cursor.execute(
                sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(sql.Identifier(app_user))
            )
            environment = os.environ.copy()
            environment["EVIDENCEOS_POSTGRES_DSN"] = dsn
            for key in ("EVIDENCEOS_DB_HOST", "EVIDENCEOS_DB_USER", "EVIDENCEOS_DB_PASSWORD"):
                environment.pop(key, None)
            subprocess.run(
                [sys.executable, "-m", "alembic", "upgrade", "head"],
                env=environment,
                check=True,
            )
            cursor.execute(
                sql.SQL(
                    "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {}"
                ).format(sql.Identifier(app_user))
            )
            cursor.execute(
                sql.SQL("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {}").format(
                    sql.Identifier(app_user)
                )
            )
            cursor.execute(
                sql.SQL(
                    "ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT "
                    "SELECT, INSERT, UPDATE, DELETE ON TABLES TO {}"
                ).format(sql.Identifier(app_user))
            )
            cursor.execute(
                sql.SQL(
                    "ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT "
                    "USAGE, SELECT ON SEQUENCES TO {}"
                ).format(sql.Identifier(app_user))
            )
            print("migration reached Alembic head; application grants applied")
        finally:
            cursor.execute("SELECT pg_advisory_unlock(140014)")


if __name__ == "__main__":
    try:
        run()
    except (ValueError, psycopg.Error, subprocess.CalledProcessError):
        print(
            "migration failed; deployment must remain at the previous task definition",
            file=sys.stderr,
        )
        raise SystemExit(1) from None
