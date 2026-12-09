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
from app.services.embedding import MAX_VECTOR_DIMENSIONS


class VectorSpaceMismatch(ValueError):
    """Two vectors do not belong to the same vector space."""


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
        profile=None,
    ) -> AlertEmbedding:
        """Tenant-safe upsert: an embedding row is only ever created or
        updated when it belongs to ``tenant_id``. If the same alert_id exists
        under a different tenant (cross-tenant inconsistency), refuse instead
        of corrupting the other tenant's row.

        ``profile`` is the identity of the vector space the vector belongs
        to.  When it is given, the dimension of the vector is validated
        against it, so a vector of another space can never be stored under
        the profile of this one.

        The embedding is written **twice**: as JSONB in ``vector`` and as a
        pgvector value in ``embedding_v`` (M4.2.2.2).  Both columns are
        written by the same statement inside the caller's transaction, so
        the two representations can never disagree: either both are updated
        or neither is.  A failure of the typed write aborts the statement
        and therefore the whole upsert -- the JSONB column is never left
        updated while the typed representation is stale.

        When ``profile`` is given, ``model_name`` must be exactly
        ``profile.profile_id``.  The stored ``model_name`` is the identity
        a reader compares the stored vector against; a mismatch would
        publish a vector of one vector space under the identity of
        another, which is the very defect the profile identity exists to
        prevent.  The check happens before anything is written, so a
        mismatch cannot modify an existing row.
        """
        _validate_profile_identity(model_name, profile)
        _validate_vector(vector, profile)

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
        """Brute-force cosine similarity — replace with Qdrant in Phase 3.

        Only vectors that are compatible with the query vector are scored.
        ``profile`` is the identity of the query's vector space and is
        required: a query without a known profile would have to be
        compared by dimension alone, which is exactly the defect this
        store must not have.
        """
        if profile is None:
            raise ValueError(
                "the embedding profile of the query is required: without it "
                "the stored vectors of another model would be scored"
            )
        query_profile_id = profile.profile_id
        rows = session.execute(
            select(AlertEmbedding).where(AlertEmbedding.tenant_id == tenant_id)
        ).scalars()
        scored = score_candidates(rows, query_vector, query_profile_id)
        return scored[:limit]


def _validate_profile_identity(model_name: str, profile=None) -> None:
    """Refuse a model name that is not the identity of the profile.

    ``model_name`` is what a reader of the stored row compares against
    the identity of the query it wants to score.  It therefore has to be
    the *exact* identity of the vector space the vector belongs to -- a
    different provider, a different model tag, a different dimension or
    a different preprocessing all describe a different space, and a
    vector of one space must never be published under the identity of
    another.

    The check fails closed and happens before the first write, so a
    mismatch can neither create a row nor modify an existing one.
    """
    if profile is None:
        return
    if model_name != profile.profile_id:
        raise ValueError(
            "refusing embedding upsert: the model name "
            f"{model_name!r} is not the identity of the profile "
            f"{profile.profile_id!r}"
        )


def _validate_vector(vector, profile=None) -> None:
    """Refuse a vector that is not a finite, non-empty numeric vector.

    The checks are the ones the typed column needs as well: pgvector
    stores exactly the numbers that are validated here, so a vector that
    passes this function can always be written to ``embedding_v``.  The
    dimension is bounded by ``MAX_VECTOR_DIMENSIONS`` because pgvector
    refuses a vector with more than 16 000 dimensions -- the check is
    done here, before the write, so that the failure is a clear
    ``ValueError`` instead of an opaque database error in the middle of a
    transaction.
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
    if profile is not None and len(vector) != profile.dimensions:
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
