"""Enrichment job execution: claim, run, fenced finalize.

Delivery protocol (per run_enrichment_job task):

- ``begin_enrichment_claim`` atomically claims a pending or expired-lease
  job with a single conditional UPDATE (claim_token + lease deadline +
  worker identity). Duplicate deliveries of a terminal job report its
  status without re-running the provider; deliveries racing a live claim
  report ``already_running``; missing jobs report ``not_found``.
- The provider call happens OUTSIDE any database transaction.
- ``finalize_enrichment_claim`` writes the outcome in ONE transaction that
  is fenced by the claim token: if the token no longer matches (the lease
  expired and another delivery reclaimed), it returns ``fence_lost`` and
  writes nothing.
- Provider errors with remaining retry budget are durably recorded first
  (retry_count + error result, job back to pending) and only then is the
  Celery retry raised, outside any except/session block.

Guarantee: at most one concurrent EXECUTION writes results for a job; the
external provider call itself is at-least-once (a claim can be reclaimed
after its lease expires while the original call is still in flight).
"""

import os
import socket
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import bind_context, get_logger
from app.core.metrics import ENRICHMENT_LATENCY, PROVIDER_FAILURES
from app.db.models.enrichment import EnrichmentJob, EnrichmentResult
from app.db.models.normalized_alert import NormalizedAlert
from app.db.sync_session import get_sync_db
from app.enrichment.providers import get_provider
from app.workers.celery_app import celery_app

logger = get_logger(__name__)

TERMINAL_JOB_STATES = ("success", "skipped", "error")


@dataclass
class EnrichmentClaim:
    """Outcome of a delivery's claim attempt."""

    claimed: bool
    exists: bool = True
    status: str | None = None
    provider: str | None = None
    ioc_type: str | None = None
    ioc_value: str | None = None
    retry_count: int = 0
    tenant_id: UUID | None = None
    alert_id: UUID | None = None
    claim_token: UUID | None = None


def _worker_identity() -> str:
    return f"{socket.gethostname()}:{os.getpid()}"


def _merge_enrichment_summary(
    session: Session, claim: EnrichmentClaim, summary: dict | None
) -> None:
    """Merge a provider summary into the alert (tenant-checked).

    Never creates or touches another tenant's alert; lifecycle advances
    new -> triaged on first successful enrichment work.
    """
    if summary is None:
        return
    alert = session.execute(
        select(NormalizedAlert).where(
            NormalizedAlert.id == claim.alert_id,
            NormalizedAlert.tenant_id == claim.tenant_id,
        )
    ).scalar_one_or_none()
    if alert is None:
        return
    current = dict(alert.enrichment_summary or {})
    providers = dict(current.get("providers") or {})
    providers[claim.provider or "unknown"] = summary
    current["providers"] = providers
    alert.enrichment_summary = current
    if alert.lifecycle_state == "new":
        alert.lifecycle_state = "triaged"


def begin_enrichment_claim(task: Any, job_id: str) -> EnrichmentClaim:
    """Atomically claim a job for this delivery, or explain why not.

    One conditional UPDATE is the arbiter: only a ``pending`` job or a
    ``running`` job with an EXPIRED lease can be claimed. The fresh claim
    token fences every later write.
    """
    now = datetime.now(UTC)
    jid = UUID(job_id)
    token = uuid4()
    lease_expires = now + timedelta(seconds=get_settings().enrichment_lease_seconds)

    with get_sync_db() as session:
        job = session.execute(
            select(EnrichmentJob).where(EnrichmentJob.id == jid)
        ).scalar_one_or_none()
        if job is None:
            return EnrichmentClaim(claimed=False, exists=False)
        if job.status in TERMINAL_JOB_STATES:
            # Duplicate delivery of an already-terminal job: report, never
            # re-run the provider.
            return EnrichmentClaim(
                claimed=False,
                exists=True,
                status=job.status,
                provider=job.provider,
            )

        claimed = session.execute(
            update(EnrichmentJob)
            .where(
                EnrichmentJob.id == jid,
                or_(
                    EnrichmentJob.status == "pending",
                    and_(
                        EnrichmentJob.status == "running",
                        EnrichmentJob.lease_expires_at.isnot(None),
                        EnrichmentJob.lease_expires_at < now,
                    ),
                ),
            )
            .values(
                status="running",
                started_at=func.coalesce(EnrichmentJob.started_at, now),
                claim_token=token,
                lease_expires_at=lease_expires,
                worker_id=_worker_identity(),
            )
        )
        if claimed.rowcount == 1:
            job = session.execute(
                select(EnrichmentJob).where(EnrichmentJob.id == jid)
            ).scalar_one()
            session.commit()
            return EnrichmentClaim(
                claimed=True,
                exists=True,
                status="running",
                provider=job.provider,
                ioc_type=job.ioc_type,
                ioc_value=job.ioc_value,
                retry_count=job.retry_count,
                tenant_id=job.tenant_id,
                alert_id=job.alert_id,
                claim_token=token,
            )

        # Lost the race to a live claim: report the current holder state.
        session.expire_all()
        fresh = session.execute(
            select(EnrichmentJob).where(EnrichmentJob.id == jid)
        ).scalar_one()
        session.commit()
        return EnrichmentClaim(
            claimed=False,
            exists=True,
            status=fresh.status,
            provider=fresh.provider,
            ioc_type=fresh.ioc_type,
            ioc_value=fresh.ioc_value,
            retry_count=fresh.retry_count,
            tenant_id=fresh.tenant_id,
            alert_id=fresh.alert_id,
        )


def _fenced_finalize(
    job_id: str,
    claim: EnrichmentClaim,
    *,
    new_status: str,
    result_status: str,
    summary: dict | None,
    raw_response: dict | None,
    error_message: str | None,
    latency_ms: int | None,
    back_to_pending: bool = False,
) -> dict:
    """Write the claim outcome in one transaction, fenced by the claim token.

    ``back_to_pending`` implements the retry path: the attempt is durably
    recorded (retry_count, error result) and the job is immediately
    re-claimable by the retry delivery.
    """
    now = datetime.now(UTC)
    with get_sync_db() as session:
        job = session.execute(select(EnrichmentJob).where(EnrichmentJob.id == UUID(job_id))).scalar_one_or_none()
        if (
            job is None
            or claim.claim_token is None
            or job.claim_token != claim.claim_token
            or job.status != "running"
        ):
            # The claim was lost (lease expired and another delivery
            # reclaimed): write nothing, overwrite nothing.
            logger.warning(
                "enrichment_fence_lost job_id=%s worker=%s", job_id, _worker_identity()
            )
            return {"status": "fence_lost", "provider": claim.provider}

        session.add(
            EnrichmentResult(
                job_id=job.id,
                tenant_id=claim.tenant_id,
                alert_id=claim.alert_id,
                provider=claim.provider,
                status=result_status,
                latency_ms=latency_ms,
                raw_response=raw_response,
                error_message=error_message,
                summary=summary,
            )
        )
        if back_to_pending:
            job.retry_count = job.retry_count + 1
            job.status = "pending"
        else:
            job.status = new_status
            job.completed_at = now
        job.claim_token = None
        job.lease_expires_at = None
        if result_status == "error":
            PROVIDER_FAILURES.labels(provider=claim.provider or "unknown").inc()
        if not back_to_pending and result_status in ("success", "skipped"):
            _merge_enrichment_summary(session, claim, summary)
        session.flush()
    return {"status": new_status if not back_to_pending else "pending", "provider": claim.provider}


def finalize_enrichment_claim(
    task: Any,
    job_id: str,
    claim: EnrichmentClaim,
    *,
    provider_status: str,
    summary: dict | None = None,
    raw_response: dict | None = None,
    error_message: str | None = None,
    latency_ms: int | None = None,
) -> dict:
    """Terminal, fenced outcome write for a claimed job."""
    terminal_status = provider_status if provider_status in ("success", "skipped", "error") else "error"
    return _fenced_finalize(
        job_id,
        claim,
        new_status=terminal_status,
        result_status=provider_status,
        summary=summary,
        raw_response=raw_response,
        error_message=error_message,
        latency_ms=latency_ms,
    )


def retry_enrichment_claim(
    task: Any,
    job_id: str,
    claim: EnrichmentClaim,
    error_message: str | None,
) -> dict:
    """Durably record the failed attempt, then schedule the Celery retry.

    The DB transaction commits before ``task.retry`` raises, and the raise
    happens outside any except/session block, so Celery's ``Retry``
    control-flow exception is neither swallowed nor rolled back.
    """
    outcome = _fenced_finalize(
        job_id,
        claim,
        new_status="pending",
        result_status="error",
        summary=None,
        raw_response=None,
        error_message=error_message or "provider error",
        latency_ms=None,
        back_to_pending=True,
    )
    if outcome["status"] == "fence_lost":
        return outcome
    raise task.retry(
        exc=Exception(error_message or "provider error"),
        countdown=min(60, 2 ** max(1, claim.retry_count + 1)),
    )


def run_enrichment_job_impl(task: Any, job_id: str) -> dict:
    """Full execution protocol for one delivery of a job."""
    bind_context(enrichment_job_id=job_id, stage="enrichment_provider")

    claim = begin_enrichment_claim(task, job_id)
    if not claim.claimed:
        if not claim.exists:
            # Missing job: permanent — never retried (redelivery after an
            # outbox race is handled by the not-stranded dispatch contract).
            logger.warning("enrichment_job_not_found job_id=%s", job_id)
            return {"status": "not_found"}
        if claim.status in TERMINAL_JOB_STATES:
            # Duplicate delivery of a terminal job: report, never re-run.
            return {"status": claim.status}
        # Claimed by a concurrent delivery with a live lease.
        return {"status": "already_running"}

    if not claim.ioc_type or not claim.ioc_value:
        # No-IOC job delivered directly: terminal skip, fenced.
        return finalize_enrichment_claim(
            task, job_id, claim, provider_status="skipped"
        )

    try:
        provider = get_provider(claim.provider)
    except ValueError as exc:
        # Unknown provider: permanent, terminal, visible.
        return finalize_enrichment_claim(
            task, job_id, claim, provider_status="error", error_message=str(exc)
        )

    try:
        result = provider.enrich(claim.ioc_type, claim.ioc_value)
    except Exception as exc:  # provider contract breach
        outcome = finalize_enrichment_claim(
            task, job_id, claim, provider_status="error", error_message=str(exc)
        )
        if outcome["status"] != "fence_lost":
            raise
        logger.warning("enrichment_provider_error_after_fence_loss job_id=%s", job_id)
        return outcome

    ENRICHMENT_LATENCY.labels(provider=claim.provider or "unknown").observe(
        result.latency_ms / 1000.0
    )

    if result.status == "error":
        if claim.retry_count < get_settings().enrichment_max_retries:
            return retry_enrichment_claim(task, job_id, claim, result.error_message)
        return finalize_enrichment_claim(
            task,
            job_id,
            claim,
            provider_status="error",
            error_message=result.error_message,
            latency_ms=result.latency_ms,
        )

    return finalize_enrichment_claim(
        task,
        job_id,
        claim,
        provider_status=result.status,
        summary=result.summary,
        raw_response=result.raw_response,
        error_message=result.error_message,
        latency_ms=result.latency_ms,
    )


@celery_app.task(
    name="app.workers.tasks.enrichment.run_enrichment_job",
    bind=True,
    # With acks_late, a worker that dies mid-task would normally ack the
    # delivery anyway (task lost until the sweep re-arms it). This option
    # makes the broker requeue the delivery when the worker process is
    # lost, so recovery starts immediately; duplicate deliveries (requeue
    # + sweep re-arm) are absorbed by the claim/fencing protocol.
    reject_on_worker_lost=True,
)
def run_enrichment_job(self, job_id: str) -> dict:
    return run_enrichment_job_impl(self, job_id)
