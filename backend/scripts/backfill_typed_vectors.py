#!/usr/bin/env python3
"""Convert the stored JSONB embeddings of one tenant into typed vectors.

Operational use only: the command is **not** part of an Alembic upgrade
and it is never triggered by an API request.  See
``docs/typed-vector-backfill-runbook.md``.

The typed column ``alert_embeddings.embedding_v`` is *additive*: the
JSONB ``vector`` column stays the canonical stored representation and the
typed column is a second representation of the same numbers.  This command
fills the typed column in for the rows that already exist -- it converts
numbers that are already stored, it never produces an embedding.

The conversion itself is **not** implemented here.  It lives in
``app.services.vector_backfill``, which owns the selection, the
classification of a stored value, the tenant-fenced conditional update,
the rejection taxonomy and the conflict classification.  This command is
the operator around it: it resolves the active profile, fences the run to
one tenant, drives the batches, commits each batch promptly, records what
happened and writes a durable report.

The command is dry-run by default.  Writing requires ``--apply`` **and**
a second argument that repeats the tenant UUID exactly **and** an explicit
``--report`` path: the report is the per-batch checkpoint of the run, and a
mutating run without one cannot be resumed and cannot be audited.

The readiness of the tenant is **not** inferred from the number of rows
this tool has converted.  It is read from the very aggregate Stage B reads
before it chooses a retrieval path (``app.vector.exact``): the tenant row
count, the active-profile row count and the active-profile typed-NULL count.
A tenant without any embedding is ``no_matches``; a tenant whose embeddings
all belong to another vector space is ``index_not_ready``; a tenant that
still holds one active-profile row without its typed vector is
``legacy_jsonb``; only a fully converted tenant is ``sql_exact``.

Examples
--------

    # What would be converted?  (writes nothing)
    python scripts/backfill_typed_vectors.py --tenant <uuid>

    # A canary: at most 500 rows are examined, in batches of 50
    python scripts/backfill_typed_vectors.py --tenant <uuid> \
        --apply --confirm-tenant <uuid> --batch-size 50 --limit 500 \
        --report /var/tmp/backfill-canary.json

    # The whole tenant, resumable from the report of the last run
    python scripts/backfill_typed_vectors.py --tenant <uuid> \
        --apply --confirm-tenant <uuid> \
        --resume-from /var/tmp/backfill-tenant.json \
        --report /var/tmp/backfill-tenant-2.json

    # A full retry: every typed-NULL row is examined again, including the
    # rows a previous run rejected (e.g. after the stored data was fixed)
    python scripts/backfill_typed_vectors.py --tenant <uuid> \
        --apply --confirm-tenant <uuid> --full-retry \
        --report /var/tmp/backfill-retry.json

Exit codes
----------

``0``
    The run did what it was asked to do: a dry run, a completed unbounded
    run (the tenant holds no typed-NULL row of the active profile any
    more), or a completed bounded (canary) run.

``1``
    The tenant is **not** fully converted, the run stalled, or an
    unexpected failure occurred.  The report says which.

``2``
    Usage error (argparse): unknown flag, missing ``--tenant``, a missing
    or mismatched ``--confirm-tenant``, a missing ``--report`` on an
    ``--apply`` run, an unusable ``--resume-from`` report.  Nothing was
    written to the database.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import socket
import sys
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.core.logging import get_logger  # noqa: E402
from app.services.embedding import active_profile  # noqa: E402
from app.services.vector_backfill import (  # noqa: E402
    REASON_BOOLEAN_COMPONENT,
    REASON_CONVERSION_FAILED,
    REASON_DIMENSION_MISMATCH,
    REASON_EMPTY_ARRAY,
    REASON_FLOAT32_OVERFLOW,
    REASON_NON_FINITE_COMPONENT,
    REASON_NON_NUMERIC_COMPONENT,
    REASON_NOT_AN_ARRAY,
    REASON_SOURCE_CHANGED,
    REASON_UNKNOWN_PROFILE_DIMENSION,
    REASON_UNSUPPORTED_DIMENSION,
    BackfillRejection,
    BackfillReport,
    backfill_batch,
    count_backfill_targets,
)
from app.vector.exact import (  # noqa: E402
    RetrievalPath,
    TenantIndexReadiness,
    build_readiness_statement,
    rows_to_readiness,
    select_path,
)

logger = get_logger(__name__)

#: The version of the report format.  A reader that does not know the
#: version must refuse the document rather than guess.
#:
#: Version 2 differs from version 1 in two ways that matter for a
#: *resumed* run:
#:
#: * the report carries an explicit ``resume`` block that states whether
#:   the rejected-row ID inventory is **complete**, and
#: * the rejected-row ID inventory is no longer truncated -- the cap
#:   applies to the human-readable rejection/conflict *details* only.
#:
#: A version 1 report therefore cannot be resumed: it cannot prove that
#: its exclusion inventory is complete.  The tool refuses it and names
#: ``--full-retry`` as the recovery path.
REPORT_SCHEMA_VERSION = 2

#: The name of the tool, as it appears in the report.
TOOL_NAME = "backfill_typed_vectors"

#: The run finished and did what it was asked to do.
EXIT_OK = 0
#: The tenant is not converted, the run stalled, or something failed.
EXIT_INCOMPLETE = 1
#: A usage error.  Nothing was written.
EXIT_USAGE = 2

#: The default number of rows per batch.  One transaction per batch.
DEFAULT_BATCH_SIZE = 100

#: The default bound on the number of rejection/conflict entries the
#: report carries.  The run itself is never bounded by it.
DEFAULT_MAX_REPORT_ENTRIES = 1000

#: The two reasons whose free-text detail can embed **stored content**:
#: the database's error message of a failed conversion can quote the
#: rejected text, and the message of a non-finite component names the
#: offending literal.  Their detail is withheld from the report.
_DETAIL_IS_UNSAFE = frozenset({REASON_CONVERSION_FAILED, REASON_NON_FINITE_COMPONENT})

#: The reasons whose free-text detail is generated from counts, indices
#: and type names only.  The detail of those reasons can be published as
#: it is.
_DETAIL_IS_SAFE = frozenset(
    {
        REASON_NOT_AN_ARRAY,
        REASON_EMPTY_ARRAY,
        REASON_BOOLEAN_COMPONENT,
        REASON_NON_NUMERIC_COMPONENT,
        REASON_FLOAT32_OVERFLOW,
        REASON_DIMENSION_MISMATCH,
        REASON_UNSUPPORTED_DIMENSION,
        REASON_UNKNOWN_PROFILE_DIMENSION,
        REASON_SOURCE_CHANGED,
    }
)

#: A decimal literal.  No safe detail of the service contains one, so a
#: detail that does is withheld as well.
_FLOAT_LITERAL = re.compile(r"\d+\.\d+")


# ---------------------------------------------------------------------------
# The run
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RunOptions:
    """Everything one run needs, resolved and validated."""

    tenant_id: UUID
    profile_id: str
    profile: dict[str, Any]
    batch_size: int
    limit: int | None
    apply: bool
    report_path: Path | None
    resume_from: Path | None
    full_retry: bool
    max_report_entries: int
    #: The rows a resumed run must not examine again, as
    #: ``(alert_embeddings_id, reason)`` pairs.
    prior_rejections: tuple[tuple[UUID, str], ...] = ()


@dataclass
class RunResult:
    """The outcome of one run."""

    exit_code: int
    outcome: str
    report: dict[str, Any] = field(default_factory=dict)


class UsageError(Exception):
    """The run must not start (a usage error, nothing was written)."""


class ReportDurabilityError(OSError):
    """The report was replaced, but its durability could not be confirmed.

    The replacement of the report file is atomic, and the *contents* of
    the new file are on disk once the file itself has been ``fsync``-ed.
    What makes the replacement survive a crash of the **machine** is a
    further ``fsync`` of the **directory** that holds the file: only
    then is the new directory entry itself durable.

    When that directory sync cannot be completed, the report *is* on
    disk -- the atomic replacement already happened -- but the operator
    cannot be told that it will still be there after a power loss.  This
    error says exactly that, and nothing more: it does **not** claim
    that the report is absent, and it does **not** claim that the
    replacement was rolled back.
    """


# ---------------------------------------------------------------------------
# The report
# ---------------------------------------------------------------------------


def _safe_detail(rejection: BackfillRejection) -> tuple[str | None, bool]:
    """The detail of a rejection, and whether it had to be withheld.

    The report must never contain vector contents.  The detail of the
    service is generated from counts, indices and type names for all but
    two reasons; for those two it can quote stored content and is
    therefore withheld.  The check is a belt-and-braces one: a detail that
    carries a quoted literal or a decimal literal is withheld as well,
    whatever its reason is.
    """
    detail = (rejection.detail or "").strip()
    if not detail:
        return None, False
    if rejection.reason in _DETAIL_IS_UNSAFE:
        return None, True
    if rejection.reason not in _DETAIL_IS_SAFE:
        return None, True
    if "'" in detail or '"' in detail or _FLOAT_LITERAL.search(detail):
        return None, True
    return detail, False


def _rejection_entry(rejection: BackfillRejection, batch_index: int) -> dict[str, Any]:
    """One rejection or conflict as the report carries it."""
    detail, redacted = _safe_detail(rejection)
    return {
        "alert_embeddings_id": str(rejection.alert_embeddings_id),
        "tenant_id": str(rejection.tenant_id),
        "alert_id": str(rejection.alert_id),
        "model_name": rejection.model_name,
        "reason": rejection.reason,
        "observed_dims": rejection.observed_dims,
        "expected_dims": rejection.expected_dims,
        "detail": detail,
        "detail_redacted": redacted,
        "batch": batch_index,
    }


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _timestamp(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _redacted_database_target() -> str | None:
    """The database the run talked to, without its credentials.

    The application's own redacted URL is used: the password is hidden by
    the settings, so the report names the target without leaking a secret.
    """
    try:
        from app.core.config import get_settings

        return get_settings().redacted_database_url_sync
    except Exception:  # noqa: BLE001 - the report must never fail the run
        return None


def _readiness_block(
    readiness: TenantIndexReadiness | None,
    path: RetrievalPath | None,
) -> dict[str, Any] | None:
    """The readiness of the tenant, as Stage B reads it.

    The three counts are the ones Stage B's aggregate produces, and the
    path is the one Stage B's ``select_path`` chooses from them.  The
    tool does **not** derive the path from the number of rows it has
    converted: "no rows of the active profile are missing their typed
    vector" is a different statement from "this tenant is served by the
    exact SQL path", and only the second one is an answer an operator
    can act on.

    ``None`` means the readiness could not be read at all -- the run
    reports the failure separately, and a reader must not mistake a
    missing readiness for a converted tenant.
    """
    if readiness is None or path is None:
        return None
    return {
        "total_rows": readiness.total_rows,
        "profile_rows": readiness.profile_rows,
        "profile_typed_null_rows": readiness.profile_typed_null_rows,
        "is_empty": readiness.is_empty,
        "has_current_profile": readiness.has_current_profile,
        "requires_legacy_path": readiness.requires_legacy_path,
        "retrieval_path": path.value,
    }


def _build_report(
    *,
    options: RunOptions,
    run_id: str,
    started_at: datetime,
    finished_at: datetime | None,
    outcome: str,
    stop_reason: str,
    error: str | None,
    batches: list[dict[str, Any]],
    totals: dict[str, Any],
    rejections: list[dict[str, Any]],
    conflicts: list[dict[str, Any]],
    excluded_row_ids: list[str],
    initial_estimate: int,
    initial_estimate_excluding: int,
    remaining: int | None,
    readiness: TenantIndexReadiness | None,
    retrieval_path: RetrievalPath | None,
    requested_scope_complete: bool,
    final: bool,
) -> dict[str, Any]:
    """The report as plain data.

    Every key is distinct: the counters stay numbers and the detailed
    rows stay lists, so a consumer never has to guess which of the two a
    key holds.

    The ``resume`` block is the part a *resumed* run depends on: it
    states, explicitly, whether the rejected-row ID inventory -- the
    exclusion set a resume inherits -- is complete.  The human-readable
    rejection and conflict **details** are capped; the ID inventory is
    not, because a truncated exclusion set is a silently forgotten
    rejection.  The two truncations are therefore reported separately and
    never conflated.
    """
    details_truncated = len(rejections) > options.max_report_entries
    conflicts_truncated = len(conflicts) > options.max_report_entries
    return {
        "schema_version": REPORT_SCHEMA_VERSION,
        "tool": TOOL_NAME,
        "run": {
            "run_id": run_id,
            "started_at": _timestamp(started_at),
            "finished_at": _timestamp(finished_at) if finished_at else None,
            "duration_seconds": (
                round((finished_at - started_at).total_seconds(), 3)
                if finished_at
                else None
            ),
            "mode": "apply" if options.apply else "dry_run",
            "final": final,
            "host": socket.gethostname(),
            "python_version": sys.version.split()[0],
            "database_target": _redacted_database_target(),
        },
        "scope": {
            "tenant_id": str(options.tenant_id),
            "profile_id": options.profile_id,
            "profile": options.profile,
            "dimensions": options.profile.get("dimensions"),
            "batch_size": options.batch_size,
            "limit": options.limit,
            "resume_from": str(options.resume_from) if options.resume_from else None,
            "full_retry": options.full_retry,
        },
        "estimate": {
            "initial_typed_null_rows": initial_estimate,
            "initial_typed_null_rows_excluding_prior_rejections": initial_estimate_excluding,
        },
        "batches": batches,
        "totals": totals,
        "rejections": rejections[: options.max_report_entries],
        "conflicts": conflicts[: options.max_report_entries],
        # The authoritative exclusion inventory of a resumed run.  It is
        # **not** capped: a truncated exclusion set is a silently
        # forgotten rejection, and the run that inherits it would
        # examine those rows again.  The cap applies to the
        # human-readable details above, which carry the reasons.
        "rejected_row_ids": list(excluded_row_ids),
        "rejections_truncated": details_truncated,
        "conflicts_truncated": conflicts_truncated,
        "rejected_row_ids_truncated": False,
        "readiness": _readiness_block(readiness, retrieval_path),
        "resume": {
            # The completeness of the exclusion inventory, stated
            # explicitly so that a reader never has to infer it from a
            # truncation flag that may itself be missing.
            "rejected_row_ids_complete": True,
            "rejected_row_ids_recorded": len(excluded_row_ids),
            "rejected_row_ids_total": len(excluded_row_ids),
            # The truncation of the *details* is a separate fact: it
            # does not make the ID inventory incomplete.
            "rejections_detail_truncated": details_truncated,
            "conflicts_detail_truncated": conflicts_truncated,
        },
        "remaining_typed_null_rows": remaining,
        # "Fully converted" is a statement about the **retrieval path**,
        # not about the number of rows this tool converted.  A tenant
        # without any embedding has no typed-NULL row either, and a
        # tenant whose embeddings all belong to another vector space has
        # none either -- neither of them is served by the exact SQL
        # path, and neither of them may be reported as converted.
        "tenant_fully_converted": (
            retrieval_path is RetrievalPath.EXACT_SQL
            if retrieval_path is not None
            else None
        ),
        "requested_scope_complete": requested_scope_complete,
        "outcome": outcome,
        "stop_reason": stop_reason,
        "error": error,
    }


def _report_write_error(exc: BaseException) -> str:
    """The message of a failed report write.

    A **durability** failure is not a "the report is missing" failure:
    the atomic replacement already happened, and the only thing that
    could not be confirmed is that the new name survives a crash of the
    machine.  The message says exactly that.  It never claims the
    checkpoint was rolled back -- a report that is on disk but whose
    durability is unknown is still evidence, and the operator has to be
    told that it is there.
    """
    if isinstance(exc, ReportDurabilityError):
        return (
            "the report was written but its durability could not be "
            f"confirmed: {exc}"
        )
    return f"the report could not be written: {exc}"


def write_report_atomic(path: Path, report: dict[str, Any]) -> Path:
    """Write the report to ``path``, replacing it atomically.

    The document is written to a temporary file **in the same directory**
    (so the replacement happens on the same filesystem), flushed,
    ``fsync``-ed and only then moved into place with :func:`os.replace`,
    which is atomic.  A reader therefore sees either the previous document
    or the new one -- never a half-written one.

    The **directory** is ``fsync``-ed afterwards, so the replacement
    itself survives a crash of the machine, not only a crash of the
    process: the file's contents being durable and the directory entry
    being durable are two different things, and only the second one makes
    the *name* of the file survive a power loss.

    That directory sync is part of the guarantee, so a directory that
    cannot be opened for it, or an ``fsync`` of it that fails, is
    **surfaced** rather than swallowed: a silent success would claim a
    durability this write did not achieve.  When the failure happens the
    replacement has already happened, so the error says precisely that --
    the report was replaced, but its durability could not be confirmed.
    It does not claim that the report is absent, and it does not claim
    that the replacement was undone.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle_fd, temporary_name = tempfile.mkstemp(
        dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp"
    )
    try:
        with os.fdopen(handle_fd, "w", encoding="utf-8") as handle:
            json.dump(report, handle, indent=2, sort_keys=True, default=str)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_name, path)
    except BaseException:
        # A failure *before* the replacement leaves the temporary file
        # behind; it is removed here.  A failure after the replacement
        # cannot happen in this block -- the replacement is its last
        # statement -- so the temporary file is never removed after it
        # has become the report.
        try:
            os.unlink(temporary_name)
        except OSError:
            pass
        raise
    try:
        directory_fd = os.open(str(path.parent), os.O_RDONLY)
    except OSError as exc:
        raise ReportDurabilityError(
            f"the report {path} was replaced, but its directory "
            f"{path.parent} could not be opened for the required directory "
            f"sync, so the durability of the replacement could not be "
            f"confirmed: {exc}"
        ) from exc
    try:
        os.fsync(directory_fd)
    except OSError as exc:
        raise ReportDurabilityError(
            f"the report {path} was replaced, but its directory "
            f"{path.parent} could not be fsync-ed, so the durability of the "
            f"replacement could not be confirmed: {exc}"
        ) from exc
    finally:
        try:
            os.close(directory_fd)
        except OSError:
            # The sync has already been attempted; a failing close must
            # not mask its outcome.
            pass
    return path


# ---------------------------------------------------------------------------
# The arguments
# ---------------------------------------------------------------------------


def _parse_args(argv: list[str] | None = None) -> tuple[argparse.ArgumentParser, argparse.Namespace]:
    parser = argparse.ArgumentParser(
        description=(
            "Convert the stored JSONB embeddings of one tenant into the typed "
            "vector column.  Dry-run by default; writing requires --apply and "
            "a second argument that repeats the tenant UUID."
        )
    )
    parser.add_argument(
        "--tenant",
        type=UUID,
        required=True,
        help="the tenant to convert (required; there is no all-tenants mode)",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="actually write; requires --confirm-tenant",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="only report what would be converted; writes nothing (the default)",
    )
    parser.add_argument(
        "--confirm-tenant",
        type=UUID,
        default=None,
        help="must be exactly the --tenant UUID; required with --apply",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=DEFAULT_BATCH_SIZE,
        help=f"the number of rows per batch (default: {DEFAULT_BATCH_SIZE})",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help=(
            "the maximum number of rows this run examines (the canary bound; "
            "default: no limit)"
        ),
    )
    parser.add_argument(
        "--report",
        type=Path,
        default=None,
        help=(
            "where the JSON report is written, atomically; REQUIRED with "
            "--apply, because the report is the per-batch checkpoint of the "
            "run"
        ),
    )
    parser.add_argument(
        "--resume-from",
        type=Path,
        default=None,
        help=(
            "continue from a previous report: the rows it rejected are not "
            "examined again; a checkpoint whose excluded-row inventory is not "
            "known to be complete is refused"
        ),
    )
    parser.add_argument(
        "--full-retry",
        action="store_true",
        help=(
            "examine every typed-NULL row again, including the rows a "
            "previous run rejected (mutually exclusive with --resume-from)"
        ),
    )
    parser.add_argument(
        "--max-report-entries",
        type=int,
        default=DEFAULT_MAX_REPORT_ENTRIES,
        help=(
            "the maximum number of rejection/conflict entries the report "
            f"carries (default: {DEFAULT_MAX_REPORT_ENTRIES})"
        ),
    )
    return parser, parser.parse_args(argv)


def _validate_args(args: argparse.Namespace, parser: argparse.ArgumentParser) -> None:
    """Refuse an unsafe or contradictory invocation before anything happens.

    ``parser.error`` exits with the argparse convention (2), which is the
    tool's usage code: nothing has been written at this point.
    """
    if args.apply and args.dry_run:
        parser.error("--apply and --dry-run contradict each other")
    if args.batch_size <= 0:
        parser.error("--batch-size must be positive")
    if args.limit is not None and args.limit <= 0:
        parser.error("--limit must be positive")
    if args.max_report_entries <= 0:
        parser.error("--max-report-entries must be positive")
    if args.resume_from is not None and args.full_retry:
        parser.error("--resume-from and --full-retry contradict each other")
    if args.apply:
        if args.confirm_tenant is None:
            parser.error(
                "--apply requires --confirm-tenant with exactly the --tenant UUID"
            )
        if args.confirm_tenant != args.tenant:
            parser.error(
                f"--confirm-tenant {args.confirm_tenant} does not match "
                f"--tenant {args.tenant}"
            )
        if args.report is None:
            # The report is the per-batch checkpoint of a mutating run:
            # it is what a crashed run leaves behind, what a resume reads
            # and what the operator audits afterwards.  A mutating run
            # without it cannot be resumed and cannot be audited, so it
            # is refused -- here, before a database session is opened
            # and before anything is written.
            parser.error(
                "--apply requires --report <path>: the report is the per-batch "
                "checkpoint of the run, the hand-over to --resume-from and the "
                "audit trail of what was written"
            )


# ---------------------------------------------------------------------------
# The resume report
# ---------------------------------------------------------------------------


def _resume_is_unsafe(path: Path, reason: str) -> UsageError:
    """The error of a checkpoint that cannot be resumed safely.

    The message names the reason, states that nothing was written, and
    names the recovery path.  ``--full-retry`` is the recovery path on
    purpose: it is the mode that examines every typed-NULL row again,
    including the rows a previous run rejected, so it does not depend on
    an exclusion inventory at all.
    """
    return UsageError(
        f"the resume report {path} cannot be used: {reason}. The rejected-row "
        "ID inventory of the checkpoint is therefore not known to be complete, "
        "and a resume that silently forgot rejected rows would examine them "
        "again. Nothing was written to the database. Recover with --full-retry "
        "(it re-examines every typed-NULL row, including the rows a previous "
        "run rejected, and needs no exclusion inventory), or resume from a "
        "checkpoint whose inventory is complete."
    )


def _validate_resume_inventory(path: Path, document: dict[str, Any]) -> None:
    """Refuse a checkpoint whose exclusion inventory is not known to be complete.

    The exclusion inventory of a resumed run is the set of rows the
    previous run rejected.  If that set is incomplete, the resumed run
    silently examines the forgotten rows again -- it does not corrupt
    anything, but it re-does work the operator was told had been done,
    and the rejection it produces may differ from the original one.  The
    safe behaviour is therefore to refuse the checkpoint.

    The check is fail-closed in both directions: a checkpoint that says
    its inventory is incomplete is refused, and a checkpoint that does
    **not** say anything about completeness is refused as well -- an
    unknown inventory is not a complete inventory.

    The human-readable rejection and conflict **details** are a separate
    thing: they are capped, and their truncation says nothing about the
    completeness of the ID inventory.  A checkpoint whose details are
    truncated but whose ID inventory is complete is therefore accepted.

    The **IDs** themselves are checked as well.  A length counter cannot
    tell a complete inventory from one in which a duplicate stands in
    place of a missing ID: both have the same length.  A checkpoint whose
    inventory carries a malformed ID, or the same ID twice, therefore
    cannot be trusted either, and is refused the same way.
    """
    metadata = document.get("resume")
    if not isinstance(metadata, dict):
        raise _resume_is_unsafe(
            path,
            "it carries no 'resume' block, so the completeness of the "
            "excluded-row inventory cannot be established",
        )

    complete = metadata.get("rejected_row_ids_complete")
    if not isinstance(complete, bool):
        raise _resume_is_unsafe(
            path,
            "its 'resume.rejected_row_ids_complete' flag is missing or is not "
            "a boolean, so the completeness of the excluded-row inventory "
            "cannot be established",
        )
    if not complete:
        raise _resume_is_unsafe(
            path,
            "its 'resume.rejected_row_ids_complete' flag is false: the "
            "excluded-row inventory of the checkpoint is truncated",
        )

    recorded = metadata.get("rejected_row_ids_recorded")
    total = metadata.get("rejected_row_ids_total")
    if not isinstance(recorded, int) or isinstance(recorded, bool):
        raise _resume_is_unsafe(
            path,
            "its 'resume.rejected_row_ids_recorded' counter is missing or is "
            "not an integer, so the completeness of the excluded-row "
            "inventory cannot be established",
        )
    if not isinstance(total, int) or isinstance(total, bool):
        raise _resume_is_unsafe(
            path,
            "its 'resume.rejected_row_ids_total' counter is missing or is not "
            "an integer, so the completeness of the excluded-row inventory "
            "cannot be established",
        )
    if recorded != total:
        raise _resume_is_unsafe(
            path,
            f"its excluded-row inventory is inconsistent: it reports "
            f"{recorded} recorded row ids and {total} row ids in total",
        )

    inventory = document.get("rejected_row_ids")
    if not isinstance(inventory, list):
        raise _resume_is_unsafe(
            path,
            "it carries no 'rejected_row_ids' list, so the excluded-row "
            "inventory cannot be established",
        )
    if len(inventory) != recorded:
        raise _resume_is_unsafe(
            path,
            f"its excluded-row inventory is inconsistent: it reports {recorded} "
            f"recorded row ids but the list holds {len(inventory)}",
        )

    # The IDs must be usable before the inventory is used for anything.
    #
    # The length counters above cannot tell a complete inventory from one
    # in which a duplicate stands in place of a missing ID: both have the
    # same length, so a checkpoint that lost one row and repeated another
    # would pass the count check.  The resumed run would then exclude a
    # row that was never rejected and forget the one that was -- exactly
    # the "checkpoint that lies" this check refuses.
    #
    # Every ID is therefore parsed, and normalised to its canonical form
    # before the duplicate check: "6BA7B810-...", "{6ba7b810-...}" and
    # "urn:uuid:6ba7b810-..." are one UUID written three ways, and a
    # checkpoint that lists one of them twice is a checkpoint with a
    # duplicate.
    canonical_ids: dict[str, str] = {}
    for index, entry in enumerate(inventory):
        if not isinstance(entry, str):
            raise _resume_is_unsafe(
                path,
                f"its excluded-row inventory holds a row id that is not a "
                f"string at position {index} (it is a "
                f"{type(entry).__name__}), so the excluded-row inventory "
                f"cannot be established",
            )
        try:
            canonical = str(UUID(entry))
        except (ValueError, TypeError, AttributeError) as exc:
            raise _resume_is_unsafe(
                path,
                f"its excluded-row inventory holds an invalid row id "
                f"{entry!r} at position {index}, so the excluded-row "
                f"inventory cannot be established",
            ) from exc
        first_seen = canonical_ids.get(canonical)
        if first_seen is not None:
            raise _resume_is_unsafe(
                path,
                f"its excluded-row inventory holds the duplicate row id "
                f"{canonical} at position {index} (it was already listed as "
                f"{first_seen!r}), so the excluded-row inventory cannot be "
                f"established",
            )
        canonical_ids[canonical] = entry

    # The legacy truncation flag is still honoured: a checkpoint that
    # says its inventory was truncated is refused even when the newer
    # metadata claims the opposite.  Two statements that disagree mean
    # the checkpoint cannot be trusted.
    legacy_flag = document.get("rejected_row_ids_truncated")
    if legacy_flag is True:
        raise _resume_is_unsafe(
            path,
            "its 'rejected_row_ids_truncated' flag is true, so the "
            "excluded-row inventory of the checkpoint is truncated",
        )


def _load_resume_rejections(
    path: Path,
    *,
    tenant_id: UUID,
    profile_id: str,
) -> tuple[tuple[UUID, str], ...]:
    """The rows a previous report rejected.

    The report is checked against the requested scope before it is used:
    a resume report of another tenant, or of another profile, is refused.
    A report that cannot be read or understood is refused as well -- the
    tool never guesses what a damaged report meant.

    The check of the exclusion inventory is the strictest of them: a
    checkpoint whose inventory is not known to be complete is refused,
    because a resume that silently forgot rejected rows would examine
    them again.
    """
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise UsageError(f"the resume report {path} cannot be read: {exc}") from exc
    try:
        document = json.loads(raw)
    except ValueError as exc:
        raise UsageError(f"the resume report {path} is not valid JSON: {exc}") from exc
    if not isinstance(document, dict):
        raise UsageError(f"the resume report {path} is not a JSON object")
    version = document.get("schema_version")
    if version != REPORT_SCHEMA_VERSION:
        if isinstance(version, int) and version < REPORT_SCHEMA_VERSION:
            raise _resume_is_unsafe(
                path,
                f"it has schema version {version}, and a report of that version "
                "carries no completeness metadata for its excluded-row "
                "inventory",
            )
        raise UsageError(
            f"the resume report {path} has schema version {version!r}, "
            f"this tool speaks version {REPORT_SCHEMA_VERSION}"
        )
    scope = document.get("scope")
    if not isinstance(scope, dict):
        raise UsageError(f"the resume report {path} has no scope")
    if scope.get("tenant_id") != str(tenant_id):
        raise UsageError(
            f"the resume report {path} belongs to tenant "
            f"{scope.get('tenant_id')!r}, not to {tenant_id}"
        )
    if scope.get("profile_id") != profile_id:
        raise UsageError(
            f"the resume report {path} belongs to profile "
            f"{scope.get('profile_id')!r}, not to {profile_id!r}"
        )

    # The completeness of the exclusion inventory, before the inventory
    # is used for anything at all.
    _validate_resume_inventory(path, document)

    # The reasons are a courtesy: the *set* comes from the authoritative
    # inventory, the detail lists only tell the operator why a row was
    # rejected.
    reasons_by_id: dict[str, str] = {}
    for entry in document.get("rejections", []) or []:
        if not isinstance(entry, dict):
            continue
        row_id = entry.get("alert_embeddings_id")
        if isinstance(row_id, str):
            reasons_by_id[row_id] = str(entry.get("reason") or "rejected_by_an_earlier_run")

    excluded: list[tuple[UUID, str]] = []
    for row_id in document.get("rejected_row_ids", []) or []:
        reason = reasons_by_id.get(row_id, "rejected_by_an_earlier_run")
        try:
            excluded.append((UUID(row_id), reason))
        except (ValueError, TypeError, AttributeError) as exc:
            # The inventory was already validated above, so this is a
            # belt-and-braces path.  It must still produce a deliberate
            # usage error -- a non-string ID makes ``UUID`` raise
            # ``AttributeError`` or ``TypeError``, and an incidental
            # traceback is not an acceptable answer to an operator whose
            # checkpoint is damaged.
            raise _resume_is_unsafe(
                path,
                f"it holds an invalid row id {row_id!r}, so the excluded-row "
                f"inventory cannot be established",
            ) from exc
    return tuple(excluded)


# ---------------------------------------------------------------------------
# The run
# ---------------------------------------------------------------------------


def _default_session_factory():
    """The synchronous session factory of the application.

    It is imported lazily so that the argument checks of the command do
    not build an engine before the operator has confirmed the scope.
    """
    from app.db.sync_session import SyncSessionLocal

    return SyncSessionLocal


@contextmanager
def _read_session(factory):
    """A short read-only session."""
    session = factory()
    try:
        yield session
    finally:
        session.close()


def _count_selectable(factory, *, profile_id: str, tenant_id: UUID, excluded) -> int:
    """The rows this run may still examine.

    The count is a plain ``SELECT``: it takes no lock, so it sees every
    row -- including the rows another transaction holds locked.  A count
    that is greater than zero while the selection returns nothing is
    therefore the exact signature of "every remaining row is locked by
    another transaction".
    """
    with _read_session(factory) as session:
        return count_backfill_targets(
            session,
            profile_id=profile_id,
            tenant_id=tenant_id,
            exclude_ids=[row_id for row_id, _reason in excluded],
        )


def _run_batch(
    factory,
    *,
    tenant_id: UUID,
    profile_id: str,
    batch_size: int,
    exclude: list[tuple[UUID, str]],
) -> tuple[BackfillReport | None, Exception | None]:
    """Convert one batch in its own transaction.

    The session is committed promptly and closed before the caller opens
    the next one.  A batch that fails unexpectedly is rolled back and the
    failure is returned: the run stops rather than retrying a failing
    batch in a loop.
    """
    session = factory()
    try:
        report = backfill_batch(
            session,
            profile_id=profile_id,
            tenant_id=tenant_id,
            batch_size=batch_size,
            exclude=exclude,
        )
        session.commit()
        return report, None
    except Exception as exc:  # noqa: BLE001 - the failure is reported, not swallowed
        try:
            session.rollback()
        except Exception as rollback_error:  # noqa: BLE001 - the connection may be gone
            logger.debug("the rollback of a failed batch failed: %s", rollback_error)
        return None, exc
    finally:
        try:
            session.close()
        except Exception as close_error:  # noqa: BLE001 - closing must not mask the result
            logger.debug("closing a batch session failed: %s", close_error)


def _read_readiness(
    factory,
    *,
    tenant_id: UUID,
    profile_id: str,
) -> tuple[TenantIndexReadiness, RetrievalPath]:
    """The readiness of the tenant, read exactly as Stage B reads it.

    The statement, the aggregate and the decision all come from
    ``app.vector.exact``: the very same builder the asynchronous route
    and the synchronous store use.  A parallel implementation here would
    be a second definition of "is this tenant ready", and two
    definitions drift.
    """
    with _read_session(factory) as session:
        readiness = rows_to_readiness(
            session.execute(
                build_readiness_statement(tenant_id, profile_id)
            ).one()
        )
    return readiness, select_path(readiness)


def execute(
    options: RunOptions,
    *,
    session_factory=None,
) -> RunResult:
    """Run the conversion and build the report."""
    if options.apply and options.report_path is None:
        # The same safeguard the command line enforces, kept here so
        # that the check cannot be bypassed by a caller of the module.
        # It happens before a session is opened.
        raise UsageError(
            "--apply requires a report path: the report is the per-batch "
            "checkpoint of the run, the hand-over to --resume-from and the "
            "audit trail of what was written"
        )
    factory = session_factory or _default_session_factory()
    run_id = str(uuid4())
    started_at = _utc_now()

    excluded: list[tuple[UUID, str]] = list(options.prior_rejections)
    batches: list[dict[str, Any]] = []
    rejections: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []
    excluded_row_ids: list[str] = [str(row_id) for row_id, _reason in excluded]

    rows_examined = 0
    rows_converted = 0
    rows_rejected = 0
    rows_conflicted = 0
    stop_reason = ""
    error: str | None = None
    requested_scope_complete = False
    remaining: int | None = None
    readiness: TenantIndexReadiness | None = None
    retrieval_path: RetrievalPath | None = None

    with _read_session(factory) as session:
        initial_estimate = count_backfill_targets(
            session, profile_id=options.profile_id, tenant_id=options.tenant_id
        )
        initial_estimate_excluding = count_backfill_targets(
            session,
            profile_id=options.profile_id,
            tenant_id=options.tenant_id,
            exclude_ids=[row_id for row_id, _reason in excluded],
        )

    def current_report(
        outcome: str,
        *,
        final: bool,
        finished_at: datetime | None = None,
    ) -> dict[str, Any]:
        return _build_report(
            options=options,
            run_id=run_id,
            started_at=started_at,
            finished_at=finished_at,
            outcome=outcome,
            stop_reason=stop_reason,
            error=error,
            batches=batches,
            totals={
                "batches": len(batches),
                "rows_examined": rows_examined,
                "rows_converted": rows_converted,
                "rows_rejected": rows_rejected,
                "rows_conflicted": rows_conflicted,
                "excluded_row_ids": len(excluded_row_ids),
            },
            rejections=rejections,
            conflicts=conflicts,
            excluded_row_ids=excluded_row_ids,
            initial_estimate=initial_estimate,
            initial_estimate_excluding=initial_estimate_excluding,
            remaining=remaining,
            readiness=readiness,
            retrieval_path=retrieval_path,
            requested_scope_complete=requested_scope_complete,
            final=final,
        )

    def write_checkpoint(outcome: str, *, final: bool = False) -> dict[str, Any]:
        """Write the report and return it.

        The report is written after every batch, so a crash leaves the
        newest checkpoint on disk.  The final write adds the
        authoritative remaining count and the outcome.
        """
        document = current_report(
            outcome,
            final=final,
            finished_at=_utc_now() if final else None,
        )
        if options.report_path is not None:
            write_report_atomic(options.report_path, document)
        return document

    if not options.apply:
        stop_reason = "dry_run"
        requested_scope_complete = True
        # A dry run changes nothing, so the estimate *is* the number of
        # rows that would remain unconverted.
        remaining = initial_estimate
        # The readiness of the tenant, read the way Stage B reads it.
        try:
            readiness, retrieval_path = _read_readiness(
                factory,
                tenant_id=options.tenant_id,
                profile_id=options.profile_id,
            )
        except Exception as exc:  # noqa: BLE001 - the failure is reported
            error = (
                f"the readiness could not be read: {type(exc).__name__}: {exc}"
            ).split("\n")[0][:500]
            stop_reason = "readiness_read_failed"
        try:
            document = write_checkpoint("dry_run", final=True)
        except Exception as exc:  # noqa: BLE001 - the failure is reported
            # The checkpoint of a dry run can fail exactly like the
            # checkpoint of an apply: the report is written, the
            # replacement happens, and the directory sync can still fail
            # afterwards.  The failure is reported the same way it is in
            # apply mode, and it does not escape as a traceback.
            #
            # The document is built in memory, so the failure can be
            # returned without repeating the filesystem operation that
            # just failed -- a second attempt would fail the same way
            # and would hide the original failure.
            report_error = _report_write_error(exc)
            if error is None:
                error = report_error
            else:
                # An earlier failure -- the readiness read -- is not
                # lost: both are reported.
                error = f"{error}; then the report write failed: {report_error}"
            stop_reason = "report_write_failed"
            document = current_report("failed", final=True, finished_at=_utc_now())
        return RunResult(
            exit_code=EXIT_INCOMPLETE if error else EXIT_OK,
            outcome="failed" if error else "dry_run",
            report=document,
        )

    batch_index = 0
    while True:
        if options.limit is not None and rows_examined >= options.limit:
            stop_reason = "limit_reached"
            break

        batch_size = options.batch_size
        if options.limit is not None:
            batch_size = min(batch_size, options.limit - rows_examined)

        batch_started = _utc_now()
        # The rows this run may still examine, counted before the batch.
        # The count takes no lock, so it sees every remaining row -- the
        # locked ones included.  It is what tells "there is nothing left"
        # apart from "everything that is left is locked by somebody else".
        selectable = _count_selectable(
            factory,
            profile_id=options.profile_id,
            tenant_id=options.tenant_id,
            excluded=excluded,
        )
        if selectable == 0:
            stop_reason = "no_convertible_rows_remain"
            requested_scope_complete = True
            break

        report, failure = _run_batch(
            factory,
            tenant_id=options.tenant_id,
            profile_id=options.profile_id,
            batch_size=batch_size,
            exclude=excluded,
        )
        batch_finished = _utc_now()

        if failure is not None:
            error = f"{type(failure).__name__}: {failure}".split("\n")[0][:500]
            stop_reason = "transaction_error"
            logger.error(
                "typed_vector_backfill_batch_failed tenant=%s batch=%d error=%s",
                options.tenant_id,
                batch_index + 1,
                error,
            )
            break

        if report is None:  # pragma: no cover - the two are exclusive
            error = "the batch produced no report"
            stop_reason = "transaction_error"
            break

        batch_index += 1
        rows_examined += report.planned
        rows_converted += report.converted
        rows_rejected += report.rejected
        rows_conflicted += report.conflicts

        for rejection in report.rejections:
            entry = _rejection_entry(rejection, batch_index)
            if rejection.reason == REASON_SOURCE_CHANGED:
                conflicts.append(entry)
            else:
                rejections.append(entry)
            # The row is excluded from the rest of this run: a malformed
            # row must not consume a batch slot of every following batch.
            excluded.append((rejection.alert_embeddings_id, rejection.reason))
            excluded_row_ids.append(str(rejection.alert_embeddings_id))

        batches.append(
            {
                "index": batch_index,
                "planned": report.planned,
                "converted": report.converted,
                "rejected": report.rejected,
                "conflicts": report.conflicts,
                "reason_counts": report.reason_counts(),
                "excluded_row_ids": len(excluded_row_ids),
                "started_at": _timestamp(batch_started),
                "finished_at": _timestamp(batch_finished),
                "duration_seconds": round(
                    (batch_finished - batch_started).total_seconds(), 3
                ),
            }
        )

        logger.info(
            "typed_vector_backfill_batch tenant=%s batch=%d planned=%d converted=%d "
            "rejected=%d conflicts=%d",
            options.tenant_id,
            batch_index,
            report.planned,
            report.converted,
            report.rejected,
            report.conflicts,
        )

        if report.planned == 0:
            # The batch selected nothing although the count said that
            # there was something to select: every remaining row is locked
            # by another transaction.
            stop_reason = "no_progress_rows_locked"
            logger.warning(
                "typed_vector_backfill_no_progress tenant=%s locked_rows=%d "
                "-- every remaining row is locked by another transaction",
                options.tenant_id,
                selectable,
            )
            break

        if report.converted == 0:
            logger.warning(
                "typed_vector_backfill_batch_without_conversion tenant=%s batch=%d "
                "rejected=%d conflicts=%d",
                options.tenant_id,
                batch_index,
                report.rejected,
                report.conflicts,
            )

        # The checkpoint of this batch: a crash from here on leaves it on
        # disk, and the next run continues from it.
        try:
            write_checkpoint("in_progress")
        except Exception as exc:  # noqa: BLE001 - the failure is reported
            error = _report_write_error(exc)
            stop_reason = "report_write_failed"
            logger.error("typed_vector_backfill_report_write_failed error=%s", exc)
            break

    # The authoritative count: the rows of this tenant and this profile
    # whose typed column is still NULL, counted in the database after the
    # last commit.  Success is never inferred from the loop having ended.
    try:
        with _read_session(factory) as session:
            remaining = count_backfill_targets(
                session,
                profile_id=options.profile_id,
                tenant_id=options.tenant_id,
            )
    except Exception as exc:  # noqa: BLE001 - the failure is reported
        if error is None:
            error = f"the final count failed: {type(exc).__name__}: {exc}".split("\n")[0][:500]
        if not stop_reason:
            stop_reason = "final_count_failed"

    # The readiness of the tenant, read after the last commit and read
    # the way Stage B reads it.  It is the answer the operator needs:
    # "which path serves this tenant now?"  It is not derived from the
    # number of rows this run converted.
    try:
        readiness, retrieval_path = _read_readiness(
            factory,
            tenant_id=options.tenant_id,
            profile_id=options.profile_id,
        )
    except Exception as exc:  # noqa: BLE001 - the failure is reported
        if error is None:
            error = (
                f"the readiness could not be read: {type(exc).__name__}: {exc}"
            ).split("\n")[0][:500]
        if not stop_reason:
            stop_reason = "readiness_read_failed"

    if error is not None:
        outcome = "failed"
        exit_code = EXIT_INCOMPLETE
    elif remaining == 0:
        outcome = "complete"
        exit_code = EXIT_OK
        requested_scope_complete = True
        if not stop_reason:
            stop_reason = "all_rows_converted"
    elif stop_reason == "limit_reached":
        outcome = "bounded"
        exit_code = EXIT_OK
        requested_scope_complete = True
    else:
        outcome = "incomplete"
        exit_code = EXIT_INCOMPLETE

    try:
        document = write_checkpoint(outcome, final=True)
    except Exception as exc:  # noqa: BLE001 - the failure is reported
        # The final checkpoint can fail exactly like the checkpoint of a
        # batch and like the checkpoint of a dry run: the report is
        # written, the replacement happens, and the directory sync can
        # still fail afterwards.  The failure is reported the same way
        # it is there, and it does not escape as a traceback.
        #
        # The failure is **always** recorded -- an earlier error must
        # not swallow it -- and an earlier error is not lost either: a
        # transaction failure, a failed final count and a failed
        # readiness read all stay in the message.  The checkpoint
        # failure is the one the run stopped on, so it is the one the
        # report names in its stop reason.
        report_error = _report_write_error(exc)
        if error is None:
            error = report_error
        else:
            error = f"{error}; then the report write failed: {report_error}"
        stop_reason = "report_write_failed"
        outcome = "failed"
        exit_code = EXIT_INCOMPLETE
        # The document is built in memory, so the failure can be
        # returned without repeating the filesystem operation that just
        # failed -- a second attempt would fail the same way and would
        # hide the original failure.
        document = current_report(outcome, final=True, finished_at=_utc_now())
    return RunResult(exit_code=exit_code, outcome=outcome, report=document)


# ---------------------------------------------------------------------------
# The command
# ---------------------------------------------------------------------------


def _profile_description(profile) -> dict[str, Any]:
    """The complete canonical profile, as the report and the console carry it."""
    return {
        "profile_id": profile.profile_id,
        "provider": profile.provider,
        "model": profile.model,
        "dimensions": profile.dimensions,
        "prefix_policy": profile.prefix_policy,
        "max_input_chars": profile.max_input_chars,
    }


def _print_header(options: RunOptions) -> None:
    profile = options.profile
    print("socopilot typed-vector backfill")
    print(f"  mode                 : {'apply' if options.apply else 'dry-run (no writes)'}")
    print(f"  tenant               : {options.tenant_id}")
    print(f"  active profile id    : {options.profile_id}")
    print(f"  provider / model     : {profile['provider']} / {profile['model']}")
    print(f"  dimensions           : {profile['dimensions']}")
    print(f"  prefix policy        : {profile['prefix_policy']}")
    print(f"  max input chars      : {profile['max_input_chars']}")
    print(f"  batch size           : {options.batch_size}")
    print(f"  limit                : {options.limit if options.limit is not None else '(none)'}")
    print(f"  report               : {options.report_path or '(none)'}")
    print(f"  resume from          : {options.resume_from or '(none)'}")
    print(f"  full retry           : {'yes' if options.full_retry else 'no'}")
    target = _redacted_database_target()
    if target:
        print(f"  database             : {target}")
    print()


def _print_summary(report: dict[str, Any], report_path: Path | None) -> None:
    for batch in report["batches"]:
        print(
            f"  batch {batch['index']:>4}: planned={batch['planned']} "
            f"converted={batch['converted']} rejected={batch['rejected']} "
            f"conflicts={batch['conflicts']}"
        )

    totals = report["totals"]
    readiness = report.get("readiness")
    print()
    print(f"  typed-NULL rows (tenant + active profile) : {report['estimate']['initial_typed_null_rows']}")
    print(f"  batches              : {totals['batches']}")
    print(f"  rows examined        : {totals['rows_examined']}")
    print(f"  rows converted       : {totals['rows_converted']}")
    print(f"  rows rejected        : {totals['rows_rejected']}")
    print(f"  rows conflicted      : {totals['rows_conflicted']}")
    print(f"  remaining typed-NULL : {report['remaining_typed_null_rows']}")
    print(f"  outcome              : {report['outcome']} ({report['stop_reason']})")

    if readiness is None:
        print("  readiness (Stage B)  : UNKNOWN -- the readiness could not be read")
    else:
        print(
            f"  readiness (Stage B)  : {readiness['retrieval_path']} "
            f"(total rows {readiness['total_rows']}, "
            f"active-profile rows {readiness['profile_rows']}, "
            f"active-profile typed-NULL {readiness['profile_typed_null_rows']})"
        )
        # The readiness is what Stage B does with this tenant, read from
        # the same aggregate Stage B reads.  "No typed-NULL row is left"
        # is a different statement, and it is not the one an operator
        # needs.
        if readiness["retrieval_path"] == "sql_exact":
            print(
                "  tenant fully converted: YES -- the tenant is served by the "
                "sql_exact path"
            )
        else:
            print(
                "  tenant fully converted: NO -- the tenant is served by the "
                f"{readiness['retrieval_path']} path"
            )

    if report_path is not None:
        print(f"  report               : {report_path}")
    else:
        print()
        print(json.dumps(report, indent=2, sort_keys=True, default=str))


def main(argv: list[str] | None = None) -> int:
    parser, args = _parse_args(argv)
    # A usage error exits with the argparse convention (2), which is the
    # tool's usage code.  Nothing has been written at this point.
    _validate_args(args, parser)

    try:
        profile = active_profile()
    except Exception as exc:  # noqa: BLE001 - the failure is explicit
        print(f"the active embedding profile could not be resolved: {exc}", file=sys.stderr)
        return EXIT_INCOMPLETE

    profile_description = _profile_description(profile)
    profile_id = profile.profile_id

    prior_rejections: tuple[tuple[UUID, str], ...] = ()
    if args.resume_from is not None:
        # The checkpoint is validated **here**, before ``execute`` is
        # called: no database session has been opened at this point, and
        # none is opened when the checkpoint turns out to be unusable.
        # A checkpoint whose exclusion inventory is not known to be
        # complete is refused, and so is one that belongs to another
        # tenant or another profile.
        try:
            prior_rejections = _load_resume_rejections(
                args.resume_from,
                tenant_id=args.tenant,
                profile_id=profile_id,
            )
        except UsageError as exc:
            print(f"{exc}", file=sys.stderr)
            return EXIT_USAGE

    options = RunOptions(
        tenant_id=args.tenant,
        profile_id=profile_id,
        profile=profile_description,
        batch_size=args.batch_size,
        limit=args.limit,
        apply=args.apply,
        report_path=args.report,
        resume_from=args.resume_from,
        full_retry=args.full_retry,
        max_report_entries=args.max_report_entries,
        prior_rejections=prior_rejections,
    )

    _print_header(options)

    try:
        result = execute(options)
    except UsageError as exc:
        print(f"{exc}", file=sys.stderr)
        return EXIT_USAGE

    report = result.report
    _print_summary(report, options.report_path)

    if report["error"]:
        print(f"  error                : {report['error']}", file=sys.stderr)

    return result.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
