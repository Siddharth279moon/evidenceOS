"""Bounded broker publication and safe terminal indexing state."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import Engine, select, update

from evidenceos.domain.enums import IndexingStatus
from evidenceos.indexing.embeddings import DeterministicEmbeddingProvider
from evidenceos.indexing.outbox import IndexingOutboxRelay
from evidenceos.indexing.service import IndexingProcessor
from evidenceos.persistence.models import IndexingOutbox, IndexingRun
from evidenceos.persistence.session import create_session_factory, unit_of_work

from .test_p06_retrieval import ControlledPublisher, seed

pytestmark = pytest.mark.integration


def test_indexing_broker_outage_has_bounded_terminal_state(p02_engine: Engine) -> None:
    factory = create_session_factory(p02_engine)
    _, _, _, run = seed(factory, uuid4().hex)
    with unit_of_work(factory) as session:
        session.execute(
            update(IndexingOutbox)
            .where(IndexingOutbox.indexing_run_id != run.id)
            .values(terminal_at=datetime.now(UTC))
        )
    relay = IndexingOutboxRelay(factory, ControlledPublisher(True), max_attempts=2)
    for attempt in (1, 2):
        with unit_of_work(factory) as session:
            row = session.scalar(
                select(IndexingOutbox).where(IndexingOutbox.indexing_run_id == run.id)
            )
            assert row is not None
            row.available_at = datetime.now(UTC) - timedelta(seconds=1)
        assert relay.dispatch() == 0
        with factory() as session:
            row = session.scalar(
                select(IndexingOutbox).where(IndexingOutbox.indexing_run_id == run.id)
            )
            assert row is not None and row.dispatch_attempts == attempt
    with factory() as session:
        row = session.scalar(select(IndexingOutbox).where(IndexingOutbox.indexing_run_id == run.id))
        persisted = session.get(IndexingRun, run.id)
        assert row is not None and row.terminal_at is not None
        assert persisted is not None and persisted.status == IndexingStatus.FAILED
        assert persisted.error_code == "BROKER_PUBLICATION_EXHAUSTED"
    assert IndexingOutboxRelay(factory, ControlledPublisher(False)).dispatch() == 0
    assert (
        IndexingProcessor(factory, DeterministicEmbeddingProvider()).process(run.id) == "duplicate"
    )
