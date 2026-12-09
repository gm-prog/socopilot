"""Exact SQL retrieval of the alert embeddings (M4.2.2.2, Stage B).

Why this module exists
----------------------
The ranking of the semantic search used to happen in Python: every
embedding row of the tenant was read into the process, its JSONB vector
was parsed, and the cosine similarity was computed there.  That is
correct, but it moves the whole vector column of the tenant through the
network and through the interpreter, and it ranks in the process the rows
the database could have ranked itself.

Stage B moves the ranking into the database: PostgreSQL computes the
**exact** cosine distance with pgvector, orders by it, and returns the
top K.  "Exact" is the operative word -- no ANN index, no approximation,
no recall trade-off.  The vector column carries no index in this stage,
and none is added.

The rules the SQL has to obey
-----------------------------
The SQL is not free to be "close enough": it has to reproduce the
behaviour of the legacy Python path exactly, because the endpoint's
contract (status codes, ordering, scores, ties) is observable.

1. **Cosine distance, exact.**  ``similarity = 1.0 - cosine_distance``,
   where ``cosine_distance`` is pgvector's ``<=>``.  The order is by the
   distance, then by ``alert_id`` ascending -- the same deterministic
   order the Python path produces (PostgreSQL's ``uuid`` ordering is
   byte-wise, which is the same order as the hexadecimal text form the
   Python path sorts by).

2. **A zero-norm vector has the score ``0.0``.**  pgvector answers
   ``NaN`` for the cosine distance of a zero-norm vector (verified
   against pgvector 0.6.2 and 0.8.0: ``src/vector.c`` computes
   ``1.0 - 0/0``).  ``NaN`` is not ``NULL``, so ``COALESCE`` does not
   catch it, and PostgreSQL sorts ``NaN`` *after* every real number --
   which would put a zero vector behind every negative score.  The
   distance of such a row is therefore mapped to ``1.0`` (the distance
   of a score of ``0.0``) *before* the distance operator is applied, and
   the mapping is applied to the query vector as well.

3. **The dimension is checked, not assumed.**  pgvector refuses to
   compare vectors of different dimensions, and the legacy path refuses
   to compare them too.  Rows whose stored dimension does not match the
   query are filtered out in SQL (``vector_dims``), never scored.

4. **The alert is joined *before* the limit.**  An embedding row whose
   alert belongs to another tenant (or does not exist) must neither leak
   nor consume one of the K slots.  The join therefore carries the
   tenant predicate on *both* sides.

5. **Only a fully converted tenant is ranked in SQL.**  While the typed
   column is still being filled in, a tenant holds rows that the SQL
   path cannot see.  Ranking such a tenant in SQL would silently drop
   those rows, so the readiness of the tenant is checked first and the
   complete legacy path is used whenever a single current-profile row is
   still missing its typed vector.  A partial answer -- some rows from
   SQL, some from JSONB -- is never produced.

The statements in this module are plain SQLAlchemy Core constructs, so
the very same builder serves the asynchronous route (``AsyncSession``)
and any synchronous caller (``Session``).
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum
from typing import Any
from uuid import UUID

from pgvector.sqlalchemy import Vector
from sqlalchemy import Boolean, and_, bindparam, case, cast, func, literal, select
from sqlalchemy.sql import Select

from app.db.models.alert_embedding import AlertEmbedding
from app.db.models.normalized_alert import NormalizedAlert
from app.services.embedding import profile_dimension


class QueryVectorContractError(ValueError):
    """The query vector cannot be compared with the stored vectors.

    The vector is refused **before** anything is read or written: a
    vector that does not belong to a known vector space, that is empty,
    that holds a non-finite value, or whose length contradicts the
    dimension its profile identity declares, is not a low score -- it is
    an unusable comparison, and the caller has to treat it as the
    contract failure it is.
    """


@dataclass(frozen=True)
class TenantIndexReadiness:
    """What the tenant holds of the vector space of the query.

    The three counts are the whole decision of the rollout:

    * ``total_rows`` -- every embedding row of the tenant, whatever
      profile it belongs to.  It separates "the tenant has nothing
      indexed" (no match) from "the tenant has something indexed, but
      not of this profile" (the index is not ready).
    * ``profile_rows`` -- the rows of the **current** profile.
    * ``profile_typed_null_rows`` -- the rows of the current profile
      whose typed vector is still missing.  As soon as this is not zero,
      the tenant is not fully converted and the legacy path has to serve
      the complete result.
    """

    total_rows: int
    profile_rows: int
    profile_typed_null_rows: int

    @property
    def is_empty(self) -> bool:
        """The tenant holds no embedding at all."""
        return self.total_rows == 0

    @property
    def has_current_profile(self) -> bool:
        """The tenant holds at least one row of the query's profile."""
        return self.profile_rows > 0

    @property
    def requires_legacy_path(self) -> bool:
        """At least one current-profile row is not converted yet."""
        return self.profile_typed_null_rows > 0


@dataclass(frozen=True)
class ExactHit:
    """One ranked alert of the exact SQL path."""

    alert_id: UUID
    score: float
    title: str | None


class RetrievalPath(str, Enum):
    """Which retrieval serves a search -- and why.

    The decision is taken in exactly one place, so the asynchronous route
    and the synchronous store cannot drift apart.
    """

    #: The tenant holds nothing at all: the search succeeded and there
    #: is simply nothing to match.
    NO_MATCHES = "no_matches"
    #: The tenant holds embeddings, but none of them belongs to the
    #: vector space of this query: the index has to be re-indexed.
    INDEX_NOT_READY = "index_not_ready"
    #: The tenant is not fully converted yet: the complete legacy path
    #: (JSONB in, Python scoring) serves the result.
    LEGACY_JSONB = "legacy_jsonb"
    #: The tenant is fully converted: the exact SQL path serves the
    #: result.
    EXACT_SQL = "sql_exact"


def select_path(readiness: TenantIndexReadiness) -> RetrievalPath:
    """Choose the retrieval path of a search from the tenant's readiness.

    The rules, in the order they are applied:

    * a tenant without any embedding has nothing to match;
    * a tenant whose embeddings all belong to another vector space has
      an index that is not ready for this query;
    * a tenant that still holds a current-profile row without its typed
      vector is **not** fully converted, and is served by the complete
      legacy path -- never by a mixture of the two.
    """
    if readiness.is_empty:
        return RetrievalPath.NO_MATCHES
    if not readiness.has_current_profile:
        return RetrievalPath.INDEX_NOT_READY
    if readiness.requires_legacy_path:
        return RetrievalPath.LEGACY_JSONB
    return RetrievalPath.EXACT_SQL


def validate_query_vector(vector: Any, profile_id: str | None) -> int:
    """Check the query vector and return the dimension it declares.

    The vector is refused when it is empty, when it holds anything but
    finite numbers, when the identity of its vector space is unknown or
    malformed, or when its length contradicts the dimension that
    identity declares.  The legacy path compares dimensions alone, but
    a vector whose length contradicts its own profile is a broken
    contract, and scoring it would publish a comparison that the space
    does not allow.
    """
    if not profile_id:
        raise QueryVectorContractError(
            "the identity of the vector space of the query is required"
        )
    if vector is None:
        raise QueryVectorContractError("the query vector is missing")
    try:
        values = [float(v) for v in vector]
    except (TypeError, ValueError) as exc:
        raise QueryVectorContractError(
            "the query vector is not a sequence of numbers"
        ) from exc
    if not values:
        raise QueryVectorContractError("the query vector is empty")
    for value in values:
        if not math.isfinite(value):
            raise QueryVectorContractError(
                "the query vector holds a non-finite value"
            )

    declared = profile_dimension(profile_id)
    if declared is None:
        raise QueryVectorContractError(
            "the identity of the vector space of the query does not declare "
            "a usable dimension"
        )
    if len(values) != declared:
        raise QueryVectorContractError(
            f"the query vector has {len(values)} dimensions but the profile "
            f"declares {declared}"
        )
    return declared


def build_readiness_statement(
    tenant_id: UUID,
    profile_id: str,
) -> Select:
    """The tenant-scoped aggregate that decides which path may serve.

    One statement, three counts, no vector materialization: the filters
    only look at ``model_name`` and at whether the typed column is
    ``NULL``, so the (large) vector values are never read.
    """
    return (
        select(
            func.count().label("total_rows"),
            func.count()
            .filter(AlertEmbedding.model_name == profile_id)
            .label("profile_rows"),
            func.count()
            .filter(
                and_(
                    AlertEmbedding.model_name == profile_id,
                    AlertEmbedding.embedding_v.is_(None),
                )
            )
            .label("profile_typed_null_rows"),
        )
        .select_from(AlertEmbedding)
        .where(AlertEmbedding.tenant_id == tenant_id)
    )


def build_exact_rank_statement(
    tenant_id: UUID,
    profile_id: str,
    query_vector: Sequence[float],
    dimensions: int,
    limit: int,
) -> Select:
    """The exact ranking statement.

    It returns at most ``limit`` rows of
    ``(alert_id, score, title)``, ordered by the cosine distance and
    then by ``alert_id`` ascending.
    """
    query_is_zero = _is_zero_vector(query_vector)
    distance = _distance_expression(query_vector, query_is_zero, dimensions)

    inner = (
        select(
            AlertEmbedding.alert_id.label("alert_id"),
            NormalizedAlert.title.label("title"),
            distance.label("distance"),
        )
        .select_from(AlertEmbedding)
        .join(
            NormalizedAlert,
            and_(
                NormalizedAlert.id == AlertEmbedding.alert_id,
                NormalizedAlert.tenant_id == AlertEmbedding.tenant_id,
            ),
        )
        .where(
            AlertEmbedding.tenant_id
            == bindparam("tenant_id", value=tenant_id, type_=AlertEmbedding.tenant_id.type),
            AlertEmbedding.model_name
            == bindparam("profile_id", value=profile_id, type_=AlertEmbedding.model_name.type),
            AlertEmbedding.embedding_v.is_not(None),
            func.vector_dims(AlertEmbedding.embedding_v)
            == bindparam("dimensions", value=dimensions),
        )
        # The fence.  `OFFSET 0` makes the sub-select *not simple* for
        # PostgreSQL, so the planner is not allowed to pull it up: the
        # inner query keeps its own projection and its own
        # `LIMIT`/`OFFSET` semantics, and the outer query only sorts
        # what it produced.  That is a **structural guarantee**, not a
        # measured speed-up.
        #
        # The measurement of 2026-12-09 does *not* support the claim
        # that the fence is a latency optimisation: with and without
        # the fence the production statement produced the *same* plan
        # shape and the same latency (the three forms of the inner
        # sub-select were within the noise of each other in an
        # interleaved measurement).  What the fence removes is the
        # *possibility* that a particular parameter mix would lead the
        # planner to fold the sub-select away -- the code should not
        # depend on the planner's choice.  The fence changes no row of
        # the result, and it costs nothing that could be measured.
        .offset(0)
    ).subquery()

    return (
        select(
            inner.c.alert_id,
            inner.c.title,
            (literal(1.0) - inner.c.distance).label("score"),
        )
        .order_by(inner.c.distance, inner.c.alert_id)
        .limit(bindparam("limit", value=limit))
    )


def build_compatible_row_exists_statement(
    tenant_id: UUID,
    profile_id: str,
    dimensions: int,
) -> Select:
    """Whether the tenant holds a row the exact path *could* have ranked.

    The ranking statement joins the alerts, so an empty answer can mean
    two different things: the tenant holds no comparable vector at all
    (the index is not ready for this profile), or it holds comparable
    vectors whose alerts belong to another tenant (nothing matched).
    The legacy path tells the two apart, and so must the exact path --
    this statement is the difference.
    """
    return (
        select(func.count())
        .select_from(AlertEmbedding)
        .where(
            AlertEmbedding.tenant_id
            == bindparam("tenant_id", value=tenant_id, type_=AlertEmbedding.tenant_id.type),
            AlertEmbedding.model_name
            == bindparam("profile_id", value=profile_id, type_=AlertEmbedding.model_name.type),
            AlertEmbedding.embedding_v.is_not(None),
            func.vector_dims(AlertEmbedding.embedding_v)
            == bindparam("dimensions", value=dimensions),
        )
        .limit(1)
    )


def _distance_expression(
    query_vector: Sequence[float],
    query_is_zero: bool,
    dimensions: int,
):
    """The cosine distance, with the zero-norm case mapped to ``1.0``.

    ``1.0`` is the distance of a score of ``0.0``: a zero-norm vector
    has no direction, so it is no more similar to the query than an
    orthogonal vector is -- and, like an orthogonal vector, it must rank
    *above* every vector with a negative score.  Mapping it to ``NaN``
    (which is what pgvector answers) would put it below them, because
    PostgreSQL sorts ``NaN`` after every real number.

    The zero test is done *before* the distance operator runs, so the
    operator never sees a zero-norm vector and never produces a
    ``NaN``.  It is therefore correct for every pgvector version, and
    not only for the ones that answer ``NaN`` today.

    The two vectors are bound as *vectors*, not as text
    ----------------------------------------------------------------
    The query vector and the zero vector travel to PostgreSQL as
    parameters of the type ``vector``.  They used to travel as
    parameters of the type ``text`` that the statement cast to
    ``vector`` (``CAST($1::VARCHAR AS VECTOR)``).  The difference is
    not cosmetic, and it is worth ten times the latency.

    With the **custom** plan -- the plan PostgreSQL builds while it
    still knows the parameter values -- the cast is folded into a
    constant at planning time, so the vector is parsed once for the
    whole statement.  With the **generic** plan -- the plan a
    prepared statement caches after a handful of executions, which is
    what a long-lived pooled connection uses -- the parameter is
    unknown at planning time, the cast is no longer constant, and
    PostgreSQL evaluates it **once per row**: it parses the text of
    the query vector again for every row of the tenant.  At 9 000
    rows that is 9 000 parses of a 768-dimension vector.

    Binding the parameters as ``vector`` moves the parse to the moment
    the parameter is bound, which happens once per execution.  The
    values, the operators, the branches and therefore the results are
    exactly the same; only the moment of the parse moves.  The
    measurement is in ``review-artifacts/semantic-search-exact-sql-m4-2-2-2``:
    in the same session, on the same connection and with the same
    data, the statement before the change takes 918.7 ms (p50 of 30)
    and the statement after the change 91.2 ms (p50 of 30) -- a ratio
    of 10.1 -- while the custom plan costs the same in both cases.

    The text form is still what the database receives -- the value is
    handed over as text, which every driver (asyncpg included) knows
    how to send, and the database parses it with the very parser that
    wrote it.  Only the *declared type* of the parameter changed, so
    that the parse happens once per execution and not once per row.
    """
    zero_vector = [0.0] * dimensions
    return case(
        (
            bindparam("query_is_zero", value=query_is_zero, type_=Boolean),
            literal(1.0),
        ),
        (
            AlertEmbedding.embedding_v
            == cast(bindparam("zero_vector", value=zero_vector, type_=Vector()), Vector()),
            literal(1.0),
        ),
        else_=func.coalesce(
            AlertEmbedding.embedding_v.cosine_distance(
                cast(
                    bindparam(
                        "query_vector",
                        value=[float(v) for v in query_vector],
                        type_=Vector(),
                    ),
                    Vector(),
                )
            ),
            literal(1.0),
        ),
    )


def _is_zero_vector(vector: Sequence[float]) -> bool:
    """Whether the vector has a zero norm.

    ``-0.0`` counts as zero, exactly as it does for the norm pgvector
    computes.
    """
    for value in vector:
        if value != 0.0:
            return False
    return True


def rows_to_readiness(row) -> TenantIndexReadiness:
    """Read the readiness aggregate out of a result row."""
    return TenantIndexReadiness(
        total_rows=int(row.total_rows or 0),
        profile_rows=int(row.profile_rows or 0),
        profile_typed_null_rows=int(row.profile_typed_null_rows or 0),
    )


def rows_to_hits(rows) -> list[ExactHit]:
    """Read the ranked rows out of a result set."""
    return [
        ExactHit(alert_id=row.alert_id, score=float(row.score), title=row.title)
        for row in rows
    ]
