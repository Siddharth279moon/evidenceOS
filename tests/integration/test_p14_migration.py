from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql

pytestmark = pytest.mark.integration
ROOT = Path(__file__).resolve().parents[2]
ADMIN_DSN = "postgresql://evidenceos:evidenceos_dev_only@127.0.0.1:5432/postgres"


def test_one_off_migration_on_disposable_postgres_database() -> None:
    suffix = uuid4().hex[:10]
    database = f"evidenceos_p14_{suffix}"
    app_user = f"p14_app_{suffix}"
    password = "synthetic p14 application password"
    with psycopg.connect(ADMIN_DSN, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database)))
        try:
            env = os.environ.copy()
            env.update(
                {
                    "EVIDENCEOS_ENVIRONMENT": "development",
                    "EVIDENCEOS_DB_HOST": "127.0.0.1",
                    "EVIDENCEOS_DB_NAME": database,
                    "EVIDENCEOS_DB_USER": app_user,
                    "EVIDENCEOS_DB_PASSWORD": password,
                    "EVIDENCEOS_ADMIN_USER": "evidenceos",
                    "EVIDENCEOS_ADMIN_PASSWORD": "evidenceos_dev_only",
                    "EVIDENCEOS_DB_SSLMODE": "disable",
                }
            )
            result = subprocess.run(
                [sys.executable, "scripts/p14_migrate.py"],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                timeout=300,
                check=False,
            )
            assert result.returncode == 0, result.stderr
            assert "evidenceos_dev_only" not in result.stdout + result.stderr
            app_dsn = f"postgresql://{app_user}:{password}@127.0.0.1:5432/{database}"
            with psycopg.connect(app_dsn) as app:
                revision = app.execute("SELECT version_num FROM alembic_version").fetchone()
                assert revision is not None
                assert revision[0] == "a8d1c62f39e4"
                assert app.execute("SELECT count(*) FROM organizations").fetchone() is not None
        finally:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(database)))
            admin.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(app_user)))
