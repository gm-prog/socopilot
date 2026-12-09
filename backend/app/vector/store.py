"""PostgreSQL-backed vector store and the scoring rules of the retrieval.

The scoring rules live here -- and not in the route -- because two places
compare vectors and both have to apply the *same* rules:

* the search endpoint, which scores the stored vectors of one tenant, and
* ``VectorStore.semantic_search``, which does the same for a synchronous
  session.

A vector that does not belong to the query's vector space is **not** a low
score: it is an incompatible vector, and it never participates in the
ranking.  Silently scoring it as ``0.0`` is what made an incompatible
index look like a successful search with arbitrary results.
"""

import math
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models.alert_embedding import AlertEmbedding
from app.services.embedding import MAX_VECTOR_DIMENSIONS, EmbeddingProfile
from app.vector.exact import (
    RetrievalPath,
    build_exact_rank_statement,
    build_readiness_statement,
    rows_to_hits,
    rows_to_readiness,
    select_path,
    validate_query_vector,
)


class VectorSpaceMismatch(ValueError):
    """Two vectors do not belong to the same vector space."""


class VectorProvenanceMismatch(ValueError):
    """A vector cannot be published under the identity it does not carry.

    The vector space of a vector is part of the *data*: a vector of one
    space published under the identity of another is not a small mistake
    but a row that reads as comparable and is not.  Every refusal of
    this kind happens before the first database statement, so a rejected
    vector can neither create a row nor modify an existing one.
    """


def is_compatible(
    row_vector,
    row_profile_id: str | None,
    query_vector,
    query_profile_id: str | None,
) -> bool:
    """Whether a stored vector may be compared with the query vector.

    Two properties have to hold:

    * the **dimension** has to match -- a different length is a different
      space, whatever the model says;
    * the **profile identity** has to match -- two different models produce
      incomparable vectors even at the same length.

    The comparison fails closed.  A query without a known profile identity
    is not comparable with anything (its space is unknown, and a
    dimension-only match would admit the vectors of another model), and a
    stored row without a known profile identity is a legacy row whose
    space cannot be established -- it is never scored.
    """
    if not row_vector or not query_vector:
        return False
    if not query_profile_id:
        # The space of the query is unknown: nothing may be scored.
        return False
    if not row_profile_id:
        # The space of the stored vector is unknown: a legacy row.
        return False
    if len(row_vector) != len(query_vector):
        return False
    return row_profile_id == query_profile_id


def score_candidates(
    rows,
    query_vector,
    query_profile_id: str,
) -> list[tuple[UUID, float]]:
    """Score the compatible rows and order them by relevance.

    ``query_profile_id`` is the identity of the query's vector space and
    is required: without it nothing can be compared safely.

    The order is deterministic: the score decides, and equal scores are
    ordered by the alert id.
    """
    if not query_profile_id:
        raise ValueError(
            "the identity of the query's vector space is required to score "
            "stored vectors: a dimension-only comparison would admit the "
            "vectors of another model"
        )
    scored: list[tuple[UUID, float]] = []
    for row in rows:
        vector = row.vector
        if isinstance(vector, str):
            import json

            vector = json.loads(vector)
        if not is_compatible(vector, row.model_name, query_vector, query_profile_id):
            # A vector of another space: it is not a score, it is not a hit.
            continue
        scored.append((row.alert_id, _cosine_similarity(query_vector, vector)))

    scored.sort(key=lambda item: (-item[1], str(item[0])))
    return scored


class VectorStore:
    """Store and retrieve embeddings — stub semantic search via cosine similarity."""

    def upsert(
        self,
        session: Session,
        *,
        tenant_id: UUID,
        alert_id: UUID,
        model_name: str,
        vector: list[float],
        text_source: str = "alert_summary",
        profile: EmbeddingProfile,
    ) -> AlertEmbedding:
        """Tenant-safe upsert: an embedding row is only ever created or
        updated when it belongs to ``tenant_id``. If the same alert_id exists
        under a different tenant (cross-tenant inconsistency), refuse instead
        of corrupting the other tenant's row.

        ``profile`` is the identity of the vector space the vector belongs
        to, and it is **required**: the storage refuses to publish a vector
        whose space is not known.  The vector itself must carry that same
        identity, so a vector of another space can never be stored under
        the profile of this one -- not even when the two spaces have the
        same number of dimensions, which is exactly the case a
        dimension-only check cannot see.

        The embedding is written **twice**: as JSONB in ``vector`` and as a
        pgvector value in ``embedding_v`` (M4.2.2.2).  Both columns are
        written by the same statement inside the caller's transaction, so
        the two representations can never disagree: either both are updated
        or neither is.  A failure of the typed write aborts the statement
        and therefore the whole upsert -- the JSONB column is never left
        updated while the typed representation is stale.

        ``model_name`` must be exactly ``profile.profile_id``.  The stored
        ``model_name`` is the identity a reader compares the stored vector
        against; a mismatch would publish a vector of one vector space
        under the identity of another, which is the very defect the profile
        identity exists to prevent.  Every check happens before anything
        is read or written, so a mismatch can neither create a row nor
        modify an existing one.
        """
        _validate_profile_identity(model_name, profile)
        _validate_vector(vector, profile)
        _validate_vector_provenance(vector, profile)

        existing = session.execute(
            select(AlertEmbedding).where(
                AlertEmbedding.tenant_id == tenant_id,
                AlertEmbedding.alert_id == alert_id,
            )
        ).scalar_one_or_none()
        if existing:
            existing.vector = vector
            existing.model_name = model_name
            existing.text_source = text_source
            existing.embedding_v = list(vector)
            # One flush, one statement: the JSONB and the typed vector are
            # written together or not at all.
            session.flush()
            return existing

        cross_tenant = session.execute(
            select(AlertEmbedding.alert_id).where(AlertEmbedding.alert_id == alert_id)
        ).scalar_one_or_none()
        if cross_tenant is not None:
            raise ValueError(
                "refusing embedding upsert: alert "
                f"{alert_id} has an embedding owned by another tenant"
            )
        emb = AlertEmbedding(
            tenant_id=tenant_id,
            alert_id=alert_id,
            model_name=model_name,
            vector=vector,
            text_source=text_source,
            embedding_v=list(vector),
        )
        session.add(emb)
        session.flush()
        return emb

    def semantic_search(
        self,
        session: Session,
        *,
        tenant_id: UUID,
        query_vector: list[float],
        limit: int = 10,
        profile,
    ) -> list[tuple[UUID, float]]:
        """Exact cosine similarity, ranked by PostgreSQL.

        Only vectors that are compatible with the query vector are scored.
        ``profile`` is the identity of the query's vector space and is
        required: a query without a known profile would have to be
        compared by dimension alone, which is exactly the defect this
        store must not have.

        The ranking itself is the same one the asynchronous route uses
        (Stage B): the *shared query builder* of ``app.vector.exact``
        produces the statement, and the database computes the exact
        cosine distance, orders by it and returns the top K.  A tenant
        that is not fully converted yet -- a single current-profile row
        without its typed vector -- is served by the legacy JSONB path
        instead, so that the result is never a mixture of the two.
        """
        if profile is None:
            raise ValueError(
                "the embedding profile of the query is required: without it "
                "the stored vectors of another model would be scored"
            )
        query_profile_id = profile.profile_id
        dimensions = validate_query_vector(query_vector, query_profile_id)

        readiness = rows_to_readiness(
            session.execute(
                build_readiness_statement(tenant_id, query_profile_id)
            ).one()
        )
        path = select_path(readiness)

        if path in (RetrievalPath.NO_MATCHES, RetrievalPath.INDEX_NOT_READY):
            # Nothing comparable is stored for this tenant.
            return []

        if path is RetrievalPath.LEGACY_JSONB:
            rows = session.execute(
                select(AlertEmbedding).where(AlertEmbedding.tenant_id == tenant_id)
            ).scalars()
            scored = score_candidates(rows, query_vector, query_profile_id)
            return scored[:limit]

        hits = rows_to_hits(
            session.execute(
                build_exact_rank_statement(
                    tenant_id, query_profile_id, query_vector, dimensions, limit
                )
            ).all()
        )
        return [(hit.alert_id, hit.score) for hit in hits]


def _validate_profile_identity(model_name: str, profile: EmbeddingProfile | None) -> None:
    """Refuse a model name that is not the identity of the profile.

    ``model_name`` is what a reader of the stored row compares against
    the identity of the query it wants to score.  It therefore has to be
    the *exact* identity of the vector space the vector belongs to -- a
    different provider, a different model tag, a different dimension or
    a different preprocessing all describe a different space, and a
    vector of one space must never be published under the identity of
    another.

    A missing profile is refused as well: without the identity of the
    space there is nothing to compare ``model_name`` with, and a write
    without a known space is exactly what this check exists to prevent.

    The check fails closed and happens before the first read and before
    the first write, so a mismatch can neither create a row nor modify
    an existing one.
    """
    if profile is None:
        raise VectorProvenanceMismatch(
            "refusing embedding upsert: the embedding profile is required: "
            "without the identity of the vector space a vector could be "
            "published under an identity it does not belong to"
        )
    if model_name != profile.profile_id:
        raise VectorProvenanceMismatch(
            "refusing embedding upsert: the model name "
            f"{model_name!r} is not the identity of the profile "
            f"{profile.profile_id!r}"
        )


def _validate_vector_provenance(vector, profile: EmbeddingProfile) -> None:
    """Refuse a vector that does not name the space it belongs to.

    The vector carries the identity of the space it was produced in --
    that is what the embedding service attaches to every answer.  The
    storage publishes a vector under the identity of ``profile``, so the
    two must be the **same** identity.

    The comparison is by ``profile_id`` -- the stable identity of a
    vector space -- and never by object identity: the same space is
    described by equal profiles in different processes, and two equal
    profiles are still one space.

    A vector without a profile is refused as well.  Its space is
    unknown, and an unknown space is not "probably the right one": a
    vector of the same length as the profile is exactly the case a
    dimension check cannot see, and it is the case that publishes an
    incomparable vector as a comparable one.

    The check happens before the first read and before the first write,
    so a rejected vector can neither create a row nor modify an
    existing one.
    """
    vector_profile = getattr(vector, "profile", None)
    if vector_profile is None:
        raise VectorProvenanceMismatch(
            "refusing embedding upsert: the vector does not name the vector "
            "space it belongs to: a vector of an unknown space cannot be "
            "published under the identity of another one"
        )
    vector_profile_id = getattr(vector_profile, "profile_id", None)
    if not vector_profile_id:
        raise VectorProvenanceMismatch(
            "refusing embedding upsert: the vector does not name the vector "
            "space it belongs to: the identity of its space is empty"
        )
    if vector_profile_id != profile.profile_id:
        raise VectorProvenanceMismatch(
            "refusing embedding upsert: the vector belongs to the vector space "
            f"{vector_profile_id!r} but the upsert would publish it under "
            f"{profile.profile_id!r}"
        )


def _validate_vector(vector, profile: EmbeddingProfile) -> None:
    """Refuse a vector that is not a finite, non-empty numeric vector.

    The dimension is bounded by ``MAX_VECTOR_DIMENSIONS`` because
    pgvector refuses a vector with more than 16 000 dimensions -- the
    check is done here, before the write, so that the failure is a
    clear ``ValueError`` instead of an opaque database error in the
    middle of a transaction.  The dimension must also be the dimension
    of the profile the vector is published under.

    What this function does **not** claim: that every finite value it
    accepts can be written to ``embedding_v``.  pgvector keeps the
    values in float32, and a finite float64 outside the range of a
    float32 cannot be stored -- the storage refuses such a value with a
    database error, and that refusal aborts the whole statement, and
    with it the whole upsert.  The range belongs to the storage, which
    is the authority on it; the JSONB column is therefore never left
    updated while the typed representation is stale.
    """
    if not isinstance(vector, (list, tuple)) or not vector:
        raise ValueError("an embedding vector must be a non-empty list of numbers")
    for value in vector:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError("an embedding vector must contain only numbers")
        if not math.isfinite(float(value)):
            raise ValueError("an embedding vector must contain only finite numbers")
    if len(vector) > MAX_VECTOR_DIMENSIONS:
        raise ValueError(
            "refusing embedding upsert: the vector has "
            f"{len(vector)} dimensions but the vector storage supports at "
            f"most {MAX_VECTOR_DIMENSIONS}"
        )
    if len(vector) != profile.dimensions:
        raise ValueError(
            "refusing embedding upsert: the vector has "
            f"{len(vector)} dimensions but the profile {profile.profile_id} "
            f"expects {profile.dimensions}"
        )


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    """The cosine similarity of two vectors of the same space.

    Vectors of different lengths are not comparable: that is an error, not
    a score of zero.
    """
    if not a or not b:
        raise VectorSpaceMismatch("an embedding vector must not be empty")
    if len(a) != len(b):
        raise VectorSpaceMismatch(
            f"cannot compare vectors of different length ({len(a)} != {len(b)})"
        )
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(x * x for x in b))
    if na == 0 or nb == 0:
        return 0.0
    return dot / (na * nb)
