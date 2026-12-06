from evidenceos.persistence.models import Chunk
from evidenceos.persistence.session import psycopg_url
from evidenceos.persistence.vector import EMBEDDING_DIMENSION


def test_psycopg_url_conversion_is_idempotent() -> None:
    assert psycopg_url("postgresql://user:pass@db/name") == (
        "postgresql+psycopg://user:pass@db/name"
    )
    assert psycopg_url("postgresql+psycopg://user:pass@db/name") == (
        "postgresql+psycopg://user:pass@db/name"
    )


def test_embedding_dimension_has_one_storage_contract() -> None:
    assert EMBEDDING_DIMENSION == 768
    assert Chunk.__table__.c.embedding.type.dim == EMBEDDING_DIMENSION


def test_metadata_contains_all_domain_tables_through_p08() -> None:
    assert len(Chunk.metadata.tables) >= 48
