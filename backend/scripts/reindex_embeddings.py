#!/usr/bin/env python3
"""Re-embed the alerts of a tenant under the active embedding profile.

Operational use only: the command is **not** part of an Alembic upgrade
and it is never triggered by an API request.  See
``review-artifacts/semantic-search-contract-m4-2-1/REINDEX_RUNBOOK.md``.

Examples
--------

    # How many alerts would be re-embedded?  (writes nothing)
    python scripts/reindex_embeddings.py --dry-run

    # One tenant (canary), in batches of 50, at most 500 alerts
    python scripts/reindex_embeddings.py --tenant <uuid> --batch-size 50 --limit 500

    # Every tenant, resumable: run it again until the estimate is zero
    python scripts/reindex_embeddings.py

The command is idempotent (it overwrites the existing row of an alert)
and resumable (it selects the alerts whose stored profile is not the
active one).  It never deletes a vector.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from uuid import UUID

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))

from app.core.config import get_settings  # noqa: E402
from app.core.logging import get_logger  # noqa: E402
from app.db.sync_session import get_sync_db  # noqa: E402
from app.services.embedding import active_profile  # noqa: E402
from app.services.reindex import (  # noqa: E402
    count_reindex_targets,
    plan_reindex,
    reindex_batch,
)

logger = get_logger(__name__)


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--tenant",
        type=UUID,
        default=None,
        help="limit the run to one tenant (canary)",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=100,
        help="the number of alerts per batch (default: 100)",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="the maximum number of alerts of this run (default: no limit)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="only report what would be re-embedded; write nothing",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    profile = active_profile()

    print(f"active embedding profile : {profile.profile_id}")
    print(f"provider / model          : {profile.provider} / {profile.model}")
    print(f"dimensions / preprocessing: {profile.dimensions} / {profile.prefix_policy}")

    with get_sync_db() as session:
        estimate = count_reindex_targets(
            session, profile=profile, tenant_id=args.tenant
        )
        print(f"alerts to re-embed        : {estimate}")
        if args.dry_run:
            print("dry run: nothing was written")
            return 0

        remaining = args.limit
        total_embedded = 0
        total_failed = 0
        while remaining is None or remaining > 0:
            batch_size = args.batch_size
            if remaining is not None:
                batch_size = min(batch_size, remaining)
            targets = plan_reindex(
                session,
                profile=profile,
                tenant_id=args.tenant,
                batch_size=batch_size,
            )
            if not targets:
                break
            report = reindex_batch(session, targets, profile=profile)
            total_embedded += report.embedded
            total_failed += report.failed
            print(
                f"batch: planned={report.planned} embedded={report.embedded} "
                f"failed={report.failed}"
            )
            if remaining is not None:
                remaining -= report.planned
            if report.embedded == 0:
                # Nothing could be embedded in this batch (the provider is
                # unavailable): stop instead of spinning.
                break

    print(f"embedded: {total_embedded}, failed: {total_failed}")
    if total_failed:
        logger.warning(
            "reindex_incomplete embedded=%d failed=%d", total_embedded, total_failed
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
