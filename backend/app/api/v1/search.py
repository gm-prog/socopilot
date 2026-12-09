from fastapi import APIRouter, Response, status
from pydantic import BaseModel, Field, field_validator
from uuid import UUID
from typing import Literal, Optional

from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from app.core.config import get_settings
from app.core.dependencies import CurrentUserDep, DbSession, TenantDep
from app.core.logging import get_logger
from app.services.embedding import EmbeddingContractError, embed_query
from app.db.models.alert_embedding import AlertEmbedding
from app.db.models.normalized_alert import NormalizedAlert
from app.vector.exact import (
    QueryVectorContractError,
    RetrievalPath,
    build_compatible_row_exists_statement,
    build_exact_rank_statement,
    build_readiness_statement,
    rows_to_hits,
    rows_to_readiness,
    select_path,
    validate_query_vector,
)
from app.vector.store import score_candidates

logger = get_logger(__name__)

router = APIRouter(prefix="/search", tags=["search"])

#: The outcome of one semantic search.  The distinction matters: "no alert
#: matched" is a successful search, while an unusable embedding service or
#: an index that holds no comparable vector is not.
SearchStatus = Literal["ok", "no_matches", "embedding_unavailable", "index_not_ready"]


class SemanticSearchRequest(BaseModel):
    query: str = Field(min_length=1)
    limit: int = Field(default=5, ge=1)

    @field_validator("query")
    @classmethod
    def _bound_query(cls, value: str) -> str:
        """Reject an unbounded analyst text before it reaches the provider."""
        max_chars = get_settings().semantic_search_max_query_chars
        if len(value) > max_chars:
            raise ValueError(
                f"the query must not be longer than {max_chars} characters"
            )
        return value

    @field_validator("limit")
    @classmethod
    def _bound_limit(cls, value: int) -> int:
        max_limit = get_settings().semantic_search_max_limit
        if value > max_limit:
            raise ValueError(f"the limit must not be greater than {max_limit}")
        return value


class SemanticSearchResult(BaseModel):
    alert_id: UUID
    score: float
    title: Optional[str] = None


class SemanticSearchResponse(BaseModel):
    results: list[SemanticSearchResult]
    message: str = "Success"
    status: SearchStatus = "ok"


@router.post(
    "/semantic",
    response_model=SemanticSearchResponse,
    responses={
        409: {"description": "The tenant's semantic index holds no comparable vector."},
        503: {"description": "The embedding service is unavailable or violated its contract."},
    },
)
async def semantic_search(
    body: SemanticSearchRequest,
    db: DbSession,
    tenant_id: TenantDep,
    current_user: CurrentUserDep,
    response: Response,
) -> SemanticSearchResponse:
    """Tenant-scoped semantic search over alert embeddings.

    Tenant identity comes exclusively from the authenticated user
    (TenantDep -> get_current_user); the request body cannot override it.
    Both the embedding query and the alert fetch carry explicit tenant_id
    predicates, and a result is only returned when the embedding's
    referenced alert belongs to the same tenant.

    The query vector and the stored vectors must belong to the same
    embedding profile.  A vector of another profile or of another length is
    incompatible and is not scored -- it is not a low-scoring hit.
    """
    tenant_uuid = UUID(str(tenant_id))

    # The embedding call is a blocking HTTP round trip.  A synchronous call
    # in an async route blocks the event loop for every other request, so
    # it is offloaded to the thread pool.
    #
    # The call returns the typed result of the canonical service: the
    # vector *and* the profile that configured the provider request.
    try:
        result = await run_in_threadpool(embed_query, body.query)
    except EmbeddingContractError as exc:
        logger.warning("semantic_search_embedding_unavailable error=%s", exc)
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return SemanticSearchResponse(
            results=[],
            message="Embedding service unavailable",
            status="embedding_unavailable",
        )
    except Exception as exc:
        # The provider failed in a way the contract does not classify.  The
        # tenant must see an explicit "the embedding service is unavailable"
        # and not an empty result list that would look like "no alert
        # matched"; the traceback stays in the log.
        logger.exception("semantic_search_embedding_failed error=%s", exc)
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return SemanticSearchResponse(
            results=[],
            message="Embedding service unavailable",
            status="embedding_unavailable",
        )

    # The identity of the query's vector space travels with the result.
    # Without it, only the dimension could be compared -- and a vector of
    # another model with the same length would be scored as if it
    # belonged to this space.  The route therefore fails closed: an
    # unknown profile is a contract failure, not a weaker comparison.
    profile = getattr(result, "profile", None)
    query_profile_id = getattr(profile, "profile_id", None)
    vector = getattr(result, "vector", None)
    vector_profile_id = getattr(getattr(vector, "profile", None), "profile_id", None)
    if not query_profile_id or vector_profile_id != query_profile_id:
        logger.error(
            "semantic_search_query_profile_unknown "
            "result_profile=%s vector_profile=%s comparison=none",
            query_profile_id,
            vector_profile_id,
        )
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return SemanticSearchResponse(
            results=[],
            message="Embedding service unavailable",
            status="embedding_unavailable",
        )

    # The vector has to be usable before it is compared with anything:
    # finite, of the dimension its profile declares, and of a profile
    # whose identity is known.  The check happens before the first
    # database statement, so a broken contract cannot read or write
    # anything.
    try:
        dimensions = validate_query_vector(vector, query_profile_id)
    except QueryVectorContractError as exc:
        logger.error("semantic_search_query_vector_invalid error=%s", exc)
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return SemanticSearchResponse(
            results=[],
            message="Embedding service unavailable",
            status="embedding_unavailable",
        )

    # Explicit tenant predicate: never scan other tenants' embeddings.
    #
    # Stage B: the ranking happens in the database, but only where the
    # database can see the *whole* answer.  The readiness of the tenant
    # is checked first (one tenant-scoped aggregate, no vector
    # materialization); a tenant that is not fully converted is served
    # by the complete legacy path below, never by a mixture.
    readiness = rows_to_readiness(
        (await db.execute(build_readiness_statement(tenant_uuid, query_profile_id))).one()
    )
    path = select_path(readiness)
    logger.info(
        "semantic_search_path path=%s total_rows=%d profile_rows=%d typed_null_rows=%d",
        path.value,
        readiness.total_rows,
        readiness.profile_rows,
        readiness.profile_typed_null_rows,
    )

    if path is RetrievalPath.NO_MATCHES:
        # Nothing has been indexed for this tenant at all: the search
        # itself succeeded and there is simply nothing to match.
        return SemanticSearchResponse(
            results=[], message="No matching alerts", status="no_matches"
        )

    if path is RetrievalPath.INDEX_NOT_READY:
        # The tenant holds vectors, but none of them belongs to the
        # vector space of this query: the index was written by another
        # embedding profile and has to be re-indexed.  That is not
        # "no alert matched".
        response.status_code = status.HTTP_409_CONFLICT
        return SemanticSearchResponse(
            results=[],
            message="Semantic index is not ready for this tenant",
            status="index_not_ready",
        )

    if path is RetrievalPath.LEGACY_JSONB:
        return await _legacy_search(
            db=db,
            tenant_uuid=tenant_uuid,
            vector=vector,
            query_profile_id=query_profile_id,
            limit=body.limit,
            response=response,
        )

    return await _exact_sql_search(
        db=db,
        tenant_uuid=tenant_uuid,
        vector=vector,
        query_profile_id=query_profile_id,
        dimensions=dimensions,
        limit=body.limit,
        response=response,
    )


async def _exact_sql_search(
    *,
    db,
    tenant_uuid: UUID,
    vector,
    query_profile_id: str,
    dimensions: int,
    limit: int,
    response: Response,
) -> SemanticSearchResponse:
    """The exact SQL path: PostgreSQL ranks, the database decides.

    One statement ranks the tenant's vectors and returns the top K
    together with the title of the alert -- the alert is joined *before*
    the limit, so an embedding whose alert belongs to another tenant
    neither leaks nor consumes one of the K slots.  There is no second
    statement per result: the metadata travels with the ranking.

    The count of statements therefore depends on the outcome:

    * the ordinary **result-bearing** path issues **one** statement
      (the ranking); the route adds the readiness aggregate, so the
      route issues **two**;
    * the **empty-ranking** branch issues **one more** statement -- the
      compatibility check that tells "the tenant holds no comparable
      vector" apart from "comparable vectors, but no alert matched".
      The two are different answers (``index_not_ready`` and
      ``no_matches``), so the question needs its own statement.

    The branch changes no response semantics: it does not invent a
    score, and it does not change the status of the result-bearing
    path.
    """
    hits = rows_to_hits(
        (
            await db.execute(
                build_exact_rank_statement(
                    tenant_uuid, query_profile_id, vector, dimensions, limit
                )
            )
        ).all()
    )

    if not hits:
        # An empty answer has two possible meanings, and the legacy path
        # tells them apart: the tenant may hold no comparable vector at
        # all (the index is not ready), or it may hold comparable
        # vectors whose alerts belong to another tenant (nothing
        # matched).
        comparable = (
            await db.execute(
                build_compatible_row_exists_statement(
                    tenant_uuid, query_profile_id, dimensions
                )
            )
        ).scalar()
        if comparable:
            return SemanticSearchResponse(
                results=[], message="No matching alerts", status="no_matches"
            )
        response.status_code = status.HTTP_409_CONFLICT
        return SemanticSearchResponse(
            results=[],
            message="Semantic index is not ready for this tenant",
            status="index_not_ready",
        )

    return SemanticSearchResponse(
        results=[
            SemanticSearchResult(
                alert_id=hit.alert_id,
                score=round(hit.score, 4),
                title=hit.title,
            )
            for hit in hits
        ]
    )


async def _legacy_search(
    *,
    db,
    tenant_uuid: UUID,
    vector,
    query_profile_id: str,
    limit: int,
    response: Response,
) -> SemanticSearchResponse:
    """The legacy path: the JSONB vectors in, Python scoring out.

    It is the reference implementation of the ranking rules and the
    fallback for every tenant that is not fully converted yet.  It
    reads the tenant's embeddings and scores them in the process --
    which is exactly why the exact SQL path replaces it as soon as the
    typed column is complete for the tenant.
    """
    res = await db.execute(
        select(AlertEmbedding).where(AlertEmbedding.tenant_id == tenant_uuid)
    )
    rows = res.scalars().all()

    scored = score_candidates(rows, vector, query_profile_id)
    if not scored:
        if rows:
            # The tenant holds vectors, but none of them belongs to the
            # vector space of this query: the index was written by another
            # embedding profile and has to be re-indexed.  That is not
            # "no alert matched".
            response.status_code = status.HTTP_409_CONFLICT
            return SemanticSearchResponse(
                results=[],
                message="Semantic index is not ready for this tenant",
                status="index_not_ready",
            )
        # Nothing has been indexed for this tenant at all: the search
        # itself succeeded and there is simply nothing to match.
        return SemanticSearchResponse(
            results=[], message="No matching alerts", status="no_matches"
        )

    matches = scored[:limit]

    results: list[SemanticSearchResult] = []
    for alert_id, score in matches:
        # Tenant-scoped alert fetch (no unscoped Session.get): both the id
        # and the tenant must match, and the embedding's referenced alert
        # must belong to the requesting tenant before any metadata is
        # returned.
        alert = (
            await db.execute(
                select(NormalizedAlert).where(
                    NormalizedAlert.id == alert_id,
                    NormalizedAlert.tenant_id == tenant_uuid,
                )
            )
        ).scalar_one_or_none()
        if alert is None:
            # Embedding/alert tenant mismatch: never leak that the id exists.
            continue
        results.append(
            SemanticSearchResult(
                alert_id=alert_id,
                score=round(score, 4),
                title=alert.title,
            )
        )

    if not results:
        return SemanticSearchResponse(
            results=[], message="No matching alerts", status="no_matches"
        )

    return SemanticSearchResponse(results=results)
