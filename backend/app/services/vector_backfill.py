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
* **Tenant-fenced** -- the conversion writes the row of the tenant the
  row was selected for, and the tenant of the row is part of the
  condition of the write.
* **Isolated per row** -- a malformed row is recorded and skipped.  It
  never aborts the batch: the conversion of every row runs inside its own
  savepoint, so a failing conversion is rolled back on its own and the
  rest of the batch continues.
* **No starvation** -- a row a previous run rejected is excluded from the
  *selection* of a continuation run, before ``LIMIT`` and before the row
  lock.  A permanently malformed row therefore cannot occupy a batch
  slot on every run and cannot starve the valid rows behind it.

The conditional update
-----------------------

The conversion is written with a **conditional** ``UPDATE``::

    UPDATE alert_embeddings
       SET embedding_v = CAST(:source AS vector)
     WHERE id = :id
       AND tenant_id = :tenant_id
       AND embedding_v IS NULL
       AND model_name = :model_name
       AND vector = CAST(:source AS jsonb)

Every clause of the ``WHERE`` is a precondition that must still hold
when the write happens:

* ``id = :id`` -- the row that was selected is the row that is written.
* ``tenant_id = :tenant_id`` -- the row still belongs to the tenant it
  was read for.  The bound tenant is the tenant of the *selected
  candidate*, never a tenant handed in by the caller: a fence that
  described the environment instead of the row would not fence
  anything.  The row id is unique, so this clause does not change
  which row is written -- it makes the statement refuse a row whose
  tenant is not the one the conversion was planned for, instead of
  writing it anyway.
* ``embedding_v IS NULL`` -- the row was not converted in the meantime.
  If a concurrent dual-write already filled the column, the backfill
  matches **no** row and writes nothing: a fresh embedding is never
  overwritten by a stale conversion.
* ``model_name = :model_name`` -- the profile is still the one the row
  was read under.  A row whose profile changed in the meantime belongs
  to another vector space and is converted by *that* profile's pass.
* ``vector = CAST(:source AS jsonb)`` -- the stored JSONB is still the
  exact value that was read.  The comparison is a JSONB *value*
  comparison in the database: the source text is parsed by the database
  itself, so the comparison never depends on a float round-trip
  through the process.

A row that matches no clause is reported as a *conflict*, not as a
failure: the row no longer is the row the conversion was planned for --
somebody else wrote it first, or its tenant, profile or source changed
-- and the value that is in the row is the newest one.

Row locks and transactions
--------------------------

The selection runs with ``FOR UPDATE SKIP LOCKED``.  What that buys is
precise, and it is **not** the absence of all contention:

* two concurrent backfill runs never select the same row -- the second
  one skips the row the first one holds locked;
* a backfill never *waits* for a row that another session already holds
  locked: it skips the row, and a later run processes it.

``SKIP LOCKED`` does **not** remove the contention in the other
direction.  When the backfill takes the lock first, a concurrent
dual-write that arrives afterwards *waits* for the backfill's
transaction to end: the row is locked, and the writer cannot proceed
until the lock is released.  The lock is held until the transaction
ends, so a concurrent dual-write waits for the backfill's transaction
and then overwrites the row with the newer embedding -- both columns
together.  The final state is always the newest embedding in both
representations.

The transaction belongs to the caller: the module never commits.  A run
that is interrupted simply loses the work of the open batch, and the next
run re-selects the same rows.  Because the locks are held until that
transaction ends, the caller must **commit the batch promptly**: a
transaction that stays open holds the locks of every row it converted,
and every writer of those rows waits for it.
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

from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY, TEXT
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
#: The row no longer matched the conditions of the conversion between
#: the read and the write -- somebody else wrote it, or its tenant,
#: profile or source changed -- so the backfill did not touch it.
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
    def source_conflicts(self) -> tuple[BackfillRejection, ...]:
        return tuple(r for r in self.rejections if r.reason == REASON_SOURCE_CHANGED)

    def reason_counts(self) -> dict[str, int]:
        """How many rejections there were, per reason.

        Every rejection in the report is a row *this* run examined: a row
        the caller excluded is not selected at all, so it is neither
        counted nor reported here.  The durable inventory of every known
        defect is therefore the accumulated set of the reports of all
        runs, not the report of one run.
        """
        counts: dict[str, int] = {}
        for rejection in self.rejections:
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


def _as_float(value: float) -> float | None:
    """The value as a float, or ``None`` when it does not fit into one.

    An ``int`` is accepted as well (the numeric tower of PEP 484), and a
    JSON integer is unbounded: ``float(10 ** 400)`` raises
    ``OverflowError``.  The classification must never raise -- a single
    absurd component would otherwise abort the whole batch -- so the
    overflow is reported as "this value has no float representation"
    and the caller turns it into a rejection with a reason.
    """
    try:
        return float(value)
    except (OverflowError, ValueError):
        return None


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
        number = _as_float(item)
        if number is None:
            # A JSON integer can be arbitrarily large: ``float()`` raises
            # ``OverflowError`` for one that does not fit into a float64.
            # The value is finite -- it is simply far outside the range
            # of the float32 the vector storage keeps -- so it belongs to
            # the float32 overflow taxonomy and not to the non-finite
            # one.  It is rejected, never clamped and never truncated.
            return VectorVerdict(
                False,
                REASON_FLOAT32_OVERFLOW,
                f"component {index} is outside the range of the stored float32",
                observed,
                expected_dims,
            )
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
       AND tenant_id = :tenant_id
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

#: The exclusion is part of the ``WHERE`` clause, so it is applied
#: **before** ``LIMIT`` and before the row lock.  A rejected row that a
#: previous run already reported therefore never consumes a batch slot
#: and can never starve a valid row that sits behind it.
#:
#: The ids are passed as one array parameter and cast in SQL, so the
#: statement stays the same size however many rows are excluded and the
#: exclusion works with a synchronous and an asynchronous driver alike.
_EXCLUDE_CLAUSE = "AND NOT (e.id = ANY(CAST(:exclude_ids AS uuid[])))"


def _statement(sql_text: str, params: dict[str, Any]):
    """The statement, with the exclusion parameter typed.

    The parameter only exists when the exclusion clause is part of the
    statement, so it is only bound then.
    """
    sql = text(sql_text)
    if "exclude_ids" in params:
        sql = sql.bindparams(bindparam("exclude_ids", type_=ARRAY(TEXT), value=[]))
    return sql


def _filters(
    profile_id: str | None,
    tenant_id: UUID | None,
    exclude_ids: Iterable[UUID] = (),
) -> tuple[str, dict[str, Any]]:
    clauses: list[str] = []
    params: dict[str, Any] = {}
    if profile_id is not None:
        clauses.append("AND e.model_name = :profile_id")
        params["profile_id"] = profile_id
    if tenant_id is not None:
        clauses.append("AND e.tenant_id = :tenant_id")
        params["tenant_id"] = str(tenant_id)
    excluded = [str(row_id) for row_id in exclude_ids]
    if excluded:
        clauses.append(_EXCLUDE_CLAUSE)
        params["exclude_ids"] = excluded
    return ("\n".join(clauses), params)


def count_backfill_targets(
    session: Session,
    *,
    profile_id: str | None = None,
    tenant_id: UUID | None = None,
    exclude_ids: Iterable[UUID] = (),
) -> int:
    """The number of rows the backfill would select.

    A ``count(*)`` in the database, not a materialization of every row:
    the estimate of a dry run must not load the whole population into the
    memory of the process.

    ``exclude_ids`` are the rows the run would not examine; the estimate
    therefore describes exactly the set the run itself works on.
    """
    extra, params = _filters(profile_id, tenant_id, exclude_ids)
    sql = _statement(_COUNT_SQL_TEMPLATE.format(extra=extra), params)
    return int(session.execute(sql, params).scalar_one())


def select_backfill_rows(
    session: Session,
    *,
    profile_id: str | None = None,
    tenant_id: UUID | None = None,
    batch_size: int = 100,
    for_update: bool = True,
    exclude_ids: Iterable[UUID] = (),
) -> list[BackfillCandidate]:
    """Select the rows whose typed column is still NULL.

    The order is deterministic (``tenant_id``, ``id``), so a batch always
    processes the same rows in the same order.  With ``for_update`` the
    rows are locked with ``FOR UPDATE SKIP LOCKED``: two concurrent runs
    never process the same row, and a row that a writer holds locked is
    skipped rather than waited for.

    ``exclude_ids`` are rows the caller does not want examined in this
    run (typically the rows a previous run already rejected).  They are
    excluded **in the selection** -- before ``LIMIT`` and before the row
    lock -- so they do not consume a batch slot, they are not locked, and
    they cannot starve the rows behind them.
    """
    if batch_size <= 0:
        raise ValueError("the batch size must be positive")
    extra, params = _filters(profile_id, tenant_id, exclude_ids)
    params["batch_size"] = batch_size
    sql = _statement(
        _SELECT_SQL_TEMPLATE.format(
            extra=extra,
            lock="FOR UPDATE SKIP LOCKED" if for_update else "",
        ),
        params,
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


def _classify(raw: Any, expected_dims: int | None) -> VectorVerdict:
    """Classify one stored value, never raising.

    The classification of a row must not be able to abort the batch: an
    unexpected error inside it is turned into a rejection with the
    ``conversion_failed`` reason, so the remaining rows of the batch are
    still processed.
    """
    try:
        return classify_vector(raw, expected_dims)
    except Exception as exc:  # noqa: BLE001 - one row must never abort a batch
        return VectorVerdict(
            False,
            REASON_CONVERSION_FAILED,
            f"{type(exc).__name__}: {exc}".split("\n")[0][:500],
        )


def convert_backfill_row(
    session: Session,
    candidate: BackfillCandidate,
) -> tuple[str, VectorVerdict]:
    """Convert one selected row.

    Returns ``("converted", verdict)``, ``("rejected", verdict)`` or
    ``("conflict", verdict)``.  The write is conditional (see the module
    docstring), so a row that somebody else wrote in the meantime is
    reported as a conflict and is *not* overwritten.  The condition
    includes the tenant of the candidate: the conversion writes the row
    of the tenant it was planned for, and of no other.
    """
    expected_dims = profile_dimension(candidate.model_name)
    try:
        raw = json.loads(candidate.vector_text)
    except ValueError as exc:  # pragma: no cover - the JSONB text is valid JSON
        verdict = VectorVerdict(
            False, REASON_NOT_AN_ARRAY, f"the stored value is not valid JSON: {exc}"
        )
        return "rejected", verdict

    verdict = _classify(raw, expected_dims)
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
                    # The tenant of the *selected candidate* -- not a
                    # tenant given by the caller.  The fence has to
                    # describe the row that was read, otherwise it
                    # would be a claim about the environment instead of
                    # a condition on the row.
                    "tenant_id": str(candidate.tenant_id),
                    "model_name": candidate.model_name,
                    "source": candidate.vector_text,
                },
            )
    except Exception as exc:  # noqa: BLE001 - one row must never abort a batch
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
        "the row no longer matches the conditions of the conversion: it was "
        "written by somebody else, or its tenant, profile or source changed "
        "after it was selected",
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
    a previous run already reported and that this continuation run must
    not examine again.

    The exclusion happens **in the selection**, before ``LIMIT`` and
    before the row lock.  That is the whole point of it: a rejected row
    stays NULL, so without the exclusion it would be selected again on
    every run, consume a batch slot every time, and starve the valid
    rows that sit behind it in the deterministic order.  Excluded rows
    are therefore not selected, not locked, not counted and not reported
    again -- they simply are not part of this run.

    The pair carries the reason as well as the id so that a caller can
    build the exclusion list straight from a previous report::

        exclude = [(r.alert_embeddings_id, r.reason) for r in previous.rejections]

    How a later full retry reconsiders a repaired row
    ---------------------------------------------------
    The exclusion is **run-scoped**, not a property of the row.  Nothing
    is written to the database about a rejection: a rejected row keeps
    ``embedding_v IS NULL`` and its original source, so the backfill can
    always look at it again.  A later run that passes **no** exclusions
    -- a full retry -- therefore selects every typed-NULL row again, the
    previously rejected ones included:

    * if the source data was repaired, the row validates now and is
      converted;
    * if it was not, the row is rejected again with the *same* reason, so
      a caller that compares the reason with the one it recorded can see
      that nothing changed.

    The same holds inside a continuation run: the moment the caller stops
    excluding a row, the row is selected again.

    The transaction belongs to the caller: the module never commits.
    """
    excluded_ids = [row_id for row_id, _reason in exclude]
    candidates = select_backfill_rows(
        session,
        profile_id=profile_id,
        tenant_id=tenant_id,
        batch_size=batch_size,
        exclude_ids=excluded_ids,
    )

    converted = 0
    rejected = 0
    conflicts = 0
    rejections: list[BackfillRejection] = []

    for candidate in candidates:
        outcome, verdict = convert_backfill_row(session, candidate)
        if outcome == "converted":
            converted += 1
            continue
        rejection = BackfillRejection(
            alert_embeddings_id=candidate.id,
            tenant_id=candidate.tenant_id,
            alert_id=candidate.alert_id,
            model_name=candidate.model_name,
            reason=verdict.reason or REASON_CONVERSION_FAILED,
            detail=verdict.detail,
            observed_dims=verdict.observed_dims,
            expected_dims=verdict.expected_dims,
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
