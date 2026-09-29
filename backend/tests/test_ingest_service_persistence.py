"""Regression: POST /ingest/alerts must persist the Celery task id and status.

accept_alert() used to flush the "queued" status and celery_task_id but never
commit them, so RawEvent rows stayed at status="received" with a NULL
celery_task_id — the queued pipeline could not be traced back from the
database, and the replay/DLQ tooling that keys off status never saw them.
"""

from unittest.mock import AsyncMock, MagicMock, patch
from uuid import UUID, uuid4

import pytest
from kombu.exceptions import OperationalError

from app.ingest.service import IngestService

TENANT_ID = UUID("11111111-1111-1111-1111-111111111111")
RAW_EVENT_ID = uuid4()


def _make_db():
    """AsyncSession stand-in that captures the RawEvent passed to add()."""
    db = AsyncMock()
    db.flush = AsyncMock()
    db.commit = AsyncMock()
    captured: dict = {}

    def _add(obj):
        # SQLAlchemy applies the uuid4 primary-key default only on INSERT, and
        # nothing is really inserted here, so assign it explicitly.
        obj.id = RAW_EVENT_ID
        captured["raw_event"] = obj

    db.add = MagicMock(side_effect=_add)
    return db, captured


def _make_alert():
    return MagicMock(model_dump=MagicMock(return_value={"title": "suspicious login"}))


def _accept(db):
    service = IngestService(db)
    return service.accept_alert(
        tenant_id=TENANT_ID,
        correlation_id="corr-1",
        payload={"alert": {"title": "suspicious login"}},
        alert=_make_alert(),
        client_ip="203.0.113.7",
    )


@pytest.mark.asyncio
async def test_accept_alert_commits_task_id_and_status():
    db, captured = _make_db()
    task = MagicMock()
    task.id = "task-abc-123"

    with patch("app.ingest.service.dispatch_ingest_pipeline", return_value=task):
        result = await _accept(db)

    raw_event = captured["raw_event"]
    assert raw_event.status == "queued"
    assert raw_event.celery_task_id == "task-abc-123"
    assert result.pipeline_task_id == "task-abc-123"

    # One commit to store the event, a second to persist the task id + status.
    # A bare flush() here is what silently discarded both fields before.
    assert db.commit.await_count == 2, (
        "celery_task_id and status must be committed, not only flushed"
    )


@pytest.mark.asyncio
async def test_accept_alert_marks_failed_when_broker_unreachable():
    db, captured = _make_db()

    with patch(
        "app.ingest.service.dispatch_ingest_pipeline",
        side_effect=OperationalError("redis down"),
    ):
        with pytest.raises(RuntimeError):
            await _accept(db)

    raw_event = captured["raw_event"]
    assert raw_event.status == "failed"
    assert raw_event.celery_task_id is None
    # The row must not be left at "received" with no record of the failure.
    assert db.commit.await_count == 2
