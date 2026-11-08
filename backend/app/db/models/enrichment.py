"""Enrichment job and result tracking (idempotency-aware).

Logical job identity: (tenant_id, alert_id, provider, ioc_type, ioc_value).
The no-supported-IOC case uses NULL for both IOC fields and is unique per
(tenant_id, alert_id, provider). Uniqueness is enforced at the DATABASE
level with partial unique indexes (uq_enrichment_jobs_ioc_identity and
uq_enrichment_jobs_no_ioc) because PostgreSQL treats NULLs as distinct in
plain unique constraints. CHECK constraints pin the IOC-pair integrity, the
no-IOC-means-skipped rule and the closed status domain.
"""

import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.db.mixins import TenantMixin


class EnrichmentJob(Base, UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin):
    __tablename__ = "enrichment_jobs"
    __table_args__ = (
        CheckConstraint(
            "(ioc_type IS NULL) = (ioc_value IS NULL)",
            name="ck_enrichment_jobs_ioc_pair",
        ),
        CheckConstraint(
            "ioc_type IS NOT NULL OR status = 'skipped'",
            name="ck_enrichment_jobs_no_ioc_means_skipped",
        ),
        CheckConstraint(
            "status IN ('pending', 'running', 'success', 'skipped', 'error')",
            name="ck_enrichment_jobs_status",
        ),
        Index(
            "uq_enrichment_jobs_ioc_identity",
            "tenant_id",
            "alert_id",
            "provider",
            "ioc_type",
            "ioc_value",
            unique=True,
            postgresql_where=text("ioc_type IS NOT NULL AND ioc_value IS NOT NULL"),
        ),
        Index(
            "uq_enrichment_jobs_no_ioc",
            "tenant_id",
            "alert_id",
            "provider",
            unique=True,
            postgresql_where=text("ioc_type IS NULL AND ioc_value IS NULL"),
        ),
    )

    alert_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("normalized_alerts.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    provider: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(50), nullable=False, default="pending", index=True)
    ioc_type: Mapped[str | None] = mapped_column(String(50), nullable=True)
    ioc_value: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    celery_task_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Worker claim protocol (fencing): a conditional UPDATE claims a pending
    # (or expired-lease running) job by stamping a fresh claim_token and a
    # lease deadline. Finalization is only accepted when both the token and
    # the running status still match, so a stale worker can never overwrite
    # a newer attempt's outcome.
    claim_token: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    worker_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Automatic redispatch budgets (distinct from the provider retry_count
    # and from the outbox's broker publish attempts):
    # - worker_loss_count: how often reconciliation re-armed this job after
    #   releasing an expired worker claim lease (worker died holding it).
    # - stale_delivery_count: how often reconciliation re-dispatched this
    #   job because a published delivery never reached a worker claim.
    # Both are bounded by enrichment_max_auto_redispatches; at the ceiling
    # the dispatch row is marked exhausted (operator redrive is the audited
    # way back, and resets both counters).
    worker_loss_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    stale_delivery_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )


class EnrichmentResult(Base, UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin):
    __tablename__ = "enrichment_results"

    job_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("enrichment_jobs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    alert_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("normalized_alerts.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    provider: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(50), nullable=False)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    raw_response: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    summary: Mapped[dict | None] = mapped_column(JSONB, nullable=True)


class EnrichmentDispatchOutbox(Base, UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin):
    """Durable dispatch record for run_enrichment_job publications.

    Transactional-outbox pattern: job rows and their pending outbox rows
    commit in the SAME transaction, before any Celery publish. A pending row
    whose publish failed (broker outage, crash between commit and publish)
    is republished by the next dispatch of the same alert or by the
    reconcile_enrichment_dispatch sweep.
    """

    __tablename__ = "enrichment_dispatch_outbox"
    __table_args__ = (
        Index(
            "uq_enrichment_outbox_open_job",
            "job_id",
            unique=True,
            postgresql_where=text("state = 'pending'"),
        ),
        Index("ix_enrichment_dispatch_outbox_state", "state"),
    )

    job_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("enrichment_jobs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    state: Mapped[str] = mapped_column(
        String(32), nullable=False, default="pending", server_default="pending"
    )
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Publish claim lease: a dispatcher stamps publishing_until while it
    # attempts the broker publish, so concurrent dispatchers/sweeps do not
    # double-publish the same row. publish_claim_token identifies WHO holds
    # the lease: outcome writes must match the current token, so a stale
    # publisher (its lease expired and another publisher reclaimed) can
    # never clear or overwrite the newer claim.
    publishing_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    publish_claim_token: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    # Earliest time this row is eligible for publishing. Durable provider
    # retries persist their backoff here (the row exists from the moment the
    # failed attempt is committed, but the sweep will not publish it before
    # the due time). Plain dispatch rows are immediately available.
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class EnrichmentJobSuperseded(Base, UUIDPrimaryKeyMixin):
    """Audit archive for duplicate logical enrichment jobs removed by the
    idempotency migration (b7e2d4a91c60). Rows here are full copies of the
    original enrichment_jobs rows plus a traceable link to the surviving
    logical job. Never written at runtime."""

    __tablename__ = "enrichment_jobs_superseded"

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="CASCADE", name="fk_enrichment_jobs_superseded_tenant_id"),
        nullable=False,
    )
    alert_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "normalized_alerts.id", ondelete="CASCADE", name="fk_enrichment_jobs_superseded_alert_id"
        ),
        nullable=False,
    )
    provider: Mapped[str] = mapped_column(String(100), nullable=False)
    status: Mapped[str] = mapped_column(String(50), nullable=False)
    ioc_type: Mapped[str | None] = mapped_column(String(50), nullable=True)
    ioc_value: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False)
    celery_task_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    superseded_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("enrichment_jobs.id", ondelete="CASCADE", name="fk_enrichment_jobs_superseded_survivor"),
        nullable=False,
    )
    archived_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class EnrichmentDupResultMap(Base):
    """Mapping of every enrichment_result re-pointed from a superseded
    duplicate job to the surviving logical job (migration b7e2d4a91c60).
    Makes the dedup fully reversible and auditable."""

    __tablename__ = "enrichment_dup_result_map"

    result_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("enrichment_results.id", ondelete="CASCADE", name="fk_enrichment_dup_result_map_result"),
        primary_key=True,
    )
    from_job_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "enrichment_jobs_superseded.id",
            ondelete="CASCADE",
            name="fk_enrichment_dup_result_map_from_job",
        ),
        nullable=False,
    )
    to_job_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("enrichment_jobs.id", ondelete="CASCADE", name="fk_enrichment_dup_result_map_to_job"),
        nullable=False,
    )


class EnrichmentOutboxRedriveLog(Base, UUIDPrimaryKeyMixin):
    """Audit trail for operator-initiated redrives of exhausted dispatch
    outbox rows. One row per accepted redrive: who requested it, when, why,
    and what the row looked like before the redrive (attempt history is
    preserved here — the outbox row itself resets its attempt counter).

    Retention policy (explicit decision, enforced by schema): job_id and
    outbox_row_id are stored as PLAIN UUIDs without foreign keys, so the
    audit entry SURVIVES deletion of the enrichment job or the outbox row
    it refers to. The tenant_id foreign key is intentionally kept with
    CASCADE: deleting a tenant purges its audit trail (tenant data
    erasure takes precedence over operational audit retention).

    requested_by is operator-supplied free text from the management CLI;
    it is NOT an authenticated identity. executed_principal records the
    OS/service principal that ran the command as a separate, less
    spoofable signal."""

    __tablename__ = "enrichment_outbox_redrive_log"

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="CASCADE", name="fk_enrichment_redrive_log_tenant"),
        nullable=False,
        index=True,
    )
    # Retention-safe identifiers: NO foreign keys on purpose (see class
    # docstring) — the audit row must survive job/outbox deletion.
    job_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    outbox_row_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    requested_by: Mapped[str] = mapped_column(String(255), nullable=False)
    # OS/service principal captured at CLI execution time (not authenticated
    # identity; see class docstring).
    executed_principal: Mapped[str | None] = mapped_column(String(255), nullable=True)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    previous_state: Mapped[str] = mapped_column(String(32), nullable=False)
    previous_attempts: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class EnrichmentOutboxBackfillMap(Base):
    """Records outbox rows created by the recovery migration (c3e8b7d40a71)
    for pre-existing pending enrichment jobs, so its downgrade can remove
    exactly the backfilled rows and nothing else."""

    __tablename__ = "enrichment_outbox_backfill_map"

    job_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("enrichment_jobs.id", ondelete="CASCADE", name="fk_enrichment_backfill_map_job"),
        primary_key=True,
    )
    outbox_row_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "enrichment_dispatch_outbox.id",
            ondelete="CASCADE",
            name="fk_enrichment_backfill_map_outbox_row",
        ),
        nullable=False,
    )
