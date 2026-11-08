"""enrichment durable retry + stale-delivery recovery + audit retention

Revision ID: e7c2a91b4d30
Revises: c3e8b7d40a71
Create Date: 2026-11-08

Makes the database the durable source of truth for provider retries and
bounded automatic redispatch, and fixes audit-retention semantics:

- enrichment_dispatch_outbox.available_at (NOT NULL, default now()): the
  earliest time a pending row is eligible for publishing. Durable provider
  retries persist their backoff here, so retry timing survives even when
  the fast-path Celery retry publish is lost.
- enrichment_jobs.worker_loss_count / stale_delivery_count (NOT NULL,
  default 0): separate persisted budgets for automatic redispatches
  (worker-crash re-arm vs stale-published-delivery recovery). Both are
  bounded by application configuration and are distinct from the provider
  retry counter (retry_count) and broker publish attempts (outbox.attempts).
- enrichment_outbox_redrive_log: job_id / outbox_row_id become plain UUID
  columns (foreign keys dropped) so audit entries survive deletion of the
  job or outbox row they describe. The tenant foreign key is kept with
  CASCADE by explicit decision: tenant deletion purges tenant audit data.
- enrichment_outbox_redrive_log.executed_principal: OS/service principal
  captured at CLI execution time (requested_by stays operator-supplied
  free text and is documented as NOT an authenticated identity).

No data backfill is required: new counters start at 0 for existing jobs
(defaults) and existing outbox rows become immediately available
(available_at default now()). Historical jobs, results, and previous
outbox attempts are untouched. Downgrade reverses every change; it is for
reversible verification environments only.

Lock/scale assessment: ADD COLUMN with a constant server default is a
metadata-only change in PostgreSQL 11+ (no table rewrite). Dropping FK
constraints takes a brief ACCESS EXCLUSIVE lock on the referencing table
(enrichment_outbox_redrive_log — expected to be tiny). No concurrent index
builds are needed at the expected scale of these operational tables.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "e7c2a91b4d30"
down_revision: str | None = "c3e8b7d40a71"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "enrichment_dispatch_outbox",
        sa.Column(
            "available_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.add_column(
        "enrichment_jobs",
        sa.Column(
            "worker_loss_count", sa.Integer(), server_default="0", nullable=False
        ),
    )
    op.add_column(
        "enrichment_jobs",
        sa.Column(
            "stale_delivery_count", sa.Integer(), server_default="0", nullable=False
        ),
    )
    # Audit retention: the audit entry must survive job/outbox deletion.
    op.drop_constraint(
        "fk_enrichment_redrive_log_job",
        "enrichment_outbox_redrive_log",
        type_="foreignkey",
    )
    op.drop_constraint(
        "fk_enrichment_redrive_log_outbox_row",
        "enrichment_outbox_redrive_log",
        type_="foreignkey",
    )
    op.add_column(
        "enrichment_outbox_redrive_log",
        sa.Column("executed_principal", sa.String(length=255), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("enrichment_outbox_redrive_log", "executed_principal")
    op.create_foreign_key(
        "fk_enrichment_redrive_log_outbox_row",
        "enrichment_outbox_redrive_log",
        "enrichment_dispatch_outbox",
        ["outbox_row_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_enrichment_redrive_log_job",
        "enrichment_outbox_redrive_log",
        "enrichment_jobs",
        ["job_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.drop_column("enrichment_jobs", "stale_delivery_count")
    op.drop_column("enrichment_jobs", "worker_loss_count")
    op.drop_column("enrichment_dispatch_outbox", "available_at")
