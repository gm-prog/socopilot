# Investigation — M4.2.1, one explicit embedding vector space for alert documents and analyst queries

Source under investigation: `backend/app/services/embedding.py`,
`backend/app/vector/store.py`, `backend/app/api/v1/search.py`,
`backend/app/workers/tasks/phase2.py`, `backend/app/services/ollama_client.py`
Investigated parent: `b2192d83be00cb3f443f8ac5a248523f59e8916b`

Every statement below was verified against the source at the pinned parent
SHA. Line numbers refer to the **parent** file unless stated otherwise.
This document is written before the production edits and is the
architecture decision record for M4.2.1 (the repository requires an ADR
for a significant architectural change — `AGENTS.md`, section F).

---

## 1. The defect, precisely

At the parent, the two halves of the semantic search did not belong to
one vector space. There were **three** embedding implementations, and
they disagreed.

### 1.1 The indexer spoke a superseded wire protocol

`backend/app/workers/tasks/phase2.py:829` (parent) — the post-ingest
embedding task:

```python
resp = client.post(
    f"{settings.ollama_host.rstrip('/')}/api/embed",
    json={"model": model, "prompt": text[:8000]},
)
resp.raise_for_status()
embedding = resp.json().get("embedding")
```

The modern Ollama embed endpoint takes **`input`** and answers with
**`embeddings`** (a list of vectors). The parent sent the superseded
`prompt` field and read the superseded singular `embedding` field. Two
consequences:

* a current Ollama answers `{"embeddings": [[...]]}` — the parent's
  `resp.json().get("embedding")` returns `None`, the worker stores
  `None`, and `VectorStore.upsert` writes a JSONB `null` into
  `alert_embeddings.vector`;
* the request carries **no** retrieval preprocessing, so a document is
  embedded as raw text.

### 1.2 The query side used a second, unrelated model

`backend/app/services/embedding.py` (parent) loaded an in-process
`SentenceTransformer`:

| | indexer | query side |
|---|---|---|
| provider | Ollama (HTTP) | in-process `SentenceTransformer` |
| model | `nomic-embed-text` (untagged tag) | `all-MiniLM-L6-v2` |
| dimensions | 768 (documented) | 384 |
| preprocessing | none | none |
| endpoint | `/api/embed` with `prompt` | local model |

A cosine similarity between a 768-dimensional Ollama vector and a
384-dimensional MiniLM vector is not defined. The parent's route never
compared them directly — it compared the **query** vector against the
stored vectors, so a document indexed by the worker and a query built by
the API landed in two different spaces and the similarity was meaningless
in both.

### 1.3 The retrieval ignored the profile that was stored with each vector

`backend/app/vector/store.py` (parent) — `_cosine_similarity`:

```python
if len(a) != len(b):
    return 0.0
```

and `backend/app/api/v1/search.py` (parent) selected **all** rows of the
tenant and scored them, ignoring `AlertEmbedding.model_name`. So a
legacy vector (unknown model, unknown dimension) was not excluded — it
was scored, and a dimension mismatch was silently converted into the
score `0.0`. A vector of a foreign space is not a low score; it is not a
score at all.

### 1.4 The query route blocked the event loop

The route is `async def semantic_search(...)`, but it called the
synchronous `get_embedding()` (a blocking HTTPS round trip) directly in
the request handler. Every other request of the process waited for the
embedding provider.

### 1.5 The outcomes were indistinguishable

The route answered `200` with an empty `results` list for "no alert
matched" — and for a broken embedding provider, and for an index that
held nothing comparable. An analyst could not tell "there is no match"
from "the search is broken".

---

## 2. Deployment and model investigation

| Question | Answer | How it was established |
|---|---|---|
| Which provider is deployed? | Ollama, local, `OLLAMA_HOST` | `backend/app/core/config.py:66`, `docker/docker-compose.yml` (service `ollama`) |
| Which embedding model is configured? | `nomic-embed-text` — an **untagged** tag | `backend/app/core/config.py:68` (parent), `.env.example:40` (parent) |
| Which model was actually pulled in a deployment? | **unknown** | the Compose file runs `ollama/ollama:latest` and never pulls a model; the tag was untagged, so the resolved version was whatever `latest` served |
| Which dimensions does the model produce? | 768 for the Nomic Embed Text family at its default size | the repository's own architecture note: `backend/app/workers/PIPELINE_ARCHITECTURE.md:79` ("Model: nomic-embed-text (768-dimensional embeddings)"); the model documentation lists 768 at the default size (v1.5 additionally offers Matryoshka output sizes) |
| Which task prefixes does the model document? | `search_document: ` for documents, `search_query: ` for queries | the Nomic Embed Text v1.5 model card (task instruction prefixes), which the M4.2.1 specification names as the source |
| Is a local Ollama reachable in this sandbox? | **no** | HTTP probe of `http://localhost:11434` → connection refused (`HTTP=000`); no Docker either |
| Can the real model be validated here? | **NOT RUN** | no Ollama, no model weights, no registry access |

Two facts follow from the table, and they decide the design:

1. the *configured* model was an untagged tag, so the vector space was
   not even reproducible across deployments — "the tag that `latest`
   happens to serve today";
2. the *query* side did not use that model at all.

So the first thing to establish is not a library but an **identity**: one
provider, one exact model tag, one dimension, one preprocessing policy —
and that identity has to be stored next to every vector and checked
before two vectors are compared.

---

## 3. Options considered

### Option A — one Ollama model/profile for document and query embeddings

The indexer and the query side use the same local Ollama model, one
pinned tag, one profile identity that is stored with every vector and
checked before scoring.

* **Pros** — aligns with the existing post-ingest worker, `OLLAMA_HOST`
  and `OLLAMA_EMBED_MODEL`; no second model in the API image; no data
  egress (the alert text never leaves the host); the HTTP call is
  offloadable to a thread pool, so the event loop stays free; the
  provider is already a deployment dependency.
* **Risks** — the local model availability and the tag pinning have to
  be made explicit (they were not); the exact Ollama API version has to
  be required (the parent mixed two protocol generations); the prefix
  and dimension details of the model are only as good as the model
  documentation, and they could not be verified at runtime in this
  sandbox.

### Option B — one in-process SentenceTransformer model for both sides

The indexer embeds with the same `all-MiniLM-L6-v2` the query side
already loads.

* **Pros** — a known 384-dimensional profile; no Ollama request in the
  query path; no dependency on a local Ollama instance.
* **Risks** — it would change the *existing* indexing task (the worker
  currently talks to Ollama); packaging and downloading model weights in
  every worker image; offline startup behaviour; CPU inference and
  thread-pool handling inside the Celery worker; and it would make every
  already stored vector legacy, i.e. a full re-index of the whole
  corpus — for a model whose retrieval quality for SIEM alert summaries
  was never measured. The local Ollama already provides embedding
  inference off-process, which is the better fit for the worker.

### Option C — another model/provider (hosted embedding API, a second
vector database, a reranker)

* **Pros** — a hosted provider would remove the local-model availability
  question.
* **Cons** — it sends tenant alert text to a third party (data egress,
  explicitly out of scope for M4.2.1), it adds a runtime dependency and
  a new failure mode (network, quota, credential), and it does not
  address the actual defect: the contract. The specification also rules
  out a second vector database and a reranker.

### Decision

**Option A**, with the following explicit refinements:

1. the model tag is **pinned exactly** (`nomic-embed-text:v1.5`), not an
   untagged alias;
2. the profile identity — provider, exact tag, dimensions, preprocessing
   policy, input bound — is a single string that is stored with every
   vector (`alert_embeddings.model_name`) and compared before two vectors
   are scored;
3. the modern Ollama embed contract is the only protocol that is spoken;
   the superseded one is not supported and not silently accepted;
4. the retrieval prefixes are applied **only** for the model family that
   documents them, and the preprocessing policy is part of the profile
   identity;
5. a vector of another profile or of another dimension is **excluded**,
   never scored as `0.0`;
6. the four outcomes (match, no match, provider failure, index not
   ready) are distinguishable through stable status codes.

### Architecture decision record (M4.2.1)

> **Decision.** Alert documents and analyst queries are embedded by one
> canonical service (`backend/app/services/embedding.py`) into one
> explicitly identified vector space: the local Ollama provider, the
> pinned model tag `nomic-embed-text:v1.5`, 768 dimensions, the Nomic
> retrieval prefixes (`search_document:` / `search_query:`), and a bound
> of 8000 characters. The identity of that space is stored with every
> vector and is checked before two vectors are compared. A vector that
> does not match the active profile is not scored.
>
> **Consequences.** (a) Semantic search is explicit about its state: it
> answers `409 index_not_ready` for a tenant whose vectors belong to
> another profile instead of returning an arbitrary ranking. (b) A
> profile change requires a re-index; the strategy is the idempotent,
> resumable, tenant-scoped run in `REINDEX_RUNBOOK.md`. (c) The
> in-process `SentenceTransformer` backend is removed — it produced a
> second, incomparable vector space and blocked the event loop. (d) The
> provider must implement the modern embed contract; the superseded one
> is not supported.

---

## 4. The chosen design

### 4.1 The profile

```
provider            ollama            (local; OLLAMA_HOST)
model               nomic-embed-text:v1.5   (exact tag)
dimensions          768
preprocessing       nomic-task-prefix-v1    (search_document: / search_query:)
max input chars     8000
profile identity    ollama:nomic-embed-text:v1.5:768:nomic-task-prefix-v1:8000
```

The identity is a string, not a row of columns: `alert_embeddings` has
one row per alert (unique on `alert_id`) and a single `model_name`
column (`String(100)`), and the identity of a vector space is exactly the
kind of value that column is meant for. The specification asks whether
an additive migration is warranted; it is not:

* the existing column already stores the model of a vector and is
  already bounded;
* the migration would have to add a second identity column for the
  dimension and a third for the preprocessing policy, while the vector
  length itself (in the JSONB) already carries the dimension;
* an additive migration cannot mark the existing rows as legacy —
  `model_name` at the parent holds the bare tag `nomic-embed-text`,
  which is *not* the new profile identity, so every existing row is
  automatically classified as an unknown/legacy profile by the strict
  comparison. The rows stay readable and are never deleted; they are
  replaced by the re-index.

The strict comparison is the safety property: a row whose `model_name`
is not exactly the active profile identity is *incompatible*, and
incompatible rows are excluded — never scored.

### 4.2 The wire contract

```
POST {OLLAMA_HOST}/api/embed
{"model": "nomic-embed-text:v1.5", "input": "search_document: <text>"}

-> 200 {"embeddings": [[ ... 768 floats ... ]]}
```

* exactly one input, exactly one vector out;
* the answer is validated: a list, of the expected length, of finite
  numbers, of the profile's dimension;
* a response in the superseded shape (`{"embedding": [...]}`) is
  rejected explicitly, not misread;
* a transport failure, a timeout and a malformed answer are different
  error classes (`EmbeddingUnavailableError` vs `EmbeddingResponseError`).

**Decision on `truncate`.** The specification allows either
`truncate: false` (fail fast) or explicit bounded/truncation semantics
that are recorded as part of the profile. This implementation uses the
second: the input is bounded to 8000 characters *before* the call, the
same bound for documents and for queries, and the bound is part of the
profile identity. A silent provider-side truncation would make the
vector depend on a provider default that is not part of the identity.

**Decision on the minimum Ollama version.** The legacy protocol is not
supported: the deployment requires an Ollama that implements the modern
embed endpoint, and the Compose stack pins the model explicitly
(`ollama-pull` service) instead of relying on a `latest` alias. The
exact minimum upstream version was **not** verified in this sandbox (no
Ollama, no network access to the upstream release notes); the
requirement is stated in terms of the *protocol*, not a version number.

### 4.3 The retrieval

The route filters by the tenant of the authenticated caller, filters by
the active profile, and scores what is left. The scoring rules live in
`app/vector/store.py` (`score_candidates`), because the route and
`VectorStore.semantic_search` must apply the same rules:

* a dimension mismatch → excluded (not `0.0`);
* a profile mismatch → excluded;
* equal scores → ordered by the alert id, so the order is reproducible;
* the alert metadata is fetched with an explicit tenant predicate.

### 4.4 The outcomes

| Situation | HTTP | `status` |
|---|---|---|
| matches | 200 | `ok` |
| the tenant has no embedding at all, or no alert matched | 200 | `no_matches` |
| the provider is unreachable, timed out or violated the contract | 503 | `embedding_unavailable` |
| the tenant has vectors, but none belongs to the active profile | 409 | `index_not_ready` |

The response schema gained the `status` field; `openapi.json` was
regenerated with the repository's own process
(`backend/scripts/export_openapi.py`).

### 4.5 The re-index

Because the profile identity is part of the vector, a profile change
invalidates the stored vectors of every tenant. The strategy is
described in `REINDEX_RUNBOOK.md`; the implementation is
`backend/app/services/reindex.py` with the command
`backend/scripts/reindex_embeddings.py` and the database-backed tests in
`backend/tests/test_embedding_reindex_db.py`. It is idempotent
(the same row per alert is overwritten), resumable (the plan selects the
alerts whose profile differs), tenant-scoped (at every read and every
write), bounded (batches) and non-destructive (nothing is deleted; a
failed embedding leaves the previous vector in place).

**No production data was re-indexed.** The sandbox has no production
database and no Ollama instance; the re-index was exercised only against
the disposable local PostgreSQL with an injected embedding function.

---

## 5. What was explicitly *not* done

* no `normalized_alerts.embedding` migration — the 384-dimensional
  pgvector column is a separate path and stays untouched;
* no second vector database, no reranker, no hosted provider, no data
  egress, no frontend change, no auth change, no change of the alert
  workflow;
* no change to the tenant-isolation suite: it is executed unchanged
  (7 passed);
* no claim about model quality, digest, runtime latency or the real
  dimensions of the deployed model — no Ollama instance was reachable,
  so the real-model check is **NOT RUN**;
* no deletion of legacy vectors.
