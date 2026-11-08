"""Auditable operator redrive for exhausted enrichment dispatch outbox rows.

Management command (no HTTP surface, no unauthenticated endpoint):

    python -m app.ops.enrichment_redrive \
        --outbox-id 0c9a6b1e-....        # (or --job-id <enrichment job uuid>) \
        --requested-by "ops@example.test / incident-1234" \
        --reason "Broker outage 2026-11-08 14:00-14:40Z exhausted rows; \
                  broker verified healthy, redriving affected alerts"

Exit codes: 0 = redriven, 2 = refused (invalid request), 1 = error.

Semantics
---------
- ONLY ``exhausted`` outbox rows whose job is still ``pending`` can be
  redriven. Terminally completed jobs (success/skipped/error) and jobs
  currently claimed by a worker (running) are refused — a redrive must
  never resurrect finished work or double-deliver an active execution.
- The previous state and attempt count are preserved in
  enrichment_outbox_redrive_log (the outbox row itself resets attempts for
  the new redrive cycle; history lives in the log plus the worker's
  enrichment_results rows, which are never touched).
- The row flips exhausted -> pending (the partial unique index
  uq_enrichment_outbox_open_job guarantees at most one open row per job),
  so repeated redrive requests are safe: the second request is refused
  with ``not_exhausted`` and writes no second log entry.
- A meaningful reason and an identified requester are mandatory.
"""

import argparse
import getpass
import sys
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.metrics import ENRICHMENT_OUTBOX_REDRIVES
from app.db.models.enrichment import (
    EnrichmentDispatchOutbox,
    EnrichmentJob,
    EnrichmentOutboxRedriveLog,
)
from app.db.sync_session import get_sync_db

MIN_REASON_CHARS = 10


def redrive_outbox_row(
    session: Session,
    *,
    requested_by: str,
    reason: str,
    outbox_row_id: UUID | None = None,
    job_id: UUID | None = None,
) -> dict:
    """Attempt an auditable redrive of one exhausted outbox row.

    Returns {"status": "redriven", ...} or {"status": "refused", "why": ...}.
    The caller owns the transaction (commit on "redriven", rollback on
    refusal is unnecessary — refusals write nothing).
    """
    requested_by = (requested_by or "").strip()
    reason = (reason or "").strip()
    if not requested_by:
        return {"status": "refused", "why": "requested_by is required"}
    if len(reason) < MIN_REASON_CHARS:
        return {
            "status": "refused",
            "why": f"a meaningful reason of at least {MIN_REASON_CHARS} characters is required",
        }
    if (outbox_row_id is None) == (job_id is None):
        return {
            "status": "refused",
            "why": "exactly one of outbox_row_id or job_id must be provided",
        }

    # Serialize concurrent operators on the target row: the first
    # transaction to lock it performs the transition; a concurrent loser
    # waits here and then re-reads the (now changed) state and is refused
    # safely without writing a second audit row.
    if outbox_row_id is not None:
        row = session.execute(
            select(EnrichmentDispatchOutbox)
            .where(EnrichmentDispatchOutbox.id == outbox_row_id)
            .with_for_update()
        ).scalar_one_or_none()
    else:
        row = session.execute(
            select(EnrichmentDispatchOutbox)
            .where(
                EnrichmentDispatchOutbox.job_id == job_id,
                EnrichmentDispatchOutbox.state == "exhausted",
            )
            .order_by(EnrichmentDispatchOutbox.created_at.desc())
            .with_for_update()
        ).scalars().first()
    if row is None:
        return {"status": "refused", "why": "no such outbox row"}
    # Re-check AFTER taking the lock (a racing redrive may have flipped it).
    if row.state != "exhausted":
        ENRICHMENT_OUTBOX_REDRIVES.labels(outcome="refused_conflict").inc()
        return {
            "status": "refused",
            "why": f"row state is '{row.state}', only 'exhausted' rows can be redriven",
        }

    # Lock the job in the same transaction so the eligibility check cannot
    # race a worker claim (claim transitions pending -> running) or a
    # terminal transition; consistent order: outbox row first, then job.
    job = session.execute(
        select(EnrichmentJob).where(EnrichmentJob.id == row.job_id).with_for_update()
    ).scalar_one_or_none()
    if job is None:
        return {"status": "refused", "why": "job no longer exists"}
    if job.status in ("success", "skipped", "error"):
        ENRICHMENT_OUTBOX_REDRIVES.labels(outcome="refused_terminal_job").inc()
        return {
            "status": "refused",
            "why": f"job is terminally completed ({job.status}); redrive would resurrect finished work",
        }
    if job.status == "running":
        ENRICHMENT_OUTBOX_REDRIVES.labels(outcome="refused_running_job").inc()
        return {
            "status": "refused",
            "why": "job is currently claimed by a worker (running); wait for the lease to expire",
        }

    log = EnrichmentOutboxRedriveLog(
        tenant_id=row.tenant_id,
        job_id=row.job_id,
        outbox_row_id=row.id,
        requested_by=requested_by,
        reason=reason,
        previous_state=row.state,
        previous_attempts=row.attempts,
        executed_principal=_os_principal(),
    )
    session.add(log)
    row.state = "pending"
    row.attempts = 0
    row.publishing_until = None
    row.publish_claim_token = None
    # An operator redrive is a human decision: reset the automatic
    # redispatch budgets too (the audit log preserves the previous values).
    job.worker_loss_count = 0
    job.stale_delivery_count = 0
    ENRICHMENT_OUTBOX_REDRIVES.labels(outcome="redriven").inc()
    return {
        "status": "redriven",
        "outbox_row_id": str(row.id),
        "job_id": str(row.job_id),
        "previous_attempts": log.previous_attempts,
    }


def _os_principal() -> str:
    """Best-effort OS/service principal of the operator session. This is
    evidence about WHO RAN the command — it is not an authenticated
    application identity."""
    try:
        return f"{getpass.getuser()}@{__import__('socket').gethostname()}"
    except Exception:  # noqa: BLE001 - principal capture must never block a redrive
        return "unknown"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.ops.enrichment_redrive",
        description=(
            "Auditable operator redrive of an exhausted enrichment dispatch "
            "outbox row (see module docstring for semantics)."
        ),
    )
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--outbox-id", help="enrichment_dispatch_outbox.id to redrive")
    target.add_argument("--job-id", help="enrichment job id whose exhausted row to redrive")
    parser.add_argument("--requested-by", required=True, help="operator identity / incident reference")
    parser.add_argument("--reason", required=True, help="why this redrive is being performed")
    args = parser.parse_args(argv)

    try:
        with get_sync_db() as session:
            outcome = redrive_outbox_row(
                session,
                requested_by=args.requested_by,
                reason=args.reason,
                outbox_row_id=UUID(args.outbox_id) if args.outbox_id else None,
                job_id=UUID(args.job_id) if args.job_id else None,
            )
            if outcome["status"] == "redriven":
                session.commit()
            print(outcome)
            return 0 if outcome["status"] == "redriven" else 2
    except Exception as exc:  # noqa: BLE001 - CLI boundary: report and fail
        print({"status": "error", "why": str(exc)}, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
