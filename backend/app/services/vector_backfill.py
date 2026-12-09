"""Backfill of the typed vector column (M4.2.2.2).

The typed column ``alert_embeddings.embedding_v`` is *additive*: the
canonical stored representation of an embedding stays the JSONB
``vector`` column, and the typed column is a second representation of the
same numbers.  This module fills it in for the rows that already exist.

It is **not** the re-index.  The re-index (``app.services.reindex``)
answers a different question -- "which alerts must be embedded *again*,
because their stored vector belongs to another vector space?" -- and it
selects ``alert_embeddings.id IS NULL OR model_name != <active profile>``.
It therefore never selects a row whose profile is current and whose typed
column is still NULL: that row is neither missing nor of another profile.
Re-using the re-index for this job would re-embed alerts (calling the
provider, changing the stored vectors) when all that is needed is a
*conversion* of the numbers that are already stored.  The two jobs
therefore stay separate, and the re-index's profile-change semantics are
untouched.

What this module guarantees
----------------------------

* **Bounded** -- one batch selects at most ``batch_size`` rows.
* **Deterministic** -- the selection is ordered by ``(tenant_id, id)``,
  so a batch always processes the same rows in the same order.
* **Resumable** -- the selection is ``embedding_v IS NULL``; a converted
  row is never selected again, so an interrupted run continues exactly
  where it stopped.
* **Idempotent** -- a second run converts nothing, because the rows it
  would select are already converted.
* **Non-destructive** -- the conversion writes ``embedding_v`` and nothing
  else.  The JSONB ``vector`` and the ``model_name`` are never written,
  and no row is ever deleted.
* **Never re-embeds** -- no embedding provider is contacted; the numbers
  are converted from what is already stored.
* **Isolated per row** -- a malformed row is recorded and skipped.  It
  never aborts the batch: the conversion of every row runs inside its own
  savepoint, so a failing conversion is rolled back on its own and the
  rest of the batch continues.

The conditional update
-----------------------

The conversion is written with a **conditional** ``UPDATE``::

    UPDATE alert_embeddings
       SET embedding_v = CAST(:source AS vector)
     WHERE id = :id
       AND embedding_v IS NULL
       AND model_name = :model_name
       AND vector = CAST(:source AS jsonb)

Every clause of the ``WHERE`` is a precondition that must still hold
when the write happens:

* ``embedding_v IS NULL`` -- the row was not converted in the meantime.
  If a concurrent dual-write already filled the column, the backfill
  matches **no** row and writes nothing: a fresh embedding is never
  overwritten by a stale conversion.
* ``model_name = :model_name`` -- the profile is still the one the row
  was read under.  A row whose profile changed in the meantime belongs
  to another vector space and is converted by *that* profile's pass.
* ``vector = CAST(:source AS jsonb)`` -- the stored JSONB is still the
  exact value that was read.  The comparison uses the database's own
  rendering of the JSONB (``vector::text``), so it is an exact value
  comparison and not a float round-trip through the process.

A row that matches no clause is reported as a *conflict*, not as a
failure: something else wrote it first, and that writer's value is the
newest one.

Row locks and transactions
--------------------------

The selection runs with ``FOR UPDATE SKIP LOCKED``, so

* two concurrent backfill runs never process the same row, and
* a backfill never blocks the write path: a row that a writer holds
  locked is skipped and processed by the next run.

The lock is held until the transaction ends.  A concurrent dual-write
therefore *waits* for the backfill's transaction and then overwrites the
row with the newer embedding -- both columns together.  The final state
is always the newest embedding in both representations.

The transaction belongs to the caller: the module never commits.  A run
that is interrupted simply loses the work of the open batch, and the next
run re-selects the same rows.
"""

from __future__ import annotations

import csv
import io
import json
import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.services.embedding import (
    MAX_VECTOR_DIMENSIONS,
    profile_dimension,
)

# --------------------------------------------------------------------------
# The reasons a row can be rejected
# --------------------------------------------------------------------------

#: The stored JSONB value is not a JSON array (it is an object, a string,
#: a number or null).
REASON_NOT_AN_ARRAY = "not_a_json_array"
#: The stored JSONB array is empty -- a vector of zero dimensions.
REASON_EMPTY_ARRAY = "empty_array"
#: A component of the array is a JSON boolean.  ``true``/``false`` are not
#: numbers, even though some languages would coerce them.
REASON_BOOLEAN_COMPONENT = "boolean_component"
#: A component of the array is a JSON string or null.
REASON_NON_NUMERIC_COMPONENT = "non_numeric_component"
#: A component of the array is not a finite number (``NaN`` or an
#: infinity), either as a number that overflows or as the string form.
REASON_NON_FINITE_COMPONENT = "non_finite_component"
#: A component of the array is finite but outside the range of the
#: float32 the vector storage keeps (|value| > 3.4028235e38).
REASON_FLOAT32_OVERFLOW = "float32_overflow"
#: The number of components does not match the dimension the stored
#: profile identity declares.
REASON_DIMENSION_MISMATCH = "dimension_mismatch"
#: The stored profile identity declares more dimensions than the vector
#: storage can hold.
REASON_UNSUPPORTED_DIMENSION = "unsupported_dimension"
#: The stored profile identity does not declare a usable dimension, so
#: the stored vector cannot be checked against it.
REASON_UNKNOWN_PROFILE_DIMENSION = "unknown_profile_dimension"
#: The conversion itself failed in the database.  The reason is recorded
#: with the database's message.
REASON_CONVERSION_FAILED = "conversion_failed"
#: The row was written by somebody else between the read and the write,
#: so the backfill did not touch it.
REASON_SOURCE_CHANGED = "source_changed_concurrently"

#: Every reason a row can end up unconverted.  The test suite enumerates
#: them, so a new reason cannot be added without a test noticing.
ALL_REASONS = (
    REASON_NOT_AN_ARRAY,
    REASON_EMPTY_ARRAY,
    REASON_BOOLEAN_COMPONENT,
    REASON_NON_NUMERIC_COMPONENT,
    REASON_NON_FINITE_COMPONENT,
    REASON_FLOAT32_OVERFLOW,
    REASON_DIMENSION_MISMATCH,
    REASON_UNSUPPORTED_DIMENSION,
    REASON_UNKNOWN_PROFILE_DIMENSION,
    REASON_CONVERSION_FAILED,
    REASON_SOURCE_CHANGED,
)

#: The reasons that describe *malformed source data*: the stored JSONB
#: value itself is the defect.  A conversion failure is **not** one of
#: them -- there the stored value may well be fine and the database
#: refused the write -- and a conflict is not one of them either, because
#: there the row is simply not ours to convert any more.
MALFORMED_REASONS = (
    REASON_NOT_AN_ARRAY,
    REASON_EMPTY_ARRAY,
    REASON_BOOLEAN_COMPONENT,
    REASON_NON_NUMERIC_COMPONENT,
    REASON_NON_FINITE_COMPONENT,
    REASON_FLOAT32_OVERFLOW,
    REASON_DIMENSION_MISMATCH,
    REASON_UNSUPPORTED_DIMENSION,
    REASON_UNKNOWN_PROFILE_DIMENSION,
)

#: The largest finite float32.  The vector storage keeps float32, so a
#: component above this magnitude would become an infinity there.
FLOAT32_MAX = 3.4028234663852886e38

#: The string forms of the non-finite values.  They are not numbers, so
#: they are rejected -- but the *reason* says why.
_NON_FINITE_LITERALS = frozenset(
    {"nan", "+nan", "-nan", "inf", "+inf", "-inf", "infinity", "+infinity", "-infinity"}
)


# --------------------------------------------------------------------------
# The report
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class BackfillCandidate:
    """One row selected for conversion."""

    id: UUID
    alert_id: UUID
    tenant_id: UUID
    model_name: str
    #: The exact text the database stores for the JSONB column.  It is
    #: used both for the validation and for the conditional comparison, so
    #: that the conversion never depends on a float round-trip through
    #: the process.
    vector_text: str


@dataclass(frozen=True)
class BackfillRejection:
    """One row that was not converted, and why."""

    alert_embeddings_id: UUID
    tenant_id: UUID
    alert_id: UUID
    model_name: str
    reason: str
    detail: str
    observed_dims: int | None = None
    expected_dims: int | None = None
    #: True when an earlier run already reported this row with this
    #: reason.  The row is still unconverted -- it is simply not a *new*
    #: rejection, so it is not counted again.
    previously_reported: bool = False

    @property
    def is_malformed(self) -> bool:
        return self.reason in MALFORMED_REASONS

    def as_dict(self) -> dict[str, Any]:
        return {
            "alert_embeddings_id": str(self.alert_embeddings_id),
            "tenant_id": str(self.tenant_id),
            "alert_id": str(self.alert_id),
            "model_name": self.model_name,
            "reason": self.reason,
            "detail": self.detail,
            "observed_dims": self.observed_dims,
            "expected_dims": self.expected_dims,
            "previously_reported": self.previously_reported,
        }


@dataclass(frozen=True)
class BackfillReport:
    """The outcome of one backfill run."""

    planned: int = 0
    converted: int = 0
    rejected: int = 0
    conflicts: int = 0
    rejections: tuple[BackfillRejection, ...] = ()

    @property
    def ok(self) -> bool:
        """True when every planned row was converted."""
        return self.rejected == 0 and self.conflicts == 0

    @property
    def malformed_rejections(self) -> tuple[BackfillRejection, ...]:
        return tuple(r for r in self.rejections if r.is_malformed)

    @property
    def new_rejections(self) -> tuple[BackfillRejection, ...]:
        """The rejections an earlier run did not report yet."""
        return tuple(r for r in self.rejections if not r.previously_reported)

    @property
    def source_conflicts(self) -> tuple[BackfillRejection, ...]:
        return tuple(r for r in self.rejections if r.reason == REASON_SOURCE_CHANGED)

    def reason_counts(self) -> dict[str, int]:
        """How many *new* rejections there were, per reason.

        A row an earlier run already reported is not counted again: a
        resumed run must not look like a run that keeps finding new
        defects.
        """
        counts: dict[str, int] = {}
        for rejection in self.new_rejections:
            counts[rejection.reason] = counts.get(rejection.reason, 0) + 1
        return counts

    def as_dict(self) -> dict[str, Any]:
        """The report as plain data -- the reproducible export of the run.

        Every key is distinct: the counters stay numbers and the
        detailed rows stay lists, so a consumer never has to guess
        which of the two a key holds.
        """
        return {
            "planned": self.planned,
            "converted": self.converted,
            "rejected": self.rejected,
            "conflicts": self.conflicts,
            "reason_counts": self.reason_counts(),
            "rejections": [r.as_dict() for r in self.rejections],
            "malformed_rejections": [r.as_dict() for r in self.malformed_rejections],
            "source_conflicts": [r.as_dict() for r in self.source_conflicts],
        }

    def to_json(self, *, indent: int = 2) -> str:
        """The report as JSON -- the reproducible export of the run."""
        return json.dumps(self.as_dict(), indent=indent, default=str, sort_keys=True)

    def to_csv(self) -> str:
        """The rejected rows as CSV."""
        buffer = io.StringIO()
        writer = csv.writer(buffer, lineterminator="\n")
        writer.writerow(
            [
                "alert_embeddings_id",
                "tenant_id",
                "alert_id",
                "model_name",
                "reason",
                "detail",
                "observed_dims",
                "expected_dims",
            ]
        )
        for rejection in self.rejections:
            writer.writerow(
                [
                    str(rejection.alert_embeddings_id),
                    str(rejection.tenant_id),
                    str(rejection.alert_id),
                    rejection.model_name,
                    rejection.reason,
                    rejection.detail,
                    "" if rejection.observed_dims is None else rejection.observed_dims,
                    "" if rejection.expected_dims is None else rejection.expected_dims,
                ]
            )
        return buffer.getvalue()


# --------------------------------------------------------------------------
# The classification of one stored value
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class VectorVerdict:
    """The outcome of validating one stored JSONB vector."""

    ok: bool
    reason: str | None = None
    detail: str = ""
    observed_dims: int | None = None
    expected_dims: int | None = None


def classify_vector(raw: Any, expected_dims: int | None) -> VectorVerdict:
    """Validate one stored JSONB value against the expected dimension.

    The order of the checks is deliberate: the most specific defect of
    the *data* is reported first, so a row that is not even an array is
    not reported as a dimension mismatch.
    """
    if not isinstance(raw, list):
        return VectorVerdict(
            False,
            REASON_NOT_AN_ARRAY,
            f"the stored value is a {type(raw).__name__}, not an array",
        )
    if not raw:
        return VectorVerdict(
            False,
            REASON_EMPTY_ARRAY,
            "the stored array is empty",
            observed_dims=0,
            expected_dims=expected_dims,
        )

    observed = len(raw)
    for index, item in enumerate(raw):
        if isinstance(item, bool):
            return VectorVerdict(
                False,
                REASON_BOOLEAN_COMPONENT,
                f"component {index} is a boolean",
                observed,
                expected_dims,
            )
        if not isinstance(item, (int, float)):
            if isinstance(item, str) and item.strip().lower() in _NON_FINITE_LITERALS:
                return VectorVerdict(
                    False,
                    REASON_NON_FINITE_COMPONENT,
                    f"component {index} is the string {item!r}",
                    observed,
                    expected_dims,
                )
            return VectorVerdict(
                False,
                REASON_NON_NUMERIC_COMPONENT,
                f"component {index} is a {type(item).__name__}",
                observed,
                expected_dims,
            )
        number = float(item)
        if not math.isfinite(number):
            return VectorVerdict(
                False,
                REASON_NON_FINITE_COMPONENT,
                f"component {index} is not finite",
                observed,
                expected_dims,
            )
        if abs(number) > FLOAT32_MAX:
            return VectorVerdict(
                False,
                REASON_FLOAT32_OVERFLOW,
                f"component {index} is outside the range of the stored float32",
                observed,
                expected_dims,
            )

    if expected_dims is None:
        return VectorVerdict(
            False,
            REASON_UNKNOWN_PROFILE_DIMENSION,
            "the stored profile identity declares no usable dimension",
            observed,
            None,
        )
    if expected_dims > MAX_VECTOR_DIMENSIONS:
        return VectorVerdict(
            False,
            REASON_UNSUPPORTED_DIMENSION,
            f"the profile declares {expected_dims} dimensions but the storage "
            f"supports at most {MAX_VECTOR_DIMENSIONS}",
            observed,
            expected_dims,
        )
    if observed != expected_dims:
        return VectorVerdict(
            False,
            REASON_DIMENSION_MISMATCH,
            f"the vector has {observed} components but the profile declares "
            f"{expected_dims}",
            observed,
            expected_dims,
        )
    return VectorVerdict(True, None, "", observed, expected_dims)


# --------------------------------------------------------------------------
# The statements
# --------------------------------------------------------------------------

_CONVERT_SQL = text(
    """
    UPDATE alert_embeddings
       SET embedding_v = CAST(:source AS vector)
     WHERE id = :id
       AND embedding_v IS NULL
       AND model_name = :model_name
       AND vector = CAST(:source AS jsonb)
    """
)

_COUNT_SQL_TEMPLATE = """
    SELECT count(*)
      FROM alert_embeddings e
     WHERE e.embedding_v IS NULL
{extra}
"""

_SELECT_SQL_TEMPLATE = """
    SELECT e.id, e.alert_id, e.tenant_id, e.model_name, e.vector::text AS vector_text
      FROM alert_embeddings e
     WHERE e.embedding_v IS NULL
{extra}
     ORDER BY e.tenant_id, e.id
{lock}
     LIMIT :batch_size
"""


def _filters(profile_id: str | None, tenant_id: UUID | None) -> tuple[str, dict[str, Any]]:
    clauses: list[str] = []
    params: dict[str, Any] = {}
    if profile_id is not None:
        clauses.append("AND e.model_name = :profile_id")
        params["profile_id"] = profile_id
    if tenant_id is not None:
        clauses.append("AND e.tenant_id = :tenant_id")
        params["tenant_id"] = str(tenant_id)
    return ("\n".join(clauses), params)


def count_backfill_targets(
    session: Session,
    *,
    profile_id: str | None = None,
    tenant_id: UUID | None = None,
) -> int:
    """The number of rows the backfill would select.

    A ``count(*)`` in the database, not a materialization of every row:
    the estimate of a dry run must not load the whole population into the
    memory of the process.
    """
    extra, params = _filters(profile_id, tenant_id)
    sql = text(_COUNT_SQL_TEMPLATE.format(extra=extra))
    return int(session.execute(sql, params).scalar_one())


def select_backfill_rows(
    session: Session,
    *,
    profile_id: str | None = None,
    tenant_id: UUID | None = None,
    batch_size: int = 100,
    for_update: bool = True,
) -> list[BackfillCandidate]:
    """Select the rows whose typed column is still NULL.

    The order is deterministic (``tenant_id``, ``id``), so a batch always
    processes the same rows in the same order.  With ``for_update`` the
    rows are locked with ``FOR UPDATE SKIP LOCKED``: two concurrent runs
    never process the same row, and a row that a writer holds locked is
    skipped rather than waited for.
    """
    if batch_size <= 0:
        raise ValueError("the batch size must be positive")
    extra, params = _filters(profile_id, tenant_id)
    params["batch_size"] = batch_size
    sql = text(
        _SELECT_SQL_TEMPLATE.format(
            extra=extra,
            lock="FOR UPDATE SKIP LOCKED" if for_update else "",
        )
    )
    rows = session.execute(sql, params).all()
    return [
        BackfillCandidate(
            id=row[0],
            alert_id=row[1],
            tenant_id=row[2],
            model_name=row[3],
            vector_text=row[4],
        )
        for row in rows
    ]


def convert_backfill_row(
    session: Session,
    candidate: BackfillCandidate,
) -> tuple[str, VectorVerdict]:
    """Convert one selected row.

    Returns ``("converted", verdict)``, ``("rejected", verdict)`` or
    ``("conflict", verdict)``.  The write is conditional (see the module
    docstring), so a row that somebody else wrote in the meantime is
    reported as a conflict and is *not* overwritten.
    """
    expected_dims = profile_dimension(candidate.model_name)
    try:
        raw = json.loads(candidate.vector_text)
    except ValueError as exc:  # pragma: no cover - the JSONB text is valid JSON
        verdict = VectorVerdict(
            False, REASON_NOT_AN_ARRAY, f"the stored value is not valid JSON: {exc}"
        )
        return "rejected", verdict

    verdict = classify_vector(raw, expected_dims)
    if not verdict.ok:
        return "rejected", verdict

    try:
        # The savepoint keeps a failing conversion from aborting the
        # batch: the error is rolled back on its own and the remaining
        # rows of the batch are still processed.
        with session.begin_nested():
            result = session.execute(
                _CONVERT_SQL,
                {
                    "id": str(candidate.id),
                    "model_name": candidate.model_name,
                    "source": candidate.vector_text,
                },
            )
    except Exception as exc:
        return "rejected", VectorVerdict(
            False,
            REASON_CONVERSION_FAILED,
            f"{type(exc).__name__}: {exc}".split("\n")[0][:500],
            verdict.observed_dims,
            verdict.expected_dims,
        )

    if result.rowcount == 1:
        return "converted", verdict
    return "conflict", VectorVerdict(
        False,
        REASON_SOURCE_CHANGED,
        "the row was written by somebody else after it was selected",
        verdict.observed_dims,
        verdict.expected_dims,
    )


def backfill_batch(
    session: Session,
    *,
    profile_id: str | None = None,
    tenant_id: UUID | None = None,
    batch_size: int = 100,
    exclude: Iterable[tuple[UUID, str]] = (),
) -> BackfillReport:
    """Convert one bounded batch of rows.

    ``exclude`` holds ``(alert_embeddings_id, reason)`` pairs of rows that
    a previous run already reported: a rejected row stays NULL, so it
    would be selected again on the next run.  Excluding the pairs a
    previous run reported lets a caller resume "until nothing new is
    reported" instead of re-reporting the same rows forever.

    The transaction belongs to the caller: the module never commits.
    """
    candidates = select_backfill_rows(
        session,
        profile_id=profile_id,
        tenant_id=tenant_id,
        batch_size=batch_size,
    )
    excluded = {(str(row_id), reason) for row_id, reason in exclude}

    converted = 0
    rejected = 0
    conflicts = 0
    rejections: list[BackfillRejection] = []

    for candidate in candidates:
        outcome, verdict = convert_backfill_row(session, candidate)
        if outcome == "converted":
            converted += 1
            continue
        already_reported = (str(candidate.id), verdict.reason or "") in excluded
        rejection = BackfillRejection(
            alert_embeddings_id=candidate.id,
            tenant_id=candidate.tenant_id,
            alert_id=candidate.alert_id,
            model_name=candidate.model_name,
            reason=verdict.reason or REASON_CONVERSION_FAILED,
            detail=verdict.detail,
            observed_dims=verdict.observed_dims,
            expected_dims=verdict.expected_dims,
            previously_reported=already_reported,
        )
        if outcome == "conflict":
            conflicts += 1
        else:
            rejected += 1
        rejections.append(rejection)

    return BackfillReport(
        planned=len(candidates),
        converted=converted,
        rejected=rejected,
        conflicts=conflicts,
        rejections=tuple(rejections),
    )


def write_report(report: BackfillReport, path: str) -> str:
    """Write the report to ``path`` as JSON -- the durable export."""
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(report.to_json())
        handle.write("\n")
    return path


__all__: Sequence[str] = (
    "ALL_REASONS",
    "FLOAT32_MAX",
    "MALFORMED_REASONS",
    "REASON_BOOLEAN_COMPONENT",
    "REASON_CONVERSION_FAILED",
    "REASON_DIMENSION_MISMATCH",
    "REASON_EMPTY_ARRAY",
    "REASON_FLOAT32_OVERFLOW",
    "REASON_NON_FINITE_COMPONENT",
    "REASON_NON_NUMERIC_COMPONENT",
    "REASON_NOT_AN_ARRAY",
    "REASON_SOURCE_CHANGED",
    "REASON_UNKNOWN_PROFILE_DIMENSION",
    "REASON_UNSUPPORTED_DIMENSION",
    "BackfillCandidate",
    "BackfillRejection",
    "BackfillReport",
    "VectorVerdict",
    "backfill_batch",
    "classify_vector",
    "convert_backfill_row",
    "count_backfill_targets",
    "select_backfill_rows",
    "write_report",
)
