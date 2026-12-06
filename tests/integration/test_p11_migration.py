"""P11 migration reaches head without SQLAlchemy model drift."""

import os

import pytest
from alembic import command
from alembic.config import Config

from evidenceos.config import get_settings

pytestmark = pytest.mark.integration


def test_head_has_no_model_drift(p02_database_url: str) -> None:
    previous = os.environ.get("EVIDENCEOS_POSTGRES_DSN")
    os.environ["EVIDENCEOS_POSTGRES_DSN"] = p02_database_url
    get_settings.cache_clear()
    try:
        command.check(Config("alembic.ini"))
    finally:
        if previous is None:
            os.environ.pop("EVIDENCEOS_POSTGRES_DSN", None)
        else:
            os.environ["EVIDENCEOS_POSTGRES_DSN"] = previous
        get_settings.cache_clear()
