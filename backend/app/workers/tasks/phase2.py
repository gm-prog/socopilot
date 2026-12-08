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
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import exists, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from structlog import contextvars

from app.core.config import get_settings
from app.core.metrics import (
    DLQ_ENTRIES,
    EMBEDDING_LATENCY,
    ENRICHMENT_LEASES_RELEASED,
    ENRICHMENT_OUTBOX_BACKLOG,
    ENRICHMENT_OUTBOX_EXHAUSTED,
    ENRICHMENT_OUTBOX_OLDEST_DUE_SECONDS,
    ENRICHMENT_OUTBOX_PUBLISH_FAILURES,
    ENRICHMENT_OUTBOX_PUBLISHED,
    ENRICHMENT_OUTBOX_STALE_PUBLISHERS,
    ENRICHMENT_STALE_DELIVERY_CEILING,
    ENRICHMENT_STALE_DELIVERY_RECOVERED,
    ENRICHMENT_WORKER_LOSS_CEILING,
)
from app.db.models.enrichment import EnrichmentDispatchOutbox, EnrichmentJob
from app.db.models.normalized_alert import NormalizedAlert
from app.db.sync_session import get_sync_db
from app.dlq.service import DLQService
from app.enrichment import EnrichmentDispatcher
from app.integrations.opensearch.client import OpenSearchClient
from app.services.embedding import (
    EmbeddingContractError,
    alert_document_text,
    embed_document,
)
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


def _mark_outbox_published(session, row_id: UUID, token: UUID | None) -> bool:
    """Fenced success write: only the CURRENT claim owner may mark the row
    published. A stale publisher (lease expired, row reclaimed by a newer
    token) is refused and must not touch the newer claim."""
    now = datetime.now(UTC)
    updated = session.execute(
        update(EnrichmentDispatchOutbox)
        .where(
            EnrichmentDispatchOutbox.id == row_id,
            EnrichmentDispatchOutbox.state == "pending",
            EnrichmentDispatchOutbox.publish_claim_token == token,
        )
        .values(
            state="published",
            published_at=now,
            publishing_until=None,
            publish_claim_token=None,
        )
    )
    return updated.rowcount == 1


def _mark_outbox_failed(session, row_id: UUID, token: UUID | None, error: str) -> bool:
    """Fenced failure write: release ONLY the caller's own claim so the row
    becomes immediately retryable; never disturb a newer claim."""
    updated = session.execute(
        update(EnrichmentDispatchOutbox)
        .where(
            EnrichmentDispatchOutbox.id == row_id,
            EnrichmentDispatchOutbox.state == "pending",
            EnrichmentDispatchOutbox.publish_claim_token == token,
        )
        .values(
            last_error=error[:2000],
            publishing_until=None,
            publish_claim_token=None,
        )
    )
    return updated.rowcount == 1


def _publish_outbox_rows(rows: list[tuple[UUID, UUID, UUID | None]], settings) -> tuple[int, int, int]:
    """Publish run_enrichment_job for claimed outbox rows and mark results.

    Each row was claimed (attempts incremented, publish lease + ownership
    token held) inside a committed transaction by the caller. Outcome writes
    are fenced by the claim token: a publisher that lost its lease to a
    newer claim cannot modify the row (the broker delivery it may still have
    made is absorbed by worker-side fencing). Returns
    (published, failures, stale).
    """
    published, failures, stale = 0, 0, 0
    for job_id, row_id, token in rows:
        try:
            result = run_enrichment_job.delay(str(job_id))
        except Exception as exc:  # noqa: BLE001 - broker outage is recoverable
            with get_sync_db() as session:
                marked = _mark_outbox_failed(session, row_id, token, str(exc))
                session.commit()
            if marked:
                failures += 1
                ENRICHMENT_OUTBOX_PUBLISH_FAILURES.inc()
            else:
                stale += 1
                ENRICHMENT_OUTBOX_STALE_PUBLISHERS.inc()
            continue
        with get_sync_db() as session:
            marked = _mark_outbox_published(session, row_id, token)
            if marked:
                job = session.get(EnrichmentJob, job_id)
                task_id = getattr(result, "id", None)
                if job is not None and task_id is not None:
                    job.celery_task_id = task_id
            session.commit()
        if marked:
            published += 1
            ENRICHMENT_OUTBOX_PUBLISHED.inc()
        else:
            stale += 1
            ENRICHMENT_OUTBOX_STALE_PUBLISHERS.inc()
    return published, failures, stale


def _claim_outbox_rows(
    session, rows: list[EnrichmentDispatchOutbox], settings
) -> list[tuple[UUID, UUID, UUID]]:
    """Atomically claim pending rows for publishing.

    Each claim stamps a unique ownership token plus the publish lease; only
    rows with no active claim (token unset or lease expired) can be
    claimed. Returns (job_id, row_id, claim_token) triples.
    """
    now = datetime.now(UTC)
    claimed: list[tuple[UUID, UUID, UUID]] = []
    for row in rows:
        token = uuid4()
        updated = session.execute(
            update(EnrichmentDispatchOutbox)
            .where(
                EnrichmentDispatchOutbox.id == row.id,
                EnrichmentDispatchOutbox.state == "pending",
                # Persisted due time (durable provider retries): never
                # publish a not-yet-due retry early.
                EnrichmentDispatchOutbox.available_at <= now,
                or_(
                    EnrichmentDispatchOutbox.publishing_until.is_(None),
                    EnrichmentDispatchOutbox.publishing_until < now,
                ),
            )
            .values(
                attempts=EnrichmentDispatchOutbox.attempts + 1,
                publishing_until=now + timedelta(seconds=settings.enrichment_publish_lease_seconds),
                publish_claim_token=token,
            )
        )
        if updated.rowcount == 1:
            claimed.append((row.job_id, row.id, token))
    return claimed


@celery_app.task(name="app.workers.tasks.phase2.dispatch_enrichment_jobs")
def dispatch_enrichment_jobs(header: dict[str, Any]) -> dict[str, Any]:
    """Create per-provider enrichment jobs idempotently and publish tasks
    for pending jobs through the durable dispatch outbox.

    Safety properties:
    - Repeated dispatch (event replay, Celery redelivery) never creates
      duplicate logical jobs: EnrichmentDispatcher.create_jobs() resolves
      (tenant, alert, provider, ioc_type, ioc_value) identities and the
      database unique indexes are the final arbiter.
    - Commit-before-publish: job rows and their pending outbox rows commit
      BEFORE any run_enrichment_job task is published, so a worker can never
      receive a delivery for a row that is not yet committed.
    - No stranding: a pending job whose publish failed (broker outage or a
      crash between commit and publish) keeps its open outbox row and is
      republished by the next dispatch of the same alert or by the
      reconcile_enrichment_dispatch sweep.
    - Duplicate worker deliveries are absorbed by the claim/fencing protocol
      in run_enrichment_job.

    Routing: this task itself runs on the ``processing`` queue (task_routes
    phase2.* match); each run_enrichment_job task is routed to
    ``enrichment`` by its own task name.
    """
    header = _parse_header(header)
    bind_context(alert_id=header.get("alert_id"), stage="enrichment_dispatch")
    alert_id = UUID(header["alert_id"])
    tenant_id = UUID(header["tenant_id"])
    settings = get_settings()

    try:
        jobs_total = 0
        to_publish: list[tuple[UUID, UUID, UUID]] = []
        with get_sync_db() as session:
            # create_jobs resolves identity races at flush time via
            # savepoints; a loser at outer-commit time raises IntegrityError
            # and is retried once here against the committed winner.
            for attempt in range(2):
                try:
                    jobs = EnrichmentDispatcher().create_jobs(session, tenant_id, alert_id)
                    jobs_total = len(jobs)
                    rows = []
                    for job in jobs:
                        if job.status != "pending":
                            continue
                        # A job gets an outbox row only if it has NONE in any
                        # state: a published row means the task was already
                        # handed to the broker, so a duplicate dispatch must
                        # not re-publish (the worker side absorbs duplicate
                        # deliveries; the sweep recovers true strandings).
                        row = session.execute(
                            select(EnrichmentDispatchOutbox).where(
                                EnrichmentDispatchOutbox.job_id == job.id
                            )
                        ).scalars().first()
                        if row is None:
                            row = EnrichmentDispatchOutbox(
                                job_id=job.id, tenant_id=tenant_id, state="pending"
                            )
                            session.add(row)
                            session.flush()
                        rows.append(row)
                    to_publish = _claim_outbox_rows(session, rows, settings)
                    session.commit()
                    break
                except IntegrityError:
                    session.rollback()
                    to_publish = []
                    if attempt == 1:
                        raise

        published, failures, _stale = _publish_outbox_rows(to_publish, settings)
        header["enrichment_jobs"] = jobs_total
        header["enrichment_dispatched"] = published
        header["enrichment_publish_failures"] = failures
        return header
    except Exception as exc:
        with get_sync_db() as session:
            _record_dlq(session, header, "enrichment", str(exc), header)
            session.commit()
        raise


def _create_row_guarded(session, job_id: UUID, tenant_id: UUID, state: str) -> bool:
    """Insert an outbox row inside a SAVEPOINT so a concurrent sweep's
    unique-index violation (uq_enrichment_outbox_open_job for pending rows)
    cannot abort this whole sweep transaction. Returns True if THIS call
    created the row."""
    nested = session.begin_nested()
    try:
        session.add(EnrichmentDispatchOutbox(job_id=job_id, tenant_id=tenant_id, state=state))
        session.flush()
        nested.commit()
        return True
    except IntegrityError:
        nested.rollback()
        return False


@celery_app.task(name="app.workers.tasks.phase2.reconcile_enrichment_dispatch")
def reconcile_enrichment_dispatch() -> dict[str, int]:
    """Sweep: republish aged pending outbox rows, recover crashed worker
    claims with a NEW durable delivery, backfill legacy pending jobs that
    have no outbox row, and exhaust rows past the attempt ceiling — without
    ever touching a row under an active publisher claim.

    Runs on the Celery beat schedule (see celery_app.conf.beat_schedule) and
    is also safe to invoke manually. Recovery paths covered: broker outage
    at publish time, a crash between the dispatch commit and the publish, a
    worker crash while holding a job claim (the released job is re-armed
    with a fresh pending outbox row so a new broker delivery is guaranteed,
    even when its previous row is already ``published``), and legacy jobs
    that predate the outbox.

    Exhaustion only marks rows with NO active publisher claim and clears
    expired ownership tokens; a redrive (app.ops.enrichment_redrive) is the
    auditable way out of ``exhausted``.
    """
    settings = get_settings()
    now = datetime.now(UTC)
    grace = timedelta(seconds=settings.enrichment_reconcile_grace_seconds)

    with get_sync_db() as session:
        # 1. Aged pending rows below the attempt ceiling: republish.
        #     Selection is deterministic: oldest pending attempt first
        #     (created_at ascending) with the unique row id as a total-order
        #     tie-breaker, mirroring the stale-recovery prefilter below.
        #     There is no batch limit today, so ordering cannot starve
        #     anyone — but if a limit is ever added, it must land AFTER
        #     these semantics, not before them.
        aged = session.execute(
            select(EnrichmentDispatchOutbox).where(
                EnrichmentDispatchOutbox.state == "pending",
                EnrichmentDispatchOutbox.attempts < settings.enrichment_dispatch_max_attempts,
                # Persisted due time (durable retries publish only once due)
                EnrichmentDispatchOutbox.available_at <= now,
                EnrichmentDispatchOutbox.created_at < now - grace,
            )
            .order_by(
                EnrichmentDispatchOutbox.created_at.asc(),
                EnrichmentDispatchOutbox.id.asc(),  # unique, deterministic tie-breaker
            )
        ).scalars().all()
        to_publish = _claim_outbox_rows(session, aged, settings)

        # 2. Exhaustion — but NEVER under an active publisher claim: the
        #    row must have no token, or a lease that already expired. The
        #    expired ownership token is cleared so nothing stale survives
        #    into the terminal state. A row that is being published right
        #    now stays pending; if its publish succeeds it becomes
        #    ``published`` (exhaustion loses the race); if the lease simply
        #    lapses the next sweep exhausts it.
        exhausted = session.execute(
            update(EnrichmentDispatchOutbox)
            .where(
                EnrichmentDispatchOutbox.state == "pending",
                EnrichmentDispatchOutbox.attempts >= settings.enrichment_dispatch_max_attempts,
                or_(
                    EnrichmentDispatchOutbox.publish_claim_token.is_(None),
                    EnrichmentDispatchOutbox.publishing_until.is_(None),
                    EnrichmentDispatchOutbox.publishing_until < now,
                ),
            )
            .values(state="exhausted", publish_claim_token=None, publishing_until=None)
        )
        ENRICHMENT_OUTBOX_EXHAUSTED.inc(exhausted.rowcount)

        # 3. Release leases of crashed workers (transactional, RETURNING the
        #    released job ids) and RE-ARM each released job with a fresh
        #    durable delivery: a released job's existing outbox row is often
        #    already ``published`` (the broker delivery was consumed by the
        #    worker that then died), which would strand the job forever.
        #    Re-arm is BOUNDED: worker_loss_count is persisted per job; at
        #    the ceiling the sweep creates an exhausted (operator-visible)
        #    row instead and stops automatic redispatch for that job.
        released_jobs = session.execute(
            update(EnrichmentJob)
            .where(
                EnrichmentJob.status == "running",
                EnrichmentJob.lease_expires_at.isnot(None),
                EnrichmentJob.lease_expires_at < now,
            )
            .values(status="pending", claim_token=None, lease_expires_at=None, worker_id=None)
            .returning(EnrichmentJob.id, EnrichmentJob.tenant_id)
        ).all()
        if released_jobs:
            ENRICHMENT_LEASES_RELEASED.inc(len(released_jobs))
        released_ids = [j for j, _t in released_jobs]
        rearmed = 0
        worker_loss_ceiling_hits = 0
        for job_id, tenant_id in released_jobs:
            # The release UPDATE above already took this job's row lock in
            # THIS transaction (a single atomic statement: no concurrent
            # sweep can release or transition the same job in between).
            # Revalidate open rows and the budget here, and consume the
            # budget ONLY when the re-arm row was actually created — a
            # losing/skipped redispatch must not burn a budget unit, so the
            # counter always equals real redispatch intent creations.
            open_or_stopped = session.execute(
                select(EnrichmentDispatchOutbox.id, EnrichmentDispatchOutbox.state).where(
                    EnrichmentDispatchOutbox.job_id == job_id,
                    EnrichmentDispatchOutbox.state.in_(["pending", "exhausted"]),
                )
            ).first()
            if open_or_stopped is not None:
                # A pending row will republish on its own; an exhausted row
                # waits for operator redrive. No automatic redispatch.
                continue
            job_loss_count = session.execute(
                select(EnrichmentJob.worker_loss_count).where(EnrichmentJob.id == job_id)
            ).scalar_one()
            if job_loss_count >= settings.enrichment_max_auto_redispatches:
                # Idempotent operator-visible stop: the job lock held by the
                # release plus this re-check means a concurrent/repeated pass
                # observes the exhausted row (an "open" row) and skips, so
                # at most ONE exhausted row is ever created here.
                if _create_row_guarded(session, job_id, tenant_id, "exhausted"):
                    worker_loss_ceiling_hits += 1
                continue
            if _create_row_guarded(session, job_id, tenant_id, "pending"):
                session.execute(
                    update(EnrichmentJob)
                    .where(EnrichmentJob.id == job_id)
                    .values(worker_loss_count=EnrichmentJob.worker_loss_count + 1)
                )
                rearmed += 1
        if worker_loss_ceiling_hits:
            ENRICHMENT_WORKER_LOSS_CEILING.inc(worker_loss_ceiling_hits)
            logger.error(
                "enrichment_worker_loss_ceiling job_count=%s action=exhausted_needs_operator",
                worker_loss_ceiling_hits,
            )
        session.flush()
        if rearmed:
            logger.warning("enrichment_outbox_rearmed job_count=%s", rearmed)
        # Newly re-armed rows are claimed in this same transaction so the
        # next reconciliation pass (or this one, below) publishes them.
        rearm_rows = (
            session.execute(
                select(EnrichmentDispatchOutbox).where(
                    EnrichmentDispatchOutbox.job_id.in_(released_ids),
                    EnrichmentDispatchOutbox.state == "pending",
                )
            ).scalars().all()
            if released_ids
            else []
        )
        to_publish.extend(_claim_outbox_rows(session, rearm_rows, settings))

        # 4. Stale-published recovery: a job still PENDING whose NEWEST
        #    published delivery is older than the grace never reached
        #    begin_enrichment_claim (lost/redelivered-then-dropped message,
        #    or a retry publish that vanished). The staleness decision uses
        #    the NEWEST published row for the job — an old published row
        #    superseded by a recent delivery is history, not a stuck
        #    dispatch. After the configurable grace (queue backlog and slow
        #    workers are normal), re-dispatch with a NEW pending row,
        #    bounded by the persisted stale_delivery_count; at the ceiling
        #    an exhausted row is created for operator redrive.
        #
        #    Concurrency: the entire decision for a job is made under its
        #    JOB ROW LOCK (SELECT ... FOR UPDATE) after a cheap non-locking
        #    prefilter. Every precondition — job status, absence of open
        #    (pending/exhausted) rows, newest-published age, remaining
        #    budget — is revalidated while the lock is held. Lock ordering
        #    across all writers of a job:
        #      * this sweep: job lock -> outbox row writes (here and in the
        #        worker-loss re-arm above, whose lock is taken atomically by
        #        the lease-release UPDATE ... RETURNING);
        #      * worker finalize (_fenced_finalize): token-fenced job
        #        UPDATE -> outbox insert/takeover (same job->outbox order);
        #      * operator redrive: outbox (exhausted) row lock -> job lock.
        #        Redrive and this path are disjoint by PRECONDITION (this
        #        path requires NO open row; redrive requires an exhausted
        #        row), so the reversed order cannot form a lock cycle.
        #      * the lease-release path touches only running jobs, the
        #        finalize path only running jobs, this path only pending
        #        jobs — disjoint status sets.
        stale_grace = timedelta(seconds=settings.enrichment_stale_delivery_grace_seconds)
        stale_cutoff = now - stale_grace  # the sweep's single captured now()
        # One latest-published timestamp per job, computed in SQL (no N+1).
        # The aggregate intentionally does NOT filter by time: the semantic
        # is "newest delivery over ALL published rows"; pushing the grace
        # cutoff into the subquery would wrongly qualify jobs that also
        # have a recent published row.
        latest_published = (
            select(
                EnrichmentDispatchOutbox.job_id.label("job_id"),
                func.max(EnrichmentDispatchOutbox.published_at).label("latest_published_at"),
            )
            .where(
                EnrichmentDispatchOutbox.state == "published",
                EnrichmentDispatchOutbox.published_at.isnot(None),
            )
            .group_by(EnrichmentDispatchOutbox.job_id)
            .subquery()
        )
        # Candidate prefilter. The grace predicate MUST be applied here,
        # BEFORE the batch limit: a LIMIT over "has any published row"
        # could fill the whole page with jobs whose newest delivery is
        # recent (each skipped only after taking the lock), starving the
        # genuinely stale ones for that pass. Without ORDER BY, which rows
        # a LIMIT returns is unspecified (PostgreSQL returns whatever the
        # planner finds fastest), so selection must also be deterministic:
        # oldest newest-delivery first (most urgent), then the unique job
        # id as a total-order tie-breaker so repeated pages are stable.
        # This is a fairness/optimization prefilter ONLY — the per-job
        # FOR UPDATE and the full revalidation below remain the authority
        # for the state transition (concurrent state can change between
        # prefilter and lock acquisition). SKIP LOCKED is deliberately not
        # used: it intentionally returns an inconsistent view, which the
        # locked revalidation is what makes safe; the plain wait preserves
        # exactly-once-decision semantics per job per pass.
        stale_candidates = session.execute(
            select(EnrichmentJob.id, latest_published.c.latest_published_at)
            .join(latest_published, latest_published.c.job_id == EnrichmentJob.id)
            .where(
                EnrichmentJob.status == "pending",
                EnrichmentJob.stale_delivery_count
                <= settings.enrichment_max_auto_redispatches,
                ~exists(
                    select(EnrichmentDispatchOutbox.id).where(
                        EnrichmentDispatchOutbox.job_id == EnrichmentJob.id,
                        EnrichmentDispatchOutbox.state.in_(["pending", "exhausted"]),
                    )
                ),
                # True staleness of the NEWEST delivery, enforced pre-limit.
                latest_published.c.latest_published_at < stale_cutoff,
            )
            .order_by(
                latest_published.c.latest_published_at.asc(),
                EnrichmentJob.id.asc(),  # unique, deterministic tie-breaker
            )
            .limit(500)  # bounded work per sweep pass, after filter+order
        ).all()
        stale_redispatched = 0
        stale_ceiling_hits = 0
        stale_recovered_job_ids: list[UUID] = []
        for job_id, _candidate_latest in stale_candidates:
            # Serialize per job against concurrent sweeps and against the
            # worker finalize / redrive transitions of the same job.
            locked_job = session.execute(
                select(EnrichmentJob).where(EnrichmentJob.id == job_id).with_for_update()
            ).scalar_one_or_none()
            if locked_job is None or locked_job.status != "pending":
                continue  # lost a race: job deleted or transitioned
            open_row = session.execute(
                select(EnrichmentDispatchOutbox.id).where(
                    EnrichmentDispatchOutbox.job_id == job_id,
                    EnrichmentDispatchOutbox.state.in_(["pending", "exhausted"]),
                )
            ).first()
            if open_row is not None:
                continue  # an open row (re)appeared: it owns the demand now
            newest_published_at = session.execute(
                select(func.max(EnrichmentDispatchOutbox.published_at)).where(
                    EnrichmentDispatchOutbox.job_id == job_id,
                    EnrichmentDispatchOutbox.state == "published",
                    EnrichmentDispatchOutbox.published_at.isnot(None),
                )
            ).scalar_one()
            if newest_published_at is None:
                continue
            if newest_published_at.tzinfo is None:
                newest_published_at = newest_published_at.replace(tzinfo=UTC)
            if newest_published_at >= now - stale_grace:
                continue  # newest delivery is still inside the grace window
            if locked_job.stale_delivery_count >= settings.enrichment_max_auto_redispatches:
                # Idempotent, operator-visible stop. The job lock plus the
                # open-row re-check above make repeated/concurrent passes
                # observe the exhausted row and skip: at most ONE exhausted
                # row per job can ever be created by this path.
                if _create_row_guarded(session, job_id, locked_job.tenant_id, "exhausted"):
                    stale_ceiling_hits += 1
                continue
            # Reserve the budget and create the recovery row atomically:
            # the increment is applied ONLY after the row insert won, so a
            # losing insertion never consumes a budget unit and the counter
            # equals the number of real redispatch intents created.
            if _create_row_guarded(session, job_id, locked_job.tenant_id, "pending"):
                locked_job.stale_delivery_count += 1
                stale_redispatched += 1
                stale_recovered_job_ids.append(job_id)
        if stale_redispatched:
            ENRICHMENT_STALE_DELIVERY_RECOVERED.inc(stale_redispatched)
            logger.warning("enrichment_stale_delivery_recovered job_count=%s", stale_redispatched)
        if stale_ceiling_hits:
            ENRICHMENT_STALE_DELIVERY_CEILING.inc(stale_ceiling_hits)
            logger.error(
                "enrichment_stale_delivery_ceiling job_count=%s action=exhausted_needs_operator",
                stale_ceiling_hits,
            )
        stale_rows = (
            session.execute(
                select(EnrichmentDispatchOutbox).where(
                    EnrichmentDispatchOutbox.job_id.in_(stale_recovered_job_ids),
                    EnrichmentDispatchOutbox.state == "pending",
                )
            ).scalars().all()
            if stale_recovered_job_ids
            else []
        )
        to_publish.extend(_claim_outbox_rows(session, stale_rows, settings))

        # 5. Legacy backfill: pending jobs with NO outbox row at all (jobs
        #    created before the outbox existed whose delivery cannot be
        #    traced). Never touches jobs with exhausted rows — redrive is
        #    the path for those. Deterministic selection: oldest job first
        #    with the unique job id as a total-order tie-breaker (no batch
        #    limit today; the ordering keeps selection stable and safe if
        #    one is ever added).
        legacy = session.execute(
            select(EnrichmentJob).where(
                EnrichmentJob.status == "pending",
                ~exists(
                    select(EnrichmentDispatchOutbox.id).where(
                        EnrichmentDispatchOutbox.job_id == EnrichmentJob.id
                    )
                ),
            )
            .order_by(
                EnrichmentJob.created_at.asc(),
                EnrichmentJob.id.asc(),  # unique, deterministic tie-breaker
            )
        ).scalars().all()
        backfilled = 0
        for job in legacy:
            if _create_row_guarded(session, job.id, job.tenant_id, "pending"):
                backfilled += 1
        session.flush()
        if backfilled:
            logger.warning("enrichment_outbox_backfilled job_count=%s", backfilled)
        legacy_rows = (
            session.execute(
                select(EnrichmentDispatchOutbox).where(
                    EnrichmentDispatchOutbox.job_id.in_([j.id for j in legacy]),
                    EnrichmentDispatchOutbox.state == "pending",
                )
            ).scalars().all()
            if legacy
            else []
        )
        to_publish.extend(_claim_outbox_rows(session, legacy_rows, settings))

        # Observability: bounded backlog gauges from one aggregate query.
        backlog_row = session.execute(
            select(func.count(), func.min(EnrichmentDispatchOutbox.available_at)).where(
                EnrichmentDispatchOutbox.state == "pending",
                EnrichmentDispatchOutbox.available_at <= now,
            )
        ).one()
        ENRICHMENT_OUTBOX_BACKLOG.set(backlog_row[0] or 0)
        if backlog_row[1] is not None:
            oldest = backlog_row[1]
            oldest_aware = oldest if oldest.tzinfo else oldest.replace(tzinfo=UTC)
            ENRICHMENT_OUTBOX_OLDEST_DUE_SECONDS.set(max(0.0, (now - oldest_aware).total_seconds()))

        session.commit()

    published, failures, _stale = _publish_outbox_rows(to_publish, settings)
    return {
        "republished": published,
        "publish_failures": failures,
        "leases_released": len(released_jobs),
        "rearmed": rearmed,
        "stale_redispatched": stale_redispatched,
        "backfilled": backfilled,
        "exhausted": exhausted.rowcount,
        "worker_loss_ceiling_hits": worker_loss_ceiling_hits,
        "stale_delivery_ceiling_hits": stale_ceiling_hits,
        "claimed": len(to_publish),
    }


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

    Writes to the ``alert_embeddings`` JSONB store.  The row records the
    *identity of the vector space* the vector belongs to (``model_name``),
    not only a model tag: the search endpoint compares vectors only when
    that identity matches, so a vector of another profile can never be
    ranked against a query of this profile.

    The vector is produced by the canonical embedding service
    (``app.services.embedding.embed_document``), which speaks the modern
    Ollama embed contract, applies the model's document prefix and
    validates the answer.  A provider that is unavailable, a response
    that violates the contract and a dimension that does not match the
    profile are all recorded as an explicit skip -- nothing is written, so
    no vector of an unknown space can enter the index.  The alert itself
    stays fully usable.

    The pgvector column ``normalized_alerts.embedding`` is a separate,
    unchanged 384-dimensional path and is not touched here.
    """
    header = _parse_header(header)
    bind_context(alert_id=header.get("alert_id"), stage="embedding")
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
            text = alert_document_text(alert.title, alert.description)
            try:
                result = embed_document(text)
            except EmbeddingContractError as exc:
                # The provider is unavailable or violated the contract: the
                # alert stays fully usable and the embedding is an explicit
                # skip.  Nothing is written, so no vector of an unknown
                # space can enter the index.
                logger.warning("embedding_skipped_embedding_unavailable error=%s", exc)
                header["embedding"] = "skipped_embedding_unavailable"
                EMBEDDING_LATENCY.observe(time.perf_counter() - start)
                return header
            VectorStore().upsert(
                session,
                tenant_id=tenant_id,
                alert_id=alert_id,
                model_name=result.profile.profile_id,
                vector=result.vector,
                profile=result.profile,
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
    """Removed: the ad-hoc embedding call of the worker.

    The worker used to post ``{"model": ..., "prompt": ...}`` to the
    modern embed endpoint and read the singular ``embedding`` field of the
    answer.  That is the *superseded* contract: the modern endpoint takes
    ``input`` and answers with ``embeddings``.  The call is now made by the
    canonical embedding service, which speaks the modern contract, applies
    the model's document prefix and validates the answer.

    The hook is kept so that a caller that still reaches for the old
    contract fails loudly instead of writing an empty or misread vector
    into the index.
    """
    raise EmbeddingContractError(
        "the ad-hoc embedding call was removed: use "
        "app.services.embedding.embed_document, which speaks the modern "
        "Ollama embed contract"
    )
