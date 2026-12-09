"""Embedding contract and retrieval-correctness tests (M4.2.1).

These tests pin the *contract* between the two halves of the semantic
search: the alert documents that the post-ingest worker embeds and the
analyst queries that the search endpoint embeds.  They must belong to the
same, explicitly identified vector space.

The suite is fully offline: no model weights are downloaded, no Ollama
instance is contacted and no database is required.  The provider is
replaced by an injected ``httpx`` transport, and the route is exercised
through the real ASGI application with a stub session.

The tenant-isolation guarantees of the endpoint are proven by the real
PostgreSQL suite (``tests/test_tenant_search_isolation.py``), which is
left untouched by this task.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import threading
from collections import namedtuple
from contextlib import asynccontextmanager
from uuid import UUID, uuid4

import httpx
import pytest

os.environ.setdefault("SECRET_KEY", "ci-test-secret-key-0123456789abcdef")
os.environ.setdefault("APP_ENV", "test")

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _service():
    """The canonical embedding service module."""
    import app.services.embedding as svc

    return svc


def _require(name: str):
    """Fetch an attribute of the canonical embedding service.

    The assertion (rather than an ``AttributeError``) keeps the failure
    readable: a missing attribute means the embedding contract does not
    exist yet, which is exactly the defect this suite describes.
    """
    svc = _service()
    assert hasattr(svc, name), (
        f"app.services.embedding does not expose {name!r}: the canonical "
        "embedding contract (one explicit profile shared by alert documents "
        "and analyst queries) is missing"
    )
    return getattr(svc, name)


def _search_module():
    import app.api.v1.search as search_module

    return search_module


def _recorded_transport(payload, status: int = 200):
    """An httpx transport that records the request and answers ``payload``."""
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(status, json=payload)

    return httpx.MockTransport(handler), calls


def _profile(model: str = "nomic-embed-text", dimensions: int = 4):
    """A profile with a small, deterministic dimension."""
    return _require("resolve_profile")(model, dimensions)


def _query_result(profile, vector):
    """A typed query result, exactly as the canonical service returns it.

    The route receives an ``EmbeddingResult``: the vector *and* the profile
    that configured the provider request.  A test double that returns a
    bare list would model the defect this suite is about, not the
    contract.
    """
    vector_cls = _require("EmbeddingVector")
    result_cls = _require("EmbeddingResult")
    return result_cls(
        vector=vector_cls(list(vector), profile),
        profile=profile,
        purpose="query",
    )


def _patch_query(monkeypatch, profile, vector):
    """Let the route use a typed query result."""
    search_module = _search_module()
    monkeypatch.setattr(
        search_module, "embed_query", lambda text: _query_result(profile, vector)
    )
    return search_module


# ---------------------------------------------------------------------------
# A. the Ollama wire contract
# ---------------------------------------------------------------------------


def test_embed_request_uses_the_modern_input_field():
    """POST /api/embed takes ``input``; ``prompt`` is the legacy field."""
    profile = _profile()
    transport, calls = _recorded_transport(
        {"model": profile.model, "embeddings": [[0.1, 0.2, 0.3, 0.4]]}
    )

    client = _require("OllamaEmbeddingClient")(
        "http://ollama.invalid", profile, transport=transport
    )
    client.embed("suspicious powershell", "document")

    assert len(calls) == 1
    request = calls[0]
    assert request.url.path == "/api/embed"
    body = request.read().decode("utf-8")
    assert '"input"' in body, f"the modern /api/embed contract needs 'input': {body}"
    assert '"prompt"' not in body, f"'prompt' is the legacy field: {body}"


def test_embed_request_carries_the_configured_model():
    profile = _profile("nomic-embed-text:v1.5", 4)
    transport, calls = _recorded_transport(
        {"model": profile.model, "embeddings": [[0.1, 0.2, 0.3, 0.4]]}
    )

    client = _require("OllamaEmbeddingClient")(
        "http://ollama.invalid", profile, transport=transport
    )
    client.embed("dns beaconing", "query")

    import json

    body = json.loads(calls[0].read().decode("utf-8"))
    assert body["model"] == "nomic-embed-text:v1.5"


def test_embed_response_is_parsed_from_embeddings():
    profile = _profile()
    transport, _ = _recorded_transport(
        {"model": profile.model, "embeddings": [[0.1, 0.2, 0.3, 0.4]]}
    )

    client = _require("OllamaEmbeddingClient")(
        "http://ollama.invalid", profile, transport=transport
    )
    vector = client.embed("credential spraying", "query")

    assert list(vector) == [0.1, 0.2, 0.3, 0.4]


def test_legacy_single_embedding_response_is_rejected():
    """The legacy /api/embeddings shape must not be accepted silently."""
    profile = _profile()
    transport, _ = _recorded_transport(
        {"model": profile.model, "embedding": [0.1, 0.2, 0.3, 0.4]}
    )

    client = _require("OllamaEmbeddingClient")(
        "http://ollama.invalid", profile, transport=transport
    )
    with pytest.raises(_require("EmbeddingResponseError")):
        client.embed("malware hash", "query")


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param({}, id="no-embeddings-field"),
        pytest.param({"embeddings": []}, id="empty-embeddings-list"),
        pytest.param(
            {"embeddings": [[0.1, 0.2, 0.3, 0.4], [0.5, 0.6, 0.7, 0.8]]},
            id="two-embeddings-for-one-input",
        ),
        pytest.param({"embeddings": "not-a-list"}, id="embeddings-not-a-list"),
        pytest.param({"embeddings": [[]]}, id="empty-vector"),
        pytest.param({"embeddings": [[0.1, 0.2, 0.3]]}, id="wrong-dimension"),
        pytest.param({"embeddings": [["a", "b", "c", "d"]]}, id="non-numeric"),
        pytest.param({"embeddings": [[True, False, True, False]]}, id="boolean-values"),
        pytest.param({"embeddings": [[float("nan")] * 4]}, id="nan"),
        pytest.param({"embeddings": [[float("inf")] * 4]}, id="infinity"),
    ],
)
def test_invalid_embed_payloads_are_rejected(payload):
    profile = _profile()
    # The provider names the model it used; the embeddings payload is
    # what this test is about.  A payload may still name a model of its
    # own -- the payload wins.
    transport, _ = _recorded_transport({"model": profile.model, **payload})

    client = _require("OllamaEmbeddingClient")(
        "http://ollama.invalid", profile, transport=transport
    )
    with pytest.raises(_require("EmbeddingResponseError")):
        client.embed("anomalous privileged account", "query")


def test_embed_response_error_is_not_an_unavailability():
    """A malformed payload is a contract violation, not a transport outage."""
    profile = _profile()
    transport, _ = _recorded_transport(
        {"model": profile.model, "embeddings": [[0.1]]}
    )

    client = _require("OllamaEmbeddingClient")(
        "http://ollama.invalid", profile, transport=transport
    )
    with pytest.raises(_require("EmbeddingContractError")) as excinfo:
        client.embed("dns beaconing", "query")
    assert not isinstance(excinfo.value, _require("EmbeddingUnavailableError"))


# ---------------------------------------------------------------------------
# A2. the response model identity
# ---------------------------------------------------------------------------
#
# A vector is only comparable with another vector of the same vector
# space.  The answer of the provider therefore has to name the model
# that produced it, and it has to be the model the request was
# configured with: a vector of another model must never be returned
# under this profile, not even when its dimension happens to match.


def test_model_in_response_is_accepted():
    """An answer that names the configured model is accepted."""
    profile = _profile()
    transport, _ = _recorded_transport(
        {"model": profile.model, "embeddings": [[0.1, 0.2, 0.3, 0.4]]}
    )

    client = _require("OllamaEmbeddingClient")(
        "http://ollama.invalid", profile, transport=transport
    )
    vector = client.embed("credential spraying", "query")

    assert list(vector) == [0.1, 0.2, 0.3, 0.4]
    # The vector is bound to the profile that configured the request.
    assert vector.profile is profile


@pytest.mark.parametrize(
    "model,expected_reason",
    [
        pytest.param(None, "non-string", id="model-is-null"),
        pytest.param("", "empty", id="model-is-empty"),
        pytest.param(123, "non-string", id="model-is-not-a-string"),
    ],
)
def test_model_missing_or_malformed_is_rejected(model, expected_reason):
    """A model identity that is absent or malformed is a contract failure.

    The vector itself is well formed, so the rejection can only come
    from the model identity.  The reason is asserted as well, so that a
    malformed identity is not silently reported as a plain mismatch.
    """
    profile = _profile()
    transport, _ = _recorded_transport(
        {"model": model, "embeddings": [[0.1, 0.2, 0.3, 0.4]]}
    )

    client = _require("OllamaEmbeddingClient")(
        "http://ollama.invalid", profile, transport=transport
    )
    with pytest.raises(_require("EmbeddingResponseError")) as excinfo:
        client.embed("anomalous privileged account", "query")
    message = str(excinfo.value)
    assert expected_reason in message
    assert "model" in message


def test_model_mismatch_is_rejected():
    """A vector of another model is not returned under this profile.

    The mismatching model has the SAME dimension as the configured one,
    so a dimension-only comparison would accept this answer.  The vector
    must not be returned at all.

    The comparison is exact: a tagged variant of the same base name and
    a differently cased spelling are both a different model identity.
    """
    profile = _profile()
    mismatching = ("nomic-embed-text:v1.5", "Nomic-Embed-Text")

    for answered_model in mismatching:
        transport, _ = _recorded_transport(
            {
                "model": answered_model,
                "embeddings": [[0.1, 0.2, 0.3, 0.4]],
            }
        )

        client = _require("OllamaEmbeddingClient")(
            "http://ollama.invalid", profile, transport=transport
        )
        with pytest.raises(_require("EmbeddingResponseError")) as excinfo:
            client.embed("dns beaconing", "query")
        # The model identity is the reason for the rejection, not an
        # incidental dimension or payload problem, and the message names
        # both the configured and the answered model.
        message = str(excinfo.value)
        assert "mismatch" in message
        assert profile.model in message
        assert answered_model in message


def test_model_no_model_key_rejected():
    """An answer without a 'model' field does not name its vector space.

    The identity of the answer is the first thing that is looked at, so
    an answer that names no model is refused for that reason even when
    its payload is malformed as well.
    """
    profile = _profile()
    payloads = (
        # A well-formed payload that simply does not name its model.
        {"embeddings": [[0.1, 0.2, 0.3, 0.4]]},
        # A payload that is malformed as well: the missing model is
        # still the reason for the rejection.
        {"embeddings": "not-a-list"},
    )

    for payload in payloads:
        transport, _ = _recorded_transport(payload)

        client = _require("OllamaEmbeddingClient")(
            "http://ollama.invalid", profile, transport=transport
        )
        with pytest.raises(_require("EmbeddingResponseError")) as excinfo:
            client.embed("malware hash", "query")
        # The absence of the field is the reason, and it is reported as
        # an absent field rather than as a mismatch against the profile.
        message = str(excinfo.value)
        assert "without a 'model' field" in message
        assert "mismatch" not in message


# ---------------------------------------------------------------------------
# B. one profile for documents and queries
# ---------------------------------------------------------------------------


def test_document_and_query_use_the_same_profile():
    document = _require("resolve_profile")("nomic-embed-text", 4)
    query = _require("resolve_profile")("nomic-embed-text", 4)

    assert document.profile_id == query.profile_id
    assert document.provider == query.provider
    assert document.model == query.model
    assert document.dimensions == query.dimensions
    assert document.prefix_policy == query.prefix_policy


def test_profile_identity_separates_different_models():
    a = _require("resolve_profile")("nomic-embed-text", 4)
    b = _require("resolve_profile")("nomic-embed-text:v1.5", 4)
    assert a.profile_id != b.profile_id


def test_profile_identity_separates_different_dimensions():
    a = _require("resolve_profile")("nomic-embed-text", 4)
    b = _require("resolve_profile")("nomic-embed-text", 8)
    assert a.profile_id != b.profile_id


def test_profile_identity_separates_different_preprocessing():
    a = _require("resolve_profile")("nomic-embed-text", 4)
    b = _require("resolve_profile")("other-model", 4)
    assert a.profile_id != b.profile_id


def test_only_one_module_owns_the_ollama_embedding_wire_contract():
    """The wire contract lives in exactly one place.

    A second copy of the request/response handling is how the document
    path and the query path drift apart in the first place.
    """
    import pathlib

    app_dir = pathlib.Path(BACKEND_DIR) / "app"
    owners = []
    for path in app_dir.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        if "/api/embed" in text and "/api/embeddings" not in text:
            owners.append(str(path.relative_to(app_dir)))
    assert owners == ["services/embedding.py"], (
        "the Ollama embedding wire contract must be owned by exactly one "
        f"module (app/services/embedding.py); found: {owners}"
    )


def test_no_module_still_calls_the_legacy_embeddings_endpoint():
    import pathlib

    app_dir = pathlib.Path(BACKEND_DIR) / "app"
    legacy = [
        str(path.relative_to(app_dir))
        for path in app_dir.rglob("*.py")
        if "/api/embeddings" in path.read_text(encoding="utf-8")
    ]
    assert legacy == [], (
        "the superseded /api/embeddings endpoint must not be used any more: "
        f"{legacy}"
    )


# ---------------------------------------------------------------------------
# C. model-specific preprocessing
# ---------------------------------------------------------------------------


def test_nomic_document_input_uses_the_search_document_prefix():
    profile = _profile("nomic-embed-text:v1.5", 4)
    transport, calls = _recorded_transport(
        {"model": profile.model, "embeddings": [[0.1, 0.2, 0.3, 0.4]]}
    )

    client = _require("OllamaEmbeddingClient")(
        "http://ollama.invalid", profile, transport=transport
    )
    _require("embed_document")("Suspicious PowerShell execution", client=client)

    import json

    body = json.loads(calls[0].read().decode("utf-8"))
    assert body["input"].startswith("search_document: ")
    assert "Suspicious PowerShell execution" in body["input"]


def test_nomic_query_input_uses_the_search_query_prefix():
    profile = _profile("nomic-embed-text:v1.5", 4)
    transport, calls = _recorded_transport(
        {"model": profile.model, "embeddings": [[0.1, 0.2, 0.3, 0.4]]}
    )

    client = _require("OllamaEmbeddingClient")(
        "http://ollama.invalid", profile, transport=transport
    )
    _require("embed_query")("encoded powershell command", client=client)

    import json

    body = json.loads(calls[0].read().decode("utf-8"))
    assert body["input"].startswith("search_query: ")
    assert "encoded powershell command" in body["input"]


def test_document_and_query_prefixes_differ_for_nomic():
    profile = _profile("nomic-embed-text:v1.5", 4)
    assert profile.prefix("document") != profile.prefix("query")
    assert profile.prefix("document") == "search_document: "
    assert profile.prefix("query") == "search_query: "


def test_an_unknown_model_gets_no_nomic_prefix():
    """Nomic prefixes must not be applied to an arbitrary model."""
    profile = _require("resolve_profile")("some-other-model", 4)
    assert profile.prefix("document") == ""
    assert profile.prefix("query") == ""


def test_an_unknown_model_without_explicit_dimensions_is_rejected():
    """An unknown model has no documented dimension: the server must not guess."""
    with pytest.raises(_require("EmbeddingContractError")):
        _require("resolve_profile")("some-other-model")


# ---------------------------------------------------------------------------
# D. dimension and profile compatibility
# ---------------------------------------------------------------------------


def test_every_resolvable_profile_round_trips_through_profile_dimension():
    """The dimension a stored identity declares is read back exactly.

    The backfill (M4.2.2.2) reads the dimension out of the stored
    ``model_name`` and refuses to convert a vector whose length does not
    match it.  A profile whose identity cannot be read back would make
    every one of its rows unconvertible -- so the round trip is locked
    here for every documented family and a spread of dimensions.
    """
    from app.services.embedding import (
        _KNOWN_MODEL_SPECS,
        MAX_VECTOR_DIMENSIONS,
        profile_dimension,
        resolve_profile,
    )

    models = list(_KNOWN_MODEL_SPECS) + [
        "custom-e5",
        "nomic-embed-text:v1.5",
        "bge-m3",
    ]
    dimensions = [1, 3, 8, 64, 384, 512, 768, 1024, 1536, 4096, MAX_VECTOR_DIMENSIONS]
    for model in models:
        for dimension in dimensions:
            profile = resolve_profile(model, dimension)
            assert profile_dimension(profile.profile_id) == dimension, profile.profile_id


def test_a_stored_identity_that_is_not_ours_declares_no_dimension():
    """A foreign identity fails closed -- it never guesses a dimension."""
    from app.services.embedding import profile_dimension

    for foreign in [
        "",
        "legacy-unknown-format",
        "sentence-transformers/all-MiniLM-L6-v2",
        "ollama:custom-e5:768",
        "ollama:custom-e5:768:none",
        "ollama:custom-e5:abc:none:8000",
        "ollama:custom-e5:768:unknown-policy:8000",
        "ollama:custom-e5:0:none:8000",
        "ollama:custom-e5:768:none:0",
        "ollama:custom-e5:768:none:abc",
    ]:
        assert profile_dimension(foreign) is None, foreign


def test_a_profile_above_the_storage_limit_is_refused():
    """The profile contract fails closed above pgvector's 16 000 limit."""
    from app.services.embedding import (
        MAX_VECTOR_DIMENSIONS,
        EmbeddingContractError,
        resolve_profile,
    )

    with pytest.raises(EmbeddingContractError, match="exceeds the maximum"):
        resolve_profile("custom-e5", MAX_VECTOR_DIMENSIONS + 1)
    assert resolve_profile("custom-e5", MAX_VECTOR_DIMENSIONS).dimensions == (
        MAX_VECTOR_DIMENSIONS
    )


def test_cosine_similarity_rejects_a_dimension_mismatch():
    """A vector-space incompatibility is not a score of zero."""
    from app.vector.store import _cosine_similarity

    with pytest.raises(ValueError):
        _cosine_similarity([1.0, 0.0, 0.0], [1.0, 0.0])


def test_cosine_similarity_still_scores_equal_dimensions():
    from app.vector.store import _cosine_similarity

    assert _cosine_similarity([1.0, 0.0], [1.0, 0.0]) == pytest.approx(1.0)
    assert _cosine_similarity([1.0, 0.0], [0.0, 1.0]) == pytest.approx(0.0)


def test_equal_scores_are_ordered_deterministically():
    """Two alerts with the same score keep a stable, reproducible order.

    The secondary key is the alert id, so the same index always produces
    the same ranking -- an analyst who repeats a search sees the same
    order.
    """
    from app.vector.store import score_candidates

    class _Row:
        def __init__(self, alert_id, model_name, vector):
            self.alert_id = alert_id
            self.model_name = model_name
            self.vector = vector

    low = uuid4()
    high = uuid4()
    rows = [
        _Row(low, "p", [0.0, 1.0]),
        _Row(high, "p", [0.0, 1.0]),
    ]

    first = score_candidates(rows, [1.0, 0.0], "p")
    second = score_candidates(list(reversed(rows)), [1.0, 0.0], "p")

    # The same order, no matter in which order the rows were read.
    assert [alert_id for alert_id, _ in first] == [alert_id for alert_id, _ in second]
    # The secondary key is the alert id.
    assert [str(alert_id) for alert_id, _ in first] == sorted(
        [str(low), str(high)]
    )


def test_an_incompatible_vector_is_not_scored_at_all():
    """A vector of another space is dropped, not scored as 0.0."""
    from app.vector.store import score_candidates

    class _Row:
        def __init__(self, alert_id, model_name, vector):
            self.alert_id = alert_id
            self.model_name = model_name
            self.vector = vector

    rows = [
        _Row(uuid4(), "other-profile", [0.0, 1.0]),
        _Row(uuid4(), "active-profile", [1.0, 0.0]),
    ]

    scored = score_candidates(rows, [1.0, 0.0], "active-profile")

    assert len(scored) == 1
    assert scored[0][1] == pytest.approx(1.0)


# ---------------------------------------------------------------------------
# E. the route: a stub session, the real ASGI application
# ---------------------------------------------------------------------------


class _StubResult:
    def __init__(self, rows):
        self._rows = list(rows)

    def scalars(self):
        return self

    def all(self):
        return list(self._rows)

    def one(self):
        assert len(self._rows) == 1, f"expected exactly one row, got {len(self._rows)}"
        return self._rows[0]

    def scalar(self):
        return self._rows[0] if self._rows else None

    def scalar_one_or_none(self):
        return self._rows[0] if self._rows else None


#: The row the tenant-scoped readiness aggregate answers with.
_StubReadiness = namedtuple(
    "_StubReadiness", "total_rows profile_rows profile_typed_null_rows"
)


class _StubSession:
    """A minimal AsyncSession stand-in serving canned rows.

    The stub does not evaluate the tenant predicate -- the real tenant
    isolation is proven by the PostgreSQL suite.  The route's own tenant
    scoping is asserted separately by inspecting the compiled statement.

    The stub answers the three statements the search route issues:

    * the tenant-scoped readiness aggregate (Stage B), answered from the
      canned rows -- the rows of this suite carry no typed vector, so
      the readiness says "not fully converted" and the route serves the
      legacy path, which is what these tests are about;
    * the legacy read of the tenant's embeddings;
    * the tenant-scoped read of one alert.
    """

    def __init__(self, embeddings=(), alerts=()):
        self._embeddings = list(embeddings)
        self._alerts = list(alerts)
        self.statements = []

    async def execute(self, statement):
        self.statements.append(statement)
        from app.db.models.alert_embedding import AlertEmbedding
        from app.db.models.normalized_alert import NormalizedAlert

        names = [description["name"] for description in statement.column_descriptions]
        if "total_rows" in names:
            return _StubResult([self._readiness(statement)])

        entity = statement.column_descriptions[0]["entity"]
        if entity is AlertEmbedding:
            return _StubResult(self._embeddings)
        if entity is NormalizedAlert:
            params = statement.compile().params
            wanted = [v for v in params.values() if isinstance(v, UUID)]
            for alert in self._alerts:
                if alert.id in wanted:
                    return _StubResult([alert])
            return _StubResult([])
        raise AssertionError(f"unexpected entity in statement: {entity}")

    def _readiness(self, statement):
        """The readiness aggregate, answered from the canned rows.

        The profile of the query is the one *string* the statement binds:
        the tenant is a UUID, and the profile identity is the only other
        value the readiness aggregate carries.
        """
        params = statement.compile().params
        profile_ids = [value for value in params.values() if isinstance(value, str)]
        assert profile_ids, "the readiness aggregate must bind the profile"
        profile_id = profile_ids[0]
        profile_rows = [
            row for row in self._embeddings if row.model_name == profile_id
        ]
        typed_null_rows = [
            row for row in profile_rows if row.embedding_v is None
        ]
        return _StubReadiness(
            total_rows=len(self._embeddings),
            profile_rows=len(profile_rows),
            profile_typed_null_rows=len(typed_null_rows),
        )


class _StubUser:
    def __init__(self, tenant_id: UUID):
        self.id = uuid4()
        self.tenant_id = tenant_id
        self.email = "analyst@example.test"
        self.role = "analyst"
        self.is_active = True


@asynccontextmanager
async def _search_client(stub_session: _StubSession, tenant_id: UUID):
    """The real application with the session and the identity stubbed."""
    from app.core.dependencies import get_current_user, get_db
    from app.main import app

    app.dependency_overrides[get_db] = lambda: stub_session
    app.dependency_overrides[get_current_user] = lambda: _StubUser(tenant_id)
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            yield client
    finally:
        app.dependency_overrides.clear()


def _embedding_row(tenant_id: UUID, alert_id: UUID, model_name: str, vector):
    from app.db.models.alert_embedding import AlertEmbedding

    return AlertEmbedding(
        id=uuid4(),
        tenant_id=tenant_id,
        alert_id=alert_id,
        model_name=model_name,
        vector=list(vector),
    )


def _alert_row(tenant_id: UUID, title: str):
    from datetime import UTC, datetime

    from app.db.models.normalized_alert import NormalizedAlert

    return NormalizedAlert(
        id=uuid4(),
        tenant_id=tenant_id,
        fingerprint=f"fp-{uuid4().hex[:8]}",
        time_bucket="2026-12-01T10:00:00Z",
        source="siem",
        title=title,
        severity="high",
        status="NORMALIZED",
        detected_at=datetime.now(UTC),
        normalized_payload={},
        lifecycle_state="new",
        tags=[],
    )


async def _post_search(client, query: str = "encoded powershell", limit: int = 10):
    return await client.post(
        "/api/v1/search/semantic", json={"query": query, "limit": limit}
    )


# ---------------------------------------------------------------------------
# F. route behaviour: profile filtering, ranking, explicit outcomes
# ---------------------------------------------------------------------------


async def test_a_vector_of_another_dimension_does_not_participate_in_ranking(
    monkeypatch,
):
    """A vector of another length is incompatible, not a zero-scoring hit."""
    profile = _profile("nomic-embed-text", 4)
    _patch_query(monkeypatch, profile, [1.0, 0.0, 0.0, 0.0])

    tenant_id = uuid4()
    relevant = _alert_row(tenant_id, "Suspicious PowerShell execution")
    other = _alert_row(tenant_id, "Scheduled backup maintenance")
    stub = _StubSession(
        embeddings=[
            _embedding_row(
                tenant_id, relevant.id, profile.profile_id, [1.0, 0.0, 0.0, 0.0]
            ),
            # A legacy vector of a different length.
            _embedding_row(tenant_id, other.id, profile.profile_id, [0.0, 1.0, 0.0]),
        ],
        alerts=[relevant, other],
    )

    async with _search_client(stub, tenant_id) as client:
        resp = await _post_search(client)

    assert resp.status_code == 200, resp.text
    titles = [r.get("title") for r in resp.json()["results"]]
    assert "Suspicious PowerShell execution" in titles
    assert "Scheduled backup maintenance" not in titles


async def test_a_vector_of_another_profile_does_not_participate_in_ranking(monkeypatch):
    """A vector of another embedding space is incompatible, not a zero-scoring hit."""
    profile = _profile("nomic-embed-text", 4)
    _patch_query(monkeypatch, profile, [1.0, 0.0, 0.0, 0.0])

    tenant_id = uuid4()
    relevant = _alert_row(tenant_id, "Credential spraying from one source")
    legacy = _alert_row(tenant_id, "Legacy profile alert")
    stub = _StubSession(
        embeddings=[
            _embedding_row(tenant_id, relevant.id, profile.profile_id, [1.0, 0.0, 0.0, 0.0]),
            # A vector written by another model: different space, same length.
            _embedding_row(
                tenant_id,
                legacy.id,
                "ollama:all-MiniLM-L6-v2:384:none:8000",
                [0.0, 1.0, 0.0, 0.0],
            ),
        ],
        alerts=[relevant, legacy],
    )

    async with _search_client(stub, tenant_id) as client:
        resp = await _post_search(client)

    assert resp.status_code == 200, resp.text
    titles = [r.get("title") for r in resp.json()["results"]]
    assert "Credential spraying from one source" in titles
    assert "Legacy profile alert" not in titles


async def test_the_relevant_alert_ranks_before_the_distractors(monkeypatch):
    """Deterministic relevance ordering over a compact SIEM-style set.

    The dataset covers the alert themes of the specification: suspicious
    PowerShell / encoded command, credential spraying, anomalous privileged
    account activity, DNS beaconing, malware hash / file execution -- and
    two benign negative controls (scheduled maintenance, expected
    vulnerability scan).

    The vectors are deterministic fakes.  They validate the *retrieval
    algorithm and the contract*, not the quality of any model: no model is
    contacted and no claim about embedding quality is made here.
    """
    profile = _profile("nomic-embed-text", 4)
    _patch_query(monkeypatch, profile, [1.0, 0.0, 0.0, 0.0])

    tenant_id = uuid4()
    powershell = _alert_row(tenant_id, "Suspicious PowerShell execution")
    spraying = _alert_row(tenant_id, "Credential spraying from one source")
    privileged = _alert_row(tenant_id, "Anomalous privileged account activity")
    beaconing = _alert_row(tenant_id, "DNS beaconing to a rare domain")
    malware = _alert_row(tenant_id, "Malware hash seen in a file execution")
    maintenance = _alert_row(tenant_id, "Scheduled backup maintenance")
    scan = _alert_row(tenant_id, "Scheduled vulnerability scan")
    stub = _StubSession(
        embeddings=[
            _embedding_row(
                tenant_id, powershell.id, profile.profile_id, [0.95, 0.20, 0.00, 0.00]
            ),
            _embedding_row(
                tenant_id, spraying.id, profile.profile_id, [0.60, 0.75, 0.20, 0.00]
            ),
            _embedding_row(
                tenant_id, privileged.id, profile.profile_id, [0.20, 0.60, 0.70, 0.10]
            ),
            _embedding_row(
                tenant_id, beaconing.id, profile.profile_id, [0.10, 0.85, 0.30, 0.10]
            ),
            _embedding_row(
                tenant_id, malware.id, profile.profile_id, [0.05, 0.30, 0.20, 0.90]
            ),
            _embedding_row(
                tenant_id, maintenance.id, profile.profile_id, [0.00, 0.10, 0.95, 0.05]
            ),
            _embedding_row(
                tenant_id, scan.id, profile.profile_id, [0.02, 0.05, 0.90, 0.10]
            ),
        ],
        alerts=[
            powershell,
            spraying,
            privileged,
            beaconing,
            malware,
            maintenance,
            scan,
        ],
    )

    async with _search_client(stub, tenant_id) as client:
        resp = await _post_search(client)

    assert resp.status_code == 200, resp.text
    body = resp.json()
    titles = [r.get("title") for r in body["results"]]
    scores = [r["score"] for r in body["results"]]

    # The relevant alert comes first, the benign negative controls come last.
    assert titles[0] == "Suspicious PowerShell execution"
    assert titles.index("Suspicious PowerShell execution") < titles.index(
        "Credential spraying from one source"
    )
    assert titles.index("Scheduled backup maintenance") > titles.index(
        "Malware hash seen in a file execution"
    )
    assert titles.index("Scheduled vulnerability scan") > titles.index(
        "Malware hash seen in a file execution"
    )
    # The order is the expected one, and the scores are descending.
    assert titles == [
        "Suspicious PowerShell execution",
        "Credential spraying from one source",
        "Anomalous privileged account activity",
        "DNS beaconing to a rare domain",
        "Malware hash seen in a file execution",
        "Scheduled vulnerability scan",
        "Scheduled backup maintenance",
    ]
    assert scores == sorted(scores, reverse=True)
    # The relevance signal is a real distance, not a mismatch.
    assert scores[0] > scores[1] > scores[-1]
    assert scores[0] == pytest.approx(0.9785, abs=1e-3)


async def test_an_embedding_failure_is_not_a_successful_empty_result(monkeypatch):
    """A broken embedding service must not look like "no alerts found"."""
    search_module = _search_module()

    def _boom(text):
        raise RuntimeError("ollama is unreachable")

    monkeypatch.setattr(search_module, "embed_query", _boom)

    tenant_id = uuid4()
    stub = _StubSession(embeddings=[], alerts=[])

    async with _search_client(stub, tenant_id) as client:
        try:
            resp = await _post_search(client)
        except Exception as exc:  # pragma: no cover - the defect path
            pytest.fail(
                "the endpoint must answer an embedding failure explicitly "
                f"instead of raising: {exc!r}"
            )

    assert resp.status_code == 503, resp.text
    body = resp.json()
    assert body["results"] == []
    assert body.get("status") == "embedding_unavailable"


async def test_an_index_without_compatible_vectors_is_reported_as_not_ready(
    monkeypatch,
):
    """No comparable vector is a different outcome than "no match"."""
    profile = _profile("nomic-embed-text", 4)
    _patch_query(monkeypatch, profile, [1.0, 0.0, 0.0, 0.0])

    tenant_id = uuid4()
    stale = _alert_row(tenant_id, "Alert indexed by an older profile")
    stub = _StubSession(
        embeddings=[
            _embedding_row(
                tenant_id,
                stale.id,
                "ollama:all-MiniLM-L6-v2:384:none:8000",
                [1.0, 0.0, 0.0, 0.0],
            )
        ],
        alerts=[stale],
    )

    async with _search_client(stub, tenant_id) as client:
        resp = await _post_search(client)

    assert resp.status_code == 409, resp.text
    body = resp.json()
    assert body["results"] == []
    assert body.get("status") == "index_not_ready"


async def test_a_successful_search_without_a_match_is_ok(monkeypatch):
    profile = _profile("nomic-embed-text", 4)
    _patch_query(monkeypatch, profile, [1.0, 0.0, 0.0, 0.0])

    tenant_id = uuid4()
    stub = _StubSession(embeddings=[], alerts=[])

    async with _search_client(stub, tenant_id) as client:
        resp = await _post_search(client)

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["results"] == []
    assert body.get("status") in {"no_matches", "ok"}


async def test_the_route_queries_only_the_tenant_of_the_caller(monkeypatch):
    """The embedding query carries an explicit tenant predicate."""
    profile = _profile("nomic-embed-text", 4)
    _patch_query(monkeypatch, profile, [1.0, 0.0, 0.0, 0.0])

    tenant_id = uuid4()
    stub = _StubSession(embeddings=[], alerts=[])

    async with _search_client(stub, tenant_id) as client:
        await _post_search(client)

    assert stub.statements, "the route must query the embedding store"
    compiled = " ".join(
        str(statement.compile()) for statement in stub.statements
    )
    assert "tenant_id" in compiled
    # The tenant id is a *bound* parameter, so it is not part of the SQL
    # text; it has to be present among the bound values of the statement
    # that reads the embedding store.
    bound = [
        value
        for statement in stub.statements
        for value in statement.compile().params.values()
    ]
    assert tenant_id in bound, (
        "the embedding query must be bound to the tenant of the caller: "
        f"bound values: {bound}"
    )


# ---------------------------------------------------------------------------
# G. bounded input
# ---------------------------------------------------------------------------


async def test_an_overlong_query_is_rejected(monkeypatch):
    profile = _profile("nomic-embed-text", 4)
    _patch_query(monkeypatch, profile, [1.0, 0.0, 0.0, 0.0])

    tenant_id = uuid4()
    stub = _StubSession(embeddings=[], alerts=[])

    async with _search_client(stub, tenant_id) as client:
        resp = await _post_search(client, query="a" * 50_000)

    assert resp.status_code == 422, resp.text


@pytest.mark.parametrize("limit", [0, -1, 100_000])
async def test_an_out_of_range_limit_is_rejected(monkeypatch, limit):
    profile = _profile("nomic-embed-text", 4)
    _patch_query(monkeypatch, profile, [1.0, 0.0, 0.0, 0.0])

    tenant_id = uuid4()
    stub = _StubSession(embeddings=[], alerts=[])

    async with _search_client(stub, tenant_id) as client:
        resp = await _post_search(client, limit=limit)

    assert resp.status_code == 422, resp.text


# ---------------------------------------------------------------------------
# H. no blocking inference on the event loop
# ---------------------------------------------------------------------------


async def test_the_search_does_not_block_the_event_loop(monkeypatch):
    """A blocking embedding call must not stall the event loop."""
    search_module = _search_module()
    started = threading.Event()
    release = threading.Event()
    finished = threading.Event()

    profile = _profile("nomic-embed-text", 4)

    def _blocking_embed_query(text):
        started.set()
        release.wait(timeout=5.0)
        finished.set()
        return _query_result(profile, [1.0, 0.0, 0.0, 0.0])

    monkeypatch.setattr(search_module, "embed_query", _blocking_embed_query)

    tenant_id = uuid4()
    stub = _StubSession(embeddings=[], alerts=[])

    async with _search_client(stub, tenant_id) as client:
        task = asyncio.create_task(_post_search(client))
        await asyncio.to_thread(started.wait, 5.0)

        progressed = False
        for _ in range(20):
            await asyncio.sleep(0.01)
            if not finished.is_set():
                progressed = True
                break

        release.set()
        resp = await task

    assert progressed, (
        "the event loop was blocked while the embedding was computed: the "
        "embedding call has to be offloaded"
    )
    assert resp.status_code == 200, resp.text


# ---------------------------------------------------------------------------
# I. the real service-to-route boundary
# ---------------------------------------------------------------------------
#
# The tests above inject a *typed* query result into the route.  The
# tests below exercise the real boundary: the canonical service is called
# for real and only the HTTP transport of the Ollama provider is mocked.
# They are the regression for the defect this follow-up is about: the
# profile identity of the query was lost between the service and the
# route, so the route fell back to a dimension-only comparison and could
# score the vectors of another model.


def _activate_profile(monkeypatch, model: str = "nomic-embed-text", dimensions: int = 4):
    """Make the *configured* (active) profile a small Nomic profile."""
    from app.core.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "ollama_embed_model", model)
    monkeypatch.setattr(settings, "embedding_dimensions", dimensions)
    return _require("resolve_profile")(model, dimensions)


def _mock_provider(monkeypatch, payload):
    """Mock only the HTTP transport of the Ollama provider."""
    svc = _service()
    transport, calls = _recorded_transport(payload)

    def _client(profile):
        return svc.OllamaEmbeddingClient(
            "http://ollama.invalid", profile, transport=transport
        )

    monkeypatch.setattr(svc, "_default_client", _client)
    return calls


async def test_the_route_scores_only_vectors_of_the_profile_that_generated_the_query(
    monkeypatch,
):
    """The service-to-route boundary, with only the provider mocked.

    The route embeds the query with the *real* canonical service.  The
    vector that comes back carries the profile that configured the
    provider request, and only the stored vectors of exactly that profile
    may be scored -- a vector of another model with the *same* dimension
    is not a hit.
    """
    profile = _activate_profile(monkeypatch)
    calls = _mock_provider(
        monkeypatch, {"model": profile.model, "embeddings": [[1.0, 0.0, 0.0, 0.0]]}
    )

    tenant_id = uuid4()
    relevant = _alert_row(tenant_id, "Suspicious PowerShell execution")
    legacy = _alert_row(tenant_id, "Alert indexed by an older profile")
    stub = _StubSession(
        embeddings=[
            # The same profile as the query: eligible.
            _embedding_row(
                tenant_id, relevant.id, profile.profile_id, [1.0, 0.0, 0.0, 0.0]
            ),
            # Another model, the SAME dimension: incompatible.
            _embedding_row(
                tenant_id,
                legacy.id,
                "ollama:all-MiniLM-L6-v2:4:none:8000",
                [0.0, 1.0, 0.0, 0.0],
            ),
        ],
        alerts=[relevant, legacy],
    )

    async with _search_client(stub, tenant_id) as client:
        resp = await _post_search(client)

    assert resp.status_code == 200, resp.text
    titles = [r.get("title") for r in resp.json()["results"]]
    assert "Suspicious PowerShell execution" in titles
    assert "Alert indexed by an older profile" not in titles

    # The provider was really called through the modern contract.
    assert len(calls) == 1
    body = json.loads(calls[0].read().decode("utf-8"))
    assert body["model"] == profile.model
    assert body["input"].startswith("search_query: ")


async def test_a_same_dimension_vector_of_another_profile_is_not_ready(
    monkeypatch,
):
    """Only a foreign-profile row: the index is not ready, not a hit."""
    profile = _activate_profile(monkeypatch)
    _mock_provider(
        monkeypatch, {"model": profile.model, "embeddings": [[1.0, 0.0, 0.0, 0.0]]}
    )

    tenant_id = uuid4()
    legacy = _alert_row(tenant_id, "Alert indexed by an older profile")
    stub = _StubSession(
        embeddings=[
            _embedding_row(
                tenant_id,
                legacy.id,
                "ollama:all-MiniLM-L6-v2:4:none:8000",
                [1.0, 0.0, 0.0, 0.0],
            )
        ],
        alerts=[legacy],
    )

    async with _search_client(stub, tenant_id) as client:
        resp = await _post_search(client)

    assert resp.status_code == 409, resp.text
    body = resp.json()
    assert body["results"] == []
    assert body.get("status") == "index_not_ready"


def test_a_provider_answer_of_another_space_is_refused(monkeypatch):
    """An answer of another vector space is a contract failure.

    The service must not "repair" the answer by binding it to the
    requested profile: a vector of one space published under the
    identity of another is exactly the defect the profile identity
    exists to prevent, and it would be done silently.
    """
    svc = _service()
    profile = _activate_profile(monkeypatch)
    other = _profile("other-model", profile.dimensions)

    class _ForeignClient:
        """A client that answers with a vector of another space."""

        def __init__(self):
            self.profile = profile

        def embed(self, text, purpose):
            return svc.EmbeddingVector([0.1, 0.0, 0.0, 0.0][: profile.dimensions], other)

    with pytest.raises(svc.EmbeddingContractError, match="model mismatch"):
        svc.embed_document("a suspicious alert", client=_ForeignClient())


def test_a_provider_answer_without_a_space_is_refused(monkeypatch):
    """An answer whose space is unknown is a contract failure."""
    svc = _service()
    profile = _activate_profile(monkeypatch)

    class _UntypedClient:
        """A client that answers with a vector of an unknown space."""

        def __init__(self):
            self.profile = profile

        def embed(self, text, purpose):
            return svc.EmbeddingVector([0.1, 0.0, 0.0, 0.0][: profile.dimensions], None)

    with pytest.raises(svc.EmbeddingContractError, match="unknown"):
        svc.embed_document("a suspicious alert", client=_UntypedClient())


def test_a_bare_provider_answer_is_bound_to_the_configured_profile(monkeypatch):
    """A plain list of numbers is preserved -- when the client proves it.

    The provider contract of the adapter is what proves the space: the
    adapter sends the model of its profile and refuses an answer that
    names another model.  A client that cannot name its profile proves
    nothing, and its answer is refused.
    """
    svc = _service()
    profile = _activate_profile(monkeypatch)

    class _BareClient:
        """A client that answers with a bare list, as the contract allows."""

        def __init__(self):
            self.profile = profile

        def embed(self, text, purpose):
            return [0.1, 0.0, 0.0, 0.0][: profile.dimensions]

    result = svc.embed_document("a suspicious alert", client=_BareClient())
    assert isinstance(result.vector, svc.EmbeddingVector)
    assert result.vector.profile.profile_id == profile.profile_id
    assert result.profile.profile_id == profile.profile_id


def test_a_bare_answer_of_a_client_without_a_profile_is_refused(monkeypatch):
    """Without a client that names its profile, a bare answer proves nothing."""
    svc = _service()
    _activate_profile(monkeypatch)

    class _ProfilelessClient:
        """A client that answers with a bare list and names no profile."""

        def embed(self, text, purpose):
            return [0.1, 0.0, 0.0, 0.0]

    with pytest.raises(svc.EmbeddingContractError, match="does not name the profile"):
        svc.embed_document("a suspicious alert", client=_ProfilelessClient())


def test_the_query_helper_carries_the_profile_that_generated_it(monkeypatch):
    """The result of the production query helper names its vector space.

    The helper returns an ``EmbeddingVector``: the numbers *and* the
    identity of the space they belong to.  A vector that lost its
    profile on the way out would leave the retrieval layer with nothing
    but the dimension to compare.
    """
    profile = _activate_profile(monkeypatch)
    _mock_provider(
        monkeypatch, {"model": profile.model, "embeddings": [[1.0, 0.0, 0.0, 0.0]]}
    )

    svc = _service()

    result = svc.embed_query("encoded powershell command")
    assert result.profile.profile_id == profile.profile_id
    assert isinstance(result.vector, svc.EmbeddingVector)
    assert result.vector.profile is result.profile
    assert result.vector.profile.profile_id == profile.profile_id

    vector = svc.get_embedding("encoded powershell command")
    assert isinstance(vector, svc.EmbeddingVector)
    assert vector.profile is not None
    assert vector.profile.profile_id == profile.profile_id
    assert list(vector) == [1.0, 0.0, 0.0, 0.0]


async def test_a_query_result_without_a_profile_is_refused(monkeypatch):
    """A result without a known profile identity is a contract failure.

    The route must not silently downgrade to a dimension-only
    comparison: it answers 503 and scores nothing.
    """
    search_module = _search_module()
    svc = _service()
    vector_cls = svc.EmbeddingVector

    def _untyped(text):
        # A vector without the profile: the space is unknown.
        return svc.EmbeddingResult(
            vector=vector_cls([1.0, 0.0, 0.0, 0.0], None),
            profile=None,
            purpose="query",
        )

    monkeypatch.setattr(search_module, "embed_query", _untyped)

    tenant_id = uuid4()
    alert = _alert_row(tenant_id, "Suspicious PowerShell execution")
    stub = _StubSession(
        embeddings=[
            _embedding_row(
                tenant_id, alert.id, "ollama:nomic-embed-text:4:none:8000",
                [1.0, 0.0, 0.0, 0.0],
            )
        ],
        alerts=[alert],
    )

    async with _search_client(stub, tenant_id) as client:
        resp = await _post_search(client)

    assert resp.status_code == 503, resp.text
    body = resp.json()
    assert body["results"] == []
    assert body.get("status") == "embedding_unavailable"
