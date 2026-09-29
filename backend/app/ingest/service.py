"""Ingest orchestration — raw event storage and pipeline dispatch."""

from typing import Any
from uuid import UUID, uuid4

from kombu.exceptions import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import bind_context, get_logger
from app.db.models.raw_event import RawEvent
from app.pipelines.ingest_chain import dispatch_ingest_pipeline
from app.schemas.ingest import IngestItemResponse, WebhookAlertIn

logger = get_logger(__name__)


class IngestService:
  def __init__(self, db: AsyncSession) -> None:
    self.db = db

  async def accept_alert(
    self,
    *,
    tenant_id: UUID,
    correlation_id: str,
    payload: dict[str, Any],
    alert: WebhookAlertIn,
    client_ip: str | None = None,
    source_label: str = "webhook",
  ) -> IngestItemResponse:
    bind_context(
      correlation_id=correlation_id,
      tenant_id=str(tenant_id),
    )
    raw_event = RawEvent(
      tenant_id=tenant_id,
      correlation_id=correlation_id,
      source_label=source_label,
      payload={"raw": payload, "parsed": alert.model_dump(mode="json")},
      status="received",
      client_ip=client_ip,
    )
    self.db.add(raw_event)
    await self.db.flush()
    await self.db.commit()

    bind_context(raw_event_id=str(raw_event.id))
    logger.info("raw_event_stored", status="received")

    try:
      task = dispatch_ingest_pipeline(str(raw_event.id), correlation_id)
    except OperationalError as exc:
      # The RawEvent is already durable, so record the failure instead of
      # leaving the row sitting at "received" with no task to trace it to.
      logger.exception("ingest_dispatch_failed", raw_event_id=str(raw_event.id))
      raw_event.status = "failed"
      await self.db.commit()
      raise RuntimeError("Celery broker not reachable") from exc

    raw_event.celery_task_id = task.id
    raw_event.status = "queued"
    # This commit is load-bearing: it previously stopped at flush(), so the
    # task id and "queued" status were never persisted — rows stayed at
    # "received" and the Celery task could not be traced back from the DB.
    await self.db.commit()

    logger.info("ingest_pipeline_queued", celery_task_id=task.id)
    return IngestItemResponse(
      raw_event_id=raw_event.id,
      correlation_id=correlation_id,
      pipeline_task_id=task.id,
      status="accepted",
    )

  @staticmethod
  def new_correlation_id(header_value: str | None = None) -> str:
    return header_value or str(uuid4())
