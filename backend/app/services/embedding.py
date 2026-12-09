"""Canonical embedding contract for alert documents and analyst queries.

Why this module exists
----------------------
Semantic search compares two vectors: the vector of an **alert document**
(written by the post-ingest worker) and the vector of an **analyst query**
(written by the search endpoint).  A similarity is only meaningful when
both vectors live in the *same* vector space, which means they must come
from the same provider, the same model, the same dimensionality and the
same preprocessing.

The repository used to have three unrelated embedding implementations:

* the worker called ``POST {OLLAMA_HOST}/api/embed`` with the **legacy**
  request field ``prompt`` and read the **legacy** response field
  ``embedding`` -- the modern endpoint with the modern field is ``input``
  and the modern response field is ``embeddings``;
* the query path loaded an in-process ``SentenceTransformer``
  (``all-MiniLM-L6-v2``, 384 dimensions) in the request handler, which
  blocked the event loop and produced a vector space that was never
  comparable with the worker's vectors;
* a third, unused client spoke the superseded single-prompt protocol
  (``prompt`` in, one ``embedding`` out) and hard-coded its own model
  constant.

This module is the single owner of the contract.  It defines

* the **profile** -- provider, exact model tag, expected dimension,
  preprocessing policy and the bounded input rule -- and therefore the
  *identity* of a vector space,
* the **document** and **query** embedding methods, which share that
  profile and differ only in the retrieval prefix the model documents,
* the Ollama adapter, which speaks the modern ``/api/embed`` contract and
  validates the answer instead of trusting it,
* the error classes that let the caller tell "the provider is unreachable"
  from "the provider answered something that is not an embedding".

The profile identity is stored next to every vector (``model_name`` of the
``alert_embeddings`` row).  A vector that was produced by another profile
is *incompatible* -- it is not a low score, and it is never scored as one.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

import httpx

from app.core.config import get_settings
from app.core.logging import get_logger

logger = get_logger(__name__)

#: The two purposes an embedding is produced for.  They share the vector
#: space; only the retrieval prefix differs.
EmbeddingPurpose = Literal["document", "query"]


class EmbeddingContractError(RuntimeError):
    """The embedding request or its answer violated the contract."""


class EmbeddingUnavailableError(EmbeddingContractError):
    """The embedding provider could not be reached or did not answer in time."""


class EmbeddingResponseError(EmbeddingContractError):
    """The provider answered with a payload that is not a valid embedding."""


@dataclass(frozen=True)
class ModelSpec:
    """What is documented about one embedding model family."""

    #: The dimension the model produces at its default size.
    dimensions: int
    #: The preprocessing policy the model documents for retrieval.
    prefix_policy: str


@dataclass(frozen=True)
class EmbeddingProfile:
    """The identity of one vector space.

    Two vectors may only be compared when their profiles are identical.
    The identity therefore covers every property that changes the meaning
    of a vector: the provider, the **exact** model tag, the dimension and
    the preprocessing (prefix) policy.
    """

    provider: str
    #: The exact model tag that is sent to the provider.
    model: str
    dimensions: int
    prefix_policy: str
    #: The maximum number of characters of input that is embedded.
    max_input_chars: int

    @property
    def profile_id(self) -> str:
        """The stable identity of this vector space (stored with each vector)."""
        return (
            f"{self.provider}:{self.model}:{self.dimensions}:"
            f"{self.prefix_policy}:{self.max_input_chars}"
        )

    def prefix(self, purpose: EmbeddingPurpose) -> str:
        """The retrieval prefix this model documents for ``purpose``."""
        return _PREFIX_POLICIES[self.prefix_policy][purpose]


@dataclass(frozen=True)
class EmbeddingResult:
    """One embedding and the space it belongs to.

    ``vector`` is an :class:`EmbeddingVector`, so the space travels with
    the numbers: a consumer that receives the result can always tell
    *which* vector space the vector belongs to.  ``profile`` is the
    profile that configured the provider request -- the same object the
    vector carries.  A result whose vector and profile disagree is a
    broken contract and is rejected by the retrieval layer.
    """

    vector: "EmbeddingVector"
    profile: EmbeddingProfile
    purpose: EmbeddingPurpose


class EmbeddingVector(list):
    """An embedding vector that knows the space it belongs to.

    It is a plain ``list`` of floats, so every consumer that only cares
    about the numbers keeps working.

    The profile is a **required** argument: the provenance of a vector
    is never implied, it is stated.  ``None`` is a statement as well --
    it says "the space of this vector could not be established" -- and
    every consumer that stores or scores a vector refuses such a
    vector instead of guessing its space from its length.
    """

    __slots__ = ("profile",)

    def __init__(self, values, profile: EmbeddingProfile | None):
        super().__init__(values)
        self.profile = profile


# ---------------------------------------------------------------------------
# The model registry
# ---------------------------------------------------------------------------

#: The retrieval prefixes the documented models require.  A prefix is part
#: of the vector space: a document embedded without it is *not* comparable
#: with a query embedded with it.
_PREFIX_POLICIES: dict[str, dict[str, str]] = {
    # Nomic Embed Text (v1 and v1.5) documents the task instruction
    # prefixes for retrieval.
    "nomic-task-prefix-v1": {
        "document": "search_document: ",
        "query": "search_query: ",
    },
    # Models without a documented retrieval prefix.
    "none": {"document": "", "query": ""},
}

#: What is documented about the model families the deployment may use.
#:
#: The key is the model *family* (the tag without its version suffix), so
#: that ``nomic-embed-text`` and ``nomic-embed-text:v1.5`` share the
#: documented dimension and prefix policy while remaining different
#: profiles -- the exact tag is part of the profile identity.
_KNOWN_MODEL_SPECS: dict[str, ModelSpec] = {
    "nomic-embed-text": ModelSpec(
        dimensions=768,
        prefix_policy="nomic-task-prefix-v1",
    ),
}

#: The default bound of the text that is handed to the provider.  It is
#: applied identically to documents and to queries, so the two paths can
#: never drift apart.
DEFAULT_MAX_INPUT_CHARS = 8000

#: The identity of a profile is stored next to every vector, in the
#: bounded column ``alert_embeddings.model_name`` (``String(100)``).
MAX_PROFILE_ID_LENGTH = 100

#: The maximum number of dimensions a stored vector may have (M4.2.2.2).
#:
#: The vectors are stored twice: as JSONB in ``alert_embeddings.vector``
#: and as a pgvector value in ``alert_embeddings.embedding_v``.  The
#: pgvector type refuses a value with more than 16 000 dimensions
#: (``vector cannot have more than 16000 dimensions``), so a profile
#: above that limit could be embedded and written to JSONB but could
#: never be stored as a typed vector.
#:
#: The policy is **fail closed**: such a profile is refused at
#: resolution time, before a single vector is produced.  The alternative
#: -- accepting the profile and silently skipping the typed write -- would
#: leave a row that the JSONB reader can serve and the exact SQL reader
#: cannot, which is exactly the "looks ready but is not" state this
#: limit exists to prevent.
#:
#: The compatibility change is deliberate and narrow: a deployment
#: configured with ``EMBEDDING_DIMENSIONS`` above 16 000 used to resolve
#: a profile and write JSONB-only embeddings.  It now fails closed with
#: an explicit error instead of producing vectors that cannot be stored
#: in the typed column.
MAX_VECTOR_DIMENSIONS = 16000


def resolve_profile(
    model: str | None = None,
    dimensions: int | None = None,
) -> EmbeddingProfile:
    """Resolve the profile of the configured embedding model.

    An unknown model family has no documented dimension and no documented
    prefix: the caller has to configure the dimension explicitly, and the
    model is used without a prefix.  Guessing a dimension for an unknown
    model would silently create a second, incompatible vector space.
    """
    settings = get_settings()
    resolved_model = (model or settings.ollama_embed_model or "").strip()
    if not resolved_model:
        raise EmbeddingContractError("no embedding model is configured")

    configured_dimensions = dimensions if dimensions is not None else settings.embedding_dimensions
    family = resolved_model.split(":", 1)[0]
    spec = _KNOWN_MODEL_SPECS.get(family)

    if spec is not None:
        resolved_dimensions = configured_dimensions or spec.dimensions
        prefix_policy = spec.prefix_policy
    else:
        if not configured_dimensions:
            raise EmbeddingContractError(
                f"embedding model {resolved_model!r} is not a known profile: "
                "configure EMBEDDING_DIMENSIONS explicitly instead of "
                "guessing the dimension of an undocumented model"
            )
        resolved_dimensions = configured_dimensions
        prefix_policy = "none"

    if resolved_dimensions <= 0:
        raise EmbeddingContractError(
            f"embedding dimension must be positive, got {resolved_dimensions}"
        )
    if resolved_dimensions > MAX_VECTOR_DIMENSIONS:
        # Fail closed (see MAX_VECTOR_DIMENSIONS): a vector of more
        # dimensions than the storage can hold is not a vector this
        # deployment may produce, so the profile is refused here rather
        # than failing later at the database.
        raise EmbeddingContractError(
            f"embedding dimension {resolved_dimensions} exceeds the maximum of "
            f"{MAX_VECTOR_DIMENSIONS} dimensions the vector storage supports"
        )

    profile = EmbeddingProfile(
        provider="ollama",
        model=resolved_model,
        dimensions=resolved_dimensions,
        prefix_policy=prefix_policy,
        max_input_chars=settings.embedding_max_input_chars,
    )
    if len(profile.profile_id) > MAX_PROFILE_ID_LENGTH:
        # The identity is stored next to every vector in a bounded column
        # (``alert_embeddings.model_name``).  A profile whose identity does
        # not fit cannot be stored, and a profile that cannot be stored
        # cannot identify a vector space.
        raise EmbeddingContractError(
            f"the embedding profile identity is {len(profile.profile_id)} "
            f"characters long and does not fit into "
            f"{MAX_PROFILE_ID_LENGTH} characters"
        )
    return profile


def active_profile() -> EmbeddingProfile:
    """The profile the deployment is configured to use."""
    return resolve_profile()


def profile_dimension(profile_id: str) -> int | None:
    """The dimension a stored profile identity declares, or ``None``.

    The identity is ``provider:model:dimensions:prefix_policy:max_input_chars``
    and the *model* may itself contain colons (``nomic-embed-text:v1.5``),
    so the fields are read from the **right**: the last field is the input
    bound, the one before it the prefix policy (a closed set), and the one
    before that the dimension.  Reading from the left would be wrong --
    ``ollama:nomic-embed-text:v1.5:768:...`` has six fields, not five.

    ``None`` means "this identity does not declare a usable dimension",
    which is the fail-closed answer for a row that was written by
    something other than this module.
    """
    parts = profile_id.split(":")
    if len(parts) < 5:
        return None
    try:
        max_input_chars = int(parts[-1])
    except (TypeError, ValueError):
        return None
    if parts[-2] not in _PREFIX_POLICIES:
        return None
    try:
        dimensions = int(parts[-3])
    except (TypeError, ValueError):
        return None
    if max_input_chars <= 0 or dimensions <= 0:
        return None
    return dimensions


def build_embedding_input(
    text: str,
    purpose: EmbeddingPurpose,
    profile: EmbeddingProfile,
) -> str:
    """The exact text that is handed to the provider.

    The retrieval prefix of the model is applied and the input is bounded
    by the same rule for documents and for queries.
    """
    bounded = text[: profile.max_input_chars]
    return f"{profile.prefix(purpose)}{bounded}"


def alert_document_text(title: str, description: str | None) -> str:
    """The text of an alert document -- the one text that is embedded.

    The post-ingest worker and the re-index run use this helper, so the
    document that is embedded today and the document that is embedded
    after a profile change cannot drift apart.
    """
    return f"{title}\n{description or ''}"


# ---------------------------------------------------------------------------
# The Ollama adapter
# ---------------------------------------------------------------------------


class OllamaEmbeddingClient:
    """HTTP adapter for the modern Ollama embedding contract.

    ``POST /api/embed`` takes ``{"model": ..., "input": ...}`` and answers
    with ``{"model": ..., "embeddings": [[...], ...]}``.  The answer names
    the model that produced it, and an answer that names another model is
    rejected instead of being returned under the configured profile.  The
    superseded single-prompt endpoint takes ``prompt`` and answers with a
    single ``embedding``; it is not spoken here, and a response in that
    shape is rejected instead of being misread.
    """

    def __init__(
        self,
        base_url: str,
        profile: EmbeddingProfile,
        timeout: float = 30.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.profile = profile
        self.timeout = timeout
        self._transport = transport

    def embed(self, text: str, purpose: EmbeddingPurpose) -> EmbeddingVector:
        """Embed one text and return the vector it produced."""
        payload = {"model": self.profile.model, "input": text}
        try:
            with httpx.Client(timeout=self.timeout, transport=self._transport) as client:
                response = client.post(f"{self.base_url}/api/embed", json=payload)
                response.raise_for_status()
                body = response.json()
        except httpx.TimeoutException as exc:
            raise EmbeddingUnavailableError(
                f"embedding provider timed out after {self.timeout}s"
            ) from exc
        except httpx.HTTPStatusError as exc:
            raise EmbeddingUnavailableError(
                "embedding provider answered with status "
                f"{exc.response.status_code}"
            ) from exc
        except httpx.HTTPError as exc:
            raise EmbeddingUnavailableError(
                f"embedding provider is unreachable: {exc}"
            ) from exc
        except ValueError as exc:
            raise EmbeddingResponseError(
                "embedding provider answered with a malformed JSON body"
            ) from exc

        return self._parse(body)

    def _parse(self, body) -> EmbeddingVector:
        if not isinstance(body, dict):
            raise EmbeddingResponseError(
                "embedding provider answered with a non-object body"
            )

        # The answer must name the model that produced it, and it must be
        # the model this request was configured with.  A vector can only
        # be compared with another vector of the same vector space, so a
        # vector of another model must never be returned under this
        # profile -- not even when its dimension happens to match.  The
        # identity is checked before anything else in the payload is
        # looked at, so an answer of an unknown model can never be
        # mistaken for an answer of the configured one.
        if "model" not in body:
            raise EmbeddingResponseError(
                "embedding provider answered without a 'model' field: the "
                "response does not name the vector space it belongs to"
            )
        answer_model = body["model"]
        if answer_model is None or not isinstance(answer_model, str):
            raise EmbeddingResponseError(
                "embedding provider answered with a non-string 'model' field"
            )
        if not answer_model:
            raise EmbeddingResponseError(
                "embedding provider answered with an empty 'model' field"
            )
        if answer_model != self.profile.model:
            raise EmbeddingResponseError(
                "embedding model mismatch: the profile expects "
                f"{self.profile.model!r}, the provider answered with "
                f"{answer_model!r}"
            )

        if "embeddings" not in body:
            if "embedding" in body:
                raise EmbeddingResponseError(
                    "embedding provider answered with the superseded "
                    "'embedding' field; the modern /api/embed contract "
                    "answers with 'embeddings'"
                )
            raise EmbeddingResponseError(
                "embedding provider answered without an 'embeddings' field"
            )

        embeddings = body["embeddings"]
        if not isinstance(embeddings, list):
            raise EmbeddingResponseError(
                "embedding provider answered with a non-list 'embeddings' field"
            )
        if len(embeddings) != 1:
            raise EmbeddingResponseError(
                "embedding provider answered with "
                f"{len(embeddings)} embeddings for a single input"
            )

        vector = embeddings[0]
        if not isinstance(vector, list):
            raise EmbeddingResponseError(
                "embedding provider answered with a non-list vector"
            )
        if not vector:
            raise EmbeddingResponseError(
                "embedding provider answered with an empty vector"
            )

        values: list[float] = []
        for value in vector:
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise EmbeddingResponseError(
                    "embedding provider answered with a non-numeric vector value"
                )
            number = float(value)
            if not math.isfinite(number):
                raise EmbeddingResponseError(
                    "embedding provider answered with a non-finite vector value"
                )
            values.append(number)

        if len(values) != self.profile.dimensions:
            raise EmbeddingResponseError(
                "embedding dimension mismatch: the profile expects "
                f"{self.profile.dimensions} dimensions, the provider "
                f"answered with {len(values)}"
            )

        return EmbeddingVector(values, self.profile)


# ---------------------------------------------------------------------------
# The service
# ---------------------------------------------------------------------------


def _default_client(profile: EmbeddingProfile) -> OllamaEmbeddingClient:
    settings = get_settings()
    return OllamaEmbeddingClient(
        base_url=settings.ollama_host,
        profile=profile,
        timeout=settings.embedding_timeout_seconds,
    )


def embed(
    text: str,
    purpose: EmbeddingPurpose,
    *,
    client: OllamaEmbeddingClient | None = None,
) -> EmbeddingResult:
    """Embed one text for ``purpose`` in the active profile.

    The profile that configured the provider request is the one that
    travels with the result: the vector carries it and the result names
    it.  The vector is never flattened into a bare list on the way out --
    a plain list would lose the identity of the vector space, and the
    retrieval layer could then only compare dimensions.

    The provenance of the answer is **checked, never assumed**.  An
    answer of another (or of an unknown) vector space is a contract
    failure and is refused; it is never relabelled under the requested
    profile.  Relabelling would publish a vector of one space under the
    identity of another -- the very defect the profile identity exists
    to prevent -- and it would do so silently, at exactly the moment
    the answer should have been rejected.
    """
    profile = getattr(client, "profile", None) if client is not None else None
    if profile is None:
        profile = active_profile()
    active = client or _default_client(profile)
    prepared = build_embedding_input(text, purpose, profile)
    raw = active.embed(prepared, purpose)
    vector = _vector_with_provenance(raw, active, profile)
    return EmbeddingResult(vector=vector, profile=profile, purpose=purpose)


def _vector_with_provenance(
    raw,
    client,
    profile: EmbeddingProfile,
) -> EmbeddingVector:
    """Bind an answer of the provider to the vector space it belongs to.

    Two shapes of answer are accepted, and only these two:

    * an :class:`EmbeddingVector` that **names** its space.  The name
      must be exactly the identity of the requested profile -- compared
      by ``profile_id``, the stable identity of the space, never by
      object identity, because the same space is described by equal
      profiles in different processes.  A vector of another space is
      refused, never relabelled.
    * a plain list of numbers -- the shape of a provider that does not
      carry the identity itself.  Such an answer is bound to the
      requested profile only when the provider *proves* it: the client
      names the profile it was configured with, and the Ollama adapter
      refuses an answer that names another model.  A client that cannot
      name its profile proves nothing, and its answer is refused.

    Everything else -- a value that is not a vector, a vector without a
    space, a vector of another space -- is an
    :class:`EmbeddingContractError`.  The caller decides what to do
    with it; this module never repairs an answer, because a repaired
    answer is a vector of an unknown space published under a known one.
    """
    if isinstance(raw, EmbeddingVector):
        if raw.profile is None:
            raise EmbeddingContractError(
                "the embedding provider answered with a vector of an unknown "
                "vector space: the identity of the space is missing"
            )
        if raw.profile.profile_id != profile.profile_id:
            raise EmbeddingContractError(
                "embedding model mismatch: the request was configured for "
                f"{profile.profile_id!r}, the vector belongs to "
                f"{raw.profile.profile_id!r}"
            )
        return raw

    if not isinstance(raw, (list, tuple)):
        raise EmbeddingContractError(
            "the embedding provider answered with a value that is not an "
            "embedding vector"
        )

    # A bare list proves nothing on its own.  The proof is the client:
    # the adapter sends the model of its profile and rejects an answer
    # that names another model, so a vector it hands out was produced
    # under that profile.
    client_profile = getattr(client, "profile", None)
    if client_profile is None:
        raise EmbeddingContractError(
            "the embedding provider answered with a bare vector and does not "
            "name the profile it was configured with: the vector space of the "
            "answer cannot be established"
        )
    if client_profile.profile_id != profile.profile_id:
        raise EmbeddingContractError(
            "embedding model mismatch: the request was configured for "
            f"{profile.profile_id!r}, the client is configured for "
            f"{client_profile.profile_id!r}"
        )
    return EmbeddingVector(list(raw), client_profile)


def embed_document(
    text: str,
    *,
    client: OllamaEmbeddingClient | None = None,
) -> EmbeddingResult:
    """Embed an alert document (the text an analyst would search for)."""
    return embed(text, "document", client=client)


def embed_query(
    text: str,
    *,
    client: OllamaEmbeddingClient | None = None,
) -> EmbeddingResult:
    """Embed an analyst query."""
    return embed(text, "query", client=client)


def get_embedding(text: str) -> EmbeddingVector:
    """The embedding of an analyst query, under its historical name.

    The returned value is an :class:`EmbeddingVector`: a plain list of
    floats that *also* carries the identity of the vector space it
    belongs to.  The identity is not optional -- the retrieval layer
    refuses to score anything against a vector whose space is unknown,
    so a caller that drops the profile breaks the contract visibly
    instead of silently degrading to a dimension comparison.
    """
    return embed_query(text).vector


def _get_model():
    """Removed: the in-process SentenceTransformer backend is gone.

    The query path used to load ``all-MiniLM-L6-v2`` in the request
    handler.  That model produced a 384-dimensional space that was never
    comparable with the vectors the worker wrote, and loading it blocked
    the event loop.  Documents and queries now share one Ollama profile.

    The hook is kept so that a caller that still reaches for an in-process
    model fails loudly instead of silently producing a second vector
    space.
    """
    raise EmbeddingContractError(
        "the in-process SentenceTransformer backend was removed: alert "
        "documents and analyst queries share one Ollama embedding profile"
    )
