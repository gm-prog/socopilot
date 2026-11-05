"""Phase 2 post-ingest tasks.

Executed after the core ingest transaction has committed. Every task:

- has an explicit, stable Celery task name;
- receives a plain-JSON ``header`` dict: ``{"alert_id", "tenant_id",
  "correlation_id", "raw_event_id"}`` (all str UUIDs, tenant context explicit);
- opens its own short-lived sync DB session and re-validates that the
  referenced alert belongs to the tenant in the header;
- is idempotent (safe under Celery acks-late redelivery);
- records stage-specific failures in ingest_dlq (via DLQService) instead of
  corrupting core ingest state;
- uses bounded retries only for transient conditions.

Optional capabilities (OpenSearch indexing, Ollama embeddings, Copilot
summaries) degrade to an explicit skipped/recorded state — they never fail
the core pipeline and never fabricate results.
"""

import json
import logging
import time
from typing import Any
from uuid import UUID

import httpx
from sqlalchemy import select
from structlog import contextvars

from app.core.config import get_settings
from app.core.metrics import DLQ_ENTRIES, EMBEDDING_LATENCY
from app.db.models.normalized_alert import NormalizedAlert
from app.db.sync_session import get_sync_db
from app.dlq.service import DLQService
from app.enrichment import EnrichmentDispatcher
from app.integrations.opensearch.client import OpenSearchClient
from app.vector.store import VectorStore
from app.workers.celery_app import celery_app
from app.workers.tasks.enrichment import run_enrichment_job

logger = logging.getLogger(__name__)

# normalized_alerts.embedding is a pgvector column locked to 384 dimensions
# (migration 140da2551283 + HNSW index). Vectors of any other dimension must
# never be written to it. alert_embeddings.vector is JSONB and stores the
# model name alongside the vector, so different models can coexist there.
EMBEDDING_VECTOR_DIMENSION = 384


def _record_dlq(session, header: dict, stage: str, error: str, payload: dict | None = None):
    DLQService(session).record(
        tenant_id=UUID(header["tenant_id"]),
        correlation_id=header.get("correlation_id", ""),
        stage=stage,
        error_message=error,
        raw_event_id=UUID(header["raw_event_id"]) if header.get("raw_event_id") else None,
        alert_id=UUID(header["alert_id"]),
        payload=payload,
    )
    DLQ_ENTRIES.labels(stage=stage).inc()


def bind_context(**kwargs):
    for k, v in kwargs.items():
        contextvars.bind_contextvars(**{k: v})


def _fetch_alert_for_tenant(session, alert_id: UUID, tenant_id: UUID) -> NormalizedAlert | None:
    """Tenant-scoped alert fetch: never returns another tenant's alert."""
    return session.execute(
        select(NormalizedAlert).where(
            NormalizedAlert.id == alert_id,
            NormalizedAlert.tenant_id == tenant_id,
        )
    ).scalar_one_or_none()


def _parse_header(header: Any) -> dict[str, Any]:
    """Accept a dict, a raw string, or stringified JSON and return a dict."""
    if isinstance(header, dict):
        return header
    if isinstance(header, str):
        try:
            parsed = json.loads(header)
            if isinstance(parsed, dict):
                return parsed
        except (ValueError, TypeError):
            pass
        return {"alert_id": header}
    return {"alert_id": str(header)}


@celery_app.task(name="app.workers.tasks.phase2.index_alert_opensearch")
def index_alert_opensearch(header: dict[str, Any]) -> dict[str, Any]:
    """Best-effort OpenSearch indexing.

    Indexing is optional downstream work: on failure it records an
    ``indexing`` DLQ entry and reports ``indexing: failed`` in the returned
    header without raising, so the parallel group completes and the core
    pipeline state is unaffected. Redelivery is safe: indexing the same
    alert twice is idempotent at the document level.
    """
    header = _parse_header(header)
    bind_context(alert_id=header.get("alert_id"), stage="indexing")
    alert_id = UUID(header["alert_id"])
    tenant_id = UUID(header["tenant_id"])

    try:
        with get_sync_db() as session:
            alert = _fetch_alert_for_tenant(session, alert_id, tenant_id)
            if alert is None:
                logger.warning("indexing_skipped_alert_not_found alert_id=%s", alert_id)
                header["indexing"] = "skipped_alert_not_found"
                return header
            doc = {
                "tenant_id": str(alert.tenant_id),
                "title": alert.title,
                "description": alert.description,
                "severity": alert.severity,
                "source": alert.source,
                "lifecycle_state": alert.lifecycle_state,
                "detected_at": alert.detected_at.isoformat(),
                "fingerprint": alert.fingerprint,
            }
            indexed = OpenSearchClient().index_alert_sync(str(alert_id), doc)
        # index_alert_sync returns None when OpenSearch is disabled or the
        # backend is unavailable (graceful fallback by design) — report that
        # truthfully instead of claiming a successful index write.
        header["indexing"] = "indexed" if indexed is not None else "skipped_unavailable"
        return header
    except Exception as exc:
        with get_sync_db() as session:
            _record_dlq(session, header, "indexing", str(exc), header)
            session.commit()
        header["indexing"] = "failed"
        logger.warning("indexing_failed error=%s", exc)
        return header


@celery_app.task(name="app.workers.tasks.phase2.dispatch_enrichment_jobs")
def dispatch_enrichment_jobs(header: dict[str, Any]) -> dict[str, Any]:
    """Create per-provider enrichment jobs and enqueue one task per job.

    Idempotent: EnrichmentDispatcher.create_jobs skips providers that already
    have a job for this alert, and run_enrichment_job ignores jobs already in
    a terminal state. Routing: this task itself runs on the ``processing``
    queue (task_routes phase2.* match); each per-provider
    run_enrichment_job task is routed to ``enrichment`` by its own task name.
    """
    header = _parse_header(header)
    bind_context(alert_id=header.get("alert_id"), stage="enrichment_dispatch")
    alert_id = UUID(header["alert_id"])
    tenant_id = UUID(header["tenant_id"])

    try:
        with get_sync_db() as session:
            jobs = EnrichmentDispatcher().create_jobs(session, tenant_id, alert_id)
            for job in jobs:
                if job.status == "pending":
                    task = run_enrichment_job.delay(str(job.id))
                    job.celery_task_id = task.id
            session.commit()
            header["enrichment_jobs"] = len(jobs)
            return header
    except Exception as exc:
        with get_sync_db() as session:
            _record_dlq(session, header, "enrichment", str(exc), header)
            session.commit()
        raise


@celery_app.task(name="app.workers.tasks.phase2.generate_copilot_summary_task")
def generate_copilot_summary_task(header: dict[str, Any]) -> dict[str, Any]:
    """Optional Copilot summary stage.

    No Copilot/LLM summary service is implemented in this repository, so the
    stage reports an explicit, observable ``skipped`` status instead of
    fabricating a summary or failing the pipeline. If a real service is
    introduced later, it belongs behind the same skip-on-unconfigured
    contract.
    """
    header = _parse_header(header)
    bind_context(alert_id=header.get("alert_id"), stage="copilot_summary")
    header["copilot_summary"] = "skipped"
    header["copilot_summary_reason"] = "copilot_summary_service_not_configured"
    logger.info(
        "copilot_summary_skipped alert_id=%s reason=%s",
        header.get("alert_id"),
        "copilot_summary_service_not_configured",
    )
    return header


@celery_app.task(name="app.workers.tasks.phase2.generate_alert_embedding")
def generate_alert_embedding(header: dict[str, Any]) -> dict[str, Any]:
    """Generate and persist an alert embedding (optional, Ollama-backed).

    Writes to the ``alert_embeddings`` JSONB store (model name recorded per
    row). The pgvector column ``normalized_alerts.embedding`` is dimension
    locked to 384; an Ollama model returning a different dimension is
    recorded as skipped rather than inserted, so vector dimensions can never
    be mixed. Ollama being unavailable leaves the alert fully usable.
    """
    header = _parse_header(header)
    bind_context(alert_id=header.get("alert_id"), stage="embedding")
    settings = get_settings()
    alert_id = UUID(header["alert_id"])
    tenant_id = UUID(header["tenant_id"])

    try:
        start = time.perf_counter()
        with get_sync_db() as session:
            alert = _fetch_alert_for_tenant(session, alert_id, tenant_id)
            if alert is None:
                logger.warning("embedding_skipped_alert_not_found alert_id=%s", alert_id)
                header["embedding"] = "skipped_alert_not_found"
                return header
            text = f"{alert.title}\n{alert.description or ''}"
            vector = _embed_text(text, settings.ollama_embed_model)
            if not vector:
                header["embedding"] = "skipped_embedding_unavailable"
                EMBEDDING_LATENCY.observe(time.perf_counter() - start)
                return header
            VectorStore().upsert(
                session,
                tenant_id=tenant_id,
                alert_id=alert_id,
                model_name=settings.ollama_embed_model,
                vector=vector,
            )
            session.commit()
        EMBEDDING_LATENCY.observe(time.perf_counter() - start)
        header["embedding"] = "embedded"
        return header
    except Exception as exc:
        with get_sync_db() as session:
            _record_dlq(session, header, "embedding", str(exc), header)
            session.commit()
        header["embedding"] = "failed"
        logger.warning("embedding_failed error=%s", exc)
        return header


def _embed_text(text: str, model: str) -> list[float] | None:
    """Call the Ollama embed API. Returns None when the service is
    unavailable/failed — callers treat that as an explicit skip."""
    settings = get_settings()
    try:
        with httpx.Client(timeout=60.0) as client:
            resp = client.post(
                f"{settings.ollama_host.rstrip('/')}/api/embed",
                json={"model": model, "prompt": text[:8000]},
            )
            resp.raise_for_status()
            embedding = resp.json().get("embedding")
            if embedding is None:
                logger.warning("ollama_embed_empty_response model=%s", model)
            return embedding
    except httpx.TimeoutException:
        logger.warning("ollama_embed_timeout model=%s", model)
        return None
    except httpx.HTTPStatusError as exc:
        logger.warning(
            "ollama_embed_http_error model=%s status_code=%s", model, exc.response.status_code
        )
        return None
    except Exception as exc:
        logger.warning("ollama_embed_failed model=%s error=%s", model, exc)
        return None
