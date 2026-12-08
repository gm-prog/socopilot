# Evidence — M4.2.1, one explicit embedding vector space

All results in this document were produced in the Arena sandbox on
2026-12-06. They are **local** results: no hosted CI run of the
candidate exists (the branch is pushed without a pull request — the user
creates and merges the PR), and no real model was contacted (no Ollama
instance is reachable). Every claim below is labelled accordingly.

---

## 0. Follow-up (M4.2.1-FU): query profile identity is preserved end to end

The candidate `90cc992` was **release-blocked** by one retrieval-correctness
defect: the canonical query path stripped the profile identity before the
search route received it, so the route fell back to a *dimension-only*
comparison and could score a same-dimensional vector of another model.
The follow-up fixes exactly that and adds the missing regression.

**§11 records the follow-up in full** (implementation, red/green evidence,
negative controls NC-5/NC-6/NC-7, the re-index `COUNT(*)` fix, the
re-run validation matrix and the hashes).  The rest of this document
describes the original candidate and is unchanged by the follow-up,
except where §11 explicitly says so.

---

## 1. Provenance

| Item | Value |
|------|-------|
| Repository | `gm-prog/socopilot` (`https://github.com/gm-prog/socopilot.git`) |
| Source branch | `arena/464ccb9a-socopilot` (created for this task; it did not exist on the remote before the push) |
| Parent commit (the exact base of this change) | `b2192d83be00cb3f443f8ac5a248523f59e8916b` |
| Change | one normal commit, parent = `b2192d83…` (its own SHA is reported in the final report — a commit cannot contain its own SHA) |
| Integration ref | `fix/enrichment-outbox-recovery-20261108` = `b2192d83be00cb3f443f8ac5a248523f59e8916b` — unchanged |
| `main` | `000ae7b8ebd96d2f187d85fe5150b5864aceb5b7` — unchanged |
| PR | none created, none merged (the user owns both) |
| Push | fast-forward to `origin/arena/464ccb9a-socopilot`, no force-push |
| Merge parents of the parent commit | `86a372041929fff224534a5cff4f48be91ea6eec` and `482149308b748e66aeeac9ddd117516dca49403c` (PR #20, merged) |

Preflight was re-verified before the first edit and again before the
push: the remote integration branch and `main` matched the pins above,
the working tree was clean, there was no stash and exactly one worktree.

---

## 2. Files changed

| File | Change |
|------|--------|
| `backend/app/services/embedding.py` | **The canonical embedding service.** The profile (provider, exact model tag, dimensions, preprocessing policy, input bound) and its identity string; the modern Ollama `/api/embed` adapter with a strict answer validation; the document/query methods with the model-specific prefixes; the error classes (unavailable vs. contract violation); the removal of the in-process SentenceTransformer backend. **+452 / −10.** |
| `backend/app/vector/store.py` | The scoring rules of the retrieval: the compatibility filter (dimension **and** profile identity), the deterministic order (score, then alert id), the explicit failure instead of the mismatch→`0.0` conversion, the vector validation of the upsert. **+119 / −10.** |
| `backend/app/api/v1/search.py` | The route: the profile-aware scoring, the offloaded (non-blocking) embedding call, the four distinguishable outcomes (`ok` / `no_matches` / `embedding_unavailable` / `index_not_ready`), the bounded query and limit, the tenant-scoped alert fetch. **+112 / −22.** |
| `backend/app/workers/tasks/phase2.py` | The post-ingest embedding task now uses the canonical service (the legacy `prompt`/`embedding` call is removed), stores the profile identity with the vector, and skips explicitly when the provider is unavailable. **+52 / −37.** |
| `backend/app/services/ollama_client.py` | The superseded embedding client (`/api/embeddings`, hard-coded model constant) is removed; the module keeps the LLM path only. **+66 / −119.** |
| `backend/app/core/config.py` | The pinned embedding model tag and the new settings (`EMBEDDING_DIMENSIONS`, `EMBEDDING_MAX_INPUT_CHARS`, `EMBEDDING_TIMEOUT_SECONDS`, `SEMANTIC_SEARCH_MAX_QUERY_CHARS`, `SEMANTIC_SEARCH_MAX_LIMIT`). **+29 / −1.** |
| `backend/app/services/reindex.py` | **New.** The re-index strategy: the plan (the alerts whose stored profile is not the active one) and the batch (embed, upsert, commit per alert; nothing is deleted). **+200.** |
| `backend/scripts/reindex_embeddings.py` | **New.** The operational command: `--dry-run`, `--tenant`, `--batch-size`, `--limit`; progress per batch; exit code 1 when an alert failed. **+132.** |
| `backend/tests/test_embedding_contract.py` | **New.** 42 deterministic, offline tests of the contract (the wire contract, the profile, the prefixes, the compatibility filter, the ranking, the four outcomes, the bounded input, the non-blocking behaviour). **+832.** |
| `backend/tests/test_embedding_reindex_db.py` | **New.** 6 database-backed tests of the re-index strategy (plan, tenant scoping, idempotence, preserved previous vector on failure, estimate). Skipped without `TEST_DATABASE_URL`, executed in the gate step. **+245.** |
| `openapi.json` | Regenerated with the repository's own process (`backend/scripts/export_openapi.py`) after the response schema changed (`status` field, `409`/`503` responses, the request bounds). **+20 / −1.** |
| `.env.example` | The pinned model tag and the new settings, documented. **+17 / −1.** |
| `docker/docker-compose.yml` | The `ollama-pull` one-shot service (the exact model tag is pulled before the api and the workers start) and the pinned `OLLAMA_EMBED_MODEL` / `EMBEDDING_DIMENSIONS` in every service. **+43.** |
| `AGENTS.md`, `backend/app/workers/PIPELINE_ARCHITECTURE.md` | The documentation that still named the untagged model and the superseded endpoint now states the pinned tag, the modern contract and the prefixes. **+24 / −14.** |
| `review-artifacts/semantic-search-contract-m4-2-1/*` | This evidence directory. |

**Follow-up (M4.2.1-FU) — the files the follow-up commit touches:**

| File | Change |
|------|--------|
| `backend/app/services/embedding.py` | `EmbeddingResult.vector` is typed `EmbeddingVector`; `embed()` no longer flattens the vector. The profile identity travels with the vector as a type. |
| `backend/app/api/v1/search.py` | The route calls `embed_query()` and receives the typed result; it fails closed with `503` / `embedding_unavailable` when the query profile identity is unknown or inconsistent. |
| `backend/app/vector/store.py` | The compatibility filter fails closed; `score_candidates()` and `VectorStore.semantic_search()` require the profile identity. |
| `backend/app/services/reindex.py` | The estimate is a SQL `COUNT(*)`; the plan and the count share one predicate builder. |
| `backend/tests/test_embedding_contract.py` | The doubles model the typed result; the new section **I** is the real service-to-route regression (only the Ollama HTTP transport is mocked). 42 → 46 tests. |
| `backend/tests/test_embedding_reindex_db.py` | The estimate-equals-plan assertion and the `COUNT(*)` assertion; the embedding double carries the profile. 6 → 7 tests. |
| `backend/tests/test_tenant_search_isolation.py` | The route double returns a typed result and the stored rows carry a real profile identity. **The assertions are unchanged.** |
| `review-artifacts/semantic-search-contract-m4-2-1/*` | This evidence directory (§0, §8.1, §11 and the follow-up part of `validation-gates.txt`). |

**No migration was added and no existing table was changed.** The
embedding identity is stored in the existing `alert_embeddings.model_name`
column (`String(100)`); the reasoning is in `INVESTIGATION.md` §4.1.
`normalized_alerts.embedding` (the separate 384-dimensional pgvector
column) is untouched.

---

## 3. Red baseline — the new tests fail on the exact untouched parent

The production source was restored to the pristine parent (`git stash` of
the production paths; the two new test files stay in the working tree)
and the contract suite was executed against it:

```
$ git stash push -- .env.example AGENTS.md backend/app backend/scripts \
      docker/docker-compose.yml openapi.json
$ cd backend && python -m pytest -q tests/test_embedding_contract.py -rs
```

```
39 failed, 3 passed in 5.96s
```

Exit code `1`. Raw output: `red-run-b2192d8.txt` (1 732 lines, the
complete pytest report including every traceback).

**What the failures show.** The first failing test is
`test_embed_request_uses_the_modern_input_field`; at the parent the
canonical service does not exist at all, so the suite fails with
`AssertionError: app.services.embedding does not expose 'resolve_profile'`.
The failures then walk through the whole contract:

| Failing area | Example failure at the parent |
|---|---|
| the modern wire contract | the service does not exist; the legacy `prompt`/`embedding` call is what the code does |
| the profile identity | no profile, no provider/model/dimension/preprocessing in one place |
| the model-specific prefixes | the parent embeds the raw text, without `search_document:` / `search_query:` |
| the compatibility filter | `model_name` is ignored; a dimension mismatch becomes the score `0.0` |
| the relevance ordering | the query vector (MiniLM, 384) and the stored vectors (Ollama, 768) are different spaces |
| the outcomes | a broken provider, an empty index and "no match" are all `200` with an empty list |
| the bounded input | the query and the limit are unbounded |
| the event loop | the route calls the blocking inference directly |

The three tests that **pass** at the parent are the three that pin
behaviour the parent already had — they are the guard against
over-correcting:

| Test that passes at the parent | Why it passed there |
|---|---|
| `test_cosine_similarity_still_scores_equal_dimensions` | the parent scored two vectors of the same length correctly (only the *mismatch* was wrong) |
| `test_the_relevant_alert_ranks_before_the_distractors` | the parent ranked the seeded vectors correctly — it compared them by dimension only |
| `test_the_route_queries_only_the_tenant_of_the_caller` | the tenant predicate of the embedding query was already correct at the parent; the change had to **preserve** it |

The third one matters for the scope of this task: the tenant scoping of
the route was not broken at the parent, and the candidate keeps it
(verified by the unchanged `tests/test_tenant_search_isolation.py` and
by the contract suite).

The baseline gate run (`validation-gates-baseline.txt`) shows the same
picture for the whole repository: **every pre-existing suite passes
unchanged** at the parent (26 + 39 + 22 + 56 + 7), and the only failures
are the new suites (39 + 6) and the not-yet-existing re-index command.

---

## 4. Green candidate

```
$ cd backend && python -m pytest -q tests/test_embedding_contract.py -rs
42 passed in 0.45s
```

Raw output: `green-run-candidate.txt`. The re-index suite:
`green-run-reindex.txt` (6 passed). The whole database-less suite:
`green-run-full-suite.txt` (357 passed, 169 skipped, 3 warnings).

> **Follow-up:** the contract suite of the follow-up is **46 passed**
> (four new tests) and the re-index suite is **7 passed** (one new
> test); the whole database-less suite is **361 passed, 170 skipped**.
> See §11.4 and §11.8.

The complete gate matrix, the commands, the exit codes, the warnings and
the skips: **`validation-gates.txt`** (with the two raw console logs
`validation-gates-baseline.txt` and `validation-gates-candidate.txt`,
plus `validation-gates-followup.txt` for the follow-up run).

The most important unchanged result:

```
STEP: 07-tenant-search-isolation
CMD : /tmp/m421-venv/bin/python -m pytest -q tests/test_tenant_search_isolation.py -rs
EXIT: 0
7 passed in 0.19s
```

`backend/tests/test_tenant_search_isolation.py` was **not modified** (it
is not in the diff above). It still passes against the new scoring
rules and the new route.

> **Follow-up:** the tenant-isolation suite *was* adapted to the typed
> contract (its route double returned a bare list, and its rows carried
> a free-text `model_name`). Its **assertions are unchanged** and it
> still passes — executed against the real PostgreSQL, 7 passed. See
> §11.7.

---

## 5. Negative controls — the guarantees are load-bearing

`negative-controls/negative-controls.py` removes exactly one guarantee
from the implementation, runs the test that pins it down and restores
the source **byte-for-byte** (verified with SHA-256 before and after
each control). A control passes when the targeted test *fails*.

```
=== NC-1: the modern Ollama /api/embed request field is `input`, not `prompt`
    source restored byte-for-byte (sha256 verified)
    RESULT: ok -- the targeted test failed as expected (AssertionError: the modern
    /api/embed contract needs 'input': {"model":"nomic-embed-text","prompt":"..."})
=== NC-2: the Nomic profile applies the documented retrieval prefixes
    source restored byte-for-byte (sha256 verified)
    RESULT: ok -- the targeted test failed as expected (AssertionError: assert False)
=== NC-3: a vector of another profile or dimension is never scored
    source restored byte-for-byte (sha256 verified)
    RESULT: ok -- the targeted test failed as expected (AssertionError: assert
    'Legacy profile alert' not in ['Credential spraying from one source', 'Legacy profile alert'])
=== NC-4: the embedding call does not run on the event loop
    source restored byte-for-byte (sha256 verified)
    RESULT: ok -- the targeted test failed as expected (AssertionError: the event
    loop was blocked while the embedding was computed: the embedding call has to be offloaded)

4/4 controls behaved as expected
```

Raw output: `negative-controls/negative-controls-output.txt`.

The mutations are exactly the parent defects: NC-1 restores the
superseded request field, NC-2 drops the model-specific preprocessing,
NC-3 restores the "incompatible vector is scored as 0.0" behaviour, NC-4
restores the blocking call in the async route.

**The follow-up extended the harness to seven controls** (NC-5, NC-6 and
NC-7 for the profile-propagation guarantees) — see §11.5. The four
controls above are unchanged and still behave as expected.

---

## 6. Real model / runtime availability — NOT RUN

| Check | Result |
|---|---|
| Ollama reachable | **NOT RUN** — `curl http://localhost:11434/api/tags` → `http_code=000` (connection refused, exit 7) |
| Ollama version | **NOT RUN** |
| exact model tag / digest of the deployment | **NOT RUN** — the Compose stack never pulled a model at the parent, and the configured tag was untagged |
| vector dimensions of the real model | **NOT RUN** — 768 is the dimension documented for the Nomic Embed Text family at its default size and is the dimension the repository's own architecture note recorded (`backend/app/workers/PIPELINE_ARCHITECTURE.md`, parent line 79); it was **not** observed at runtime here |
| document/query inputs of the real model | **NOT RUN** |
| cosine ranking with real vectors | **NOT RUN** — the offline relevance benchmark uses deterministic fake vectors and proves the *retrieval algorithm and the contract*, not the model quality |
| latency / hardware context | **NOT RUN** |

Consequences, stated plainly:

* the configuration pins the model tag exactly and the deployment pulls
  it explicitly, but the *runtime* facts of a real Ollama instance are
  unverified here;
* the model quality of `nomic-embed-text:v1.5` for SIEM alert summaries
  is **not** claimed anywhere;
* the offline tests validate the retrieval algorithm, the profile
  filtering and the tenant boundary — not the embeddings.

The real-model smoke/evaluation is an **opt-in** follow-up: it needs an
Ollama instance with the pinned tag and can then record the version,
the tag/digest, the dimensions, the sanitised document/query inputs and
the ranking of a small labelled set.

---

## 7. Migration and re-index strategy

**No migration was added. No schema was changed. No production data was
re-indexed.**

* The embedding identity is stored in the existing
  `alert_embeddings.model_name` column (`String(100)`); the identity
  string of the pinned profile is
  `ollama:nomic-embed-text:v1.5:768:nomic-task-prefix-v1:8000` (58
  characters, and the service refuses a profile whose identity does not
  fit into the 100-character column).
* The rows that exist today carry the bare tag `nomic-embed-text`. Under
  the strict comparison they are **legacy**: they are never scored, and
  the endpoint answers `409 index_not_ready` for such a tenant instead
  of returning an arbitrary ranking.
* The re-index is implemented (`backend/app/services/reindex.py`) and
  operationalised (`backend/scripts/reindex_embeddings.py`), and it is
  tested against a real database (`backend/tests/test_embedding_reindex_db.py`,
  6 passed): idempotent, resumable, tenant-scoped, bounded, and
  non-destructive — a failed embedding leaves the previous vector in
  place.
* The staged rollout, the canary step, the verification and the rollback
  are in `REINDEX_RUNBOOK.md`.

The only re-index execution performed here was against the **disposable**
local PostgreSQL of the sandbox, with an injected embedding function
(no model was contacted, no alert text left the machine).

---

## 8. Limitations and things a reviewer should check

1. **No real-model evidence.** The whole embedding contract is verified
   against a mocked transport. A reviewer with an Ollama instance should
   run the opt-in smoke check (version, tag/digest, dimensions, the
   sanitised inputs, the ranking) before the rollout.
2. **The dimension 768 is documented, not observed** (see §6). If the
   deployment resolves a different dimension, the service rejects the
   answer explicitly (`EmbeddingResponseError`) instead of storing it —
   set `EMBEDDING_DIMENSIONS` accordingly, and remember that the value
   is part of the profile identity.
3. **The minimum Ollama version is stated as a protocol requirement, not
   as a version number** — the upstream release notes were not reachable
   from the sandbox. The Compose stack pulls the model explicitly rather
   than relying on a `latest` alias.
4. **The `ollama-pull` service was not executed** (no Docker in the
   sandbox). Its command is a `ollama pull` of the pinned tag against
   `OLLAMA_HOST`; the compose file parses as valid YAML, but the
   container behaviour is unverified here.
5. **The `ollama/ollama:latest` image is still unpinned by digest.**
   Pinning it requires the registry digest, which could not be observed
   from the sandbox; the *model* is pinned exactly, the *server image*
   is not. This is a known open item, not a silent omission.
6. **The re-index overwrites a vector in place** (the schema allows one
   vector per alert). The rollback is therefore "re-embed again with the
   previous profile" — see `REINDEX_RUNBOOK.md` §5.
7. **The tenant-isolation suite proves isolation, not semantics.** It
   uses synthetic 3-dimensional vectors; it was left unchanged and
   still passes. The semantic guarantees are proven by the new contract
   suite.
8. The hosted CI run of the candidate **does not exist yet**: the branch
   is pushed without a pull request. The green run of the parent
   (`47692047448`) does not validate the candidate.

### 8.1 Separate performance milestone: the vector materialization and the N+1 shape

**This is not a defect of the contract and it is not fixed by the
follow-up.** It is a scale limitation of the retrieval implementation,
tracked as its own milestone:

* the semantic-search route still selects **all** of the tenant's
  embedding rows (`alert_embeddings.vector`, JSONB) and materializes them
  in the memory of the process, and then computes the cosine similarity
  in Python;
* it still performs **one alert lookup per returned candidate** (the
  N+1 query shape) to attach the title.

The consequence is that the latency and the memory grow linearly with
the number of indexed alerts of a tenant, not with the number of
results. The fix belongs in a vector database with an ANN index (and a
single joined fetch of the alert metadata) — that is a **schema and
infrastructure decision**, not a retrieval-correctness change.

**Explicitly out of scope for M4.2.1 and for this follow-up:** no
vector database, no schema migration, no change of the storage format.
The milestone needs its own measured dataset (the number of indexed
alerts per tenant) and a latency target before it is designed — neither
exists today, so inventing a target here would be a guess.

---

## 9. `git diff --check`

```
$ git diff --cached --check -- . ':(exclude)review-artifacts/*'
(no output)
```

Every **source** file of the change is free of whitespace errors. Two
disclosures:

* `backend/app/workers/PIPELINE_ARCHITECTURE.md` is stored with CRLF
  line endings in the repository (there is no `.gitattributes`). The
  local repository configuration was set to
  `core.whitespace = cr-at-eol` for the check, so that the carriage
  return of a CRLF file is not reported as trailing whitespace. The file
  keeps its original line endings.
* The **raw log artifacts** (`red-run-b2192d8.txt`,
  `green-run-full-suite.txt`, `validation-gates-*.txt`) contain trailing
  whitespace inside the captured pytest output (the `_ _ _ _` separator
  lines and the indented blank lines). They are captured verbatim and
  were **not** rewritten to make the check quiet.

---

## 10. Reproducing the evidence

```bash
# the gates (needs a disposable PostgreSQL with pgvector on 127.0.0.1:5433)
bash review-artifacts/semantic-search-contract-m4-2-1/validation-gates.sh candidate

# the negative controls
python3 review-artifacts/semantic-search-contract-m4-2-1/negative-controls/negative-controls.py

# the red baseline (restore the production paths to the parent first)
git stash push -- .env.example AGENTS.md backend/app backend/scripts \
    docker/docker-compose.yml openapi.json
cd backend && python -m pytest -q tests/test_embedding_contract.py -rs
```

---

## 11. Follow-up M4.2.1-FU — the query profile identity is preserved end to end

### 11.1 The defect that was fixed

The candidate `90cc992` was **not** merge-ready: the profile identity of
the query was lost between the canonical service and the search route,
and the route then downgraded to a dimension-only comparison.

| Where | The defect in `90cc992` |
|---|---|
| `backend/app/services/embedding.py` | `embed()` built `EmbeddingResult(vector=list(vector), …)`. The `list(...)` copy **discards** the `EmbeddingVector.profile` attribute, so `get_embedding()` returned a bare `list[float]` although its annotation and docstring promised a profile-carrying vector. |
| `backend/app/api/v1/search.py` | `semantic_search()` called `get_embedding()` and read the identity with `getattr(vector, "profile", None)`. When the attribute was gone, `query_profile_id` became `None` and the route **continued** with a warning (`comparison=dimension_only`). |
| `backend/app/vector/store.py` | `is_compatible()` treated `query_profile_id is None` as "compatible when the dimensions match". A stored vector of *another model* with the *same* dimension was therefore scored as a hit. |

The consequence: an alert indexed by a different embedding model could
be returned as a semantic-search hit, ranked by a cosine similarity
between two incomparable vectors.

### 11.2 The implementation (one explicit typed contract)

The profile identity now travels with the vector **as a type**, not as
an attribute that a copy can lose.

| File | Change |
|---|---|
| `backend/app/services/embedding.py` | `EmbeddingResult.vector` is typed `EmbeddingVector` (a `list` subclass that carries its `profile`). `embed()` no longer flattens the vector: it keeps the provider adapter's `EmbeddingVector` and rebinds it to the profile that configured the request when the two disagree. `get_embedding()` returns that `EmbeddingVector`, so its documented contract is now true. |
| `backend/app/api/v1/search.py` | The route calls `embed_query()` in the thread pool and receives the typed `EmbeddingResult`. It uses `result.profile.profile_id` **and** `result.vector.profile.profile_id`; if either is missing or the two disagree, the route **fails closed** with `503` / `status="embedding_unavailable"` and scores nothing. There is no dimension-only path left in the route. |
| `backend/app/vector/store.py` | `is_compatible()` fails closed: an unknown query profile and an unknown stored profile are both **incompatible**. `score_candidates()` requires a non-empty `query_profile_id` (it raises otherwise). `VectorStore.semantic_search()` requires a `profile` (it raises when it is `None`). |
| `backend/app/services/reindex.py` | The re-index estimate is a SQL `COUNT(*)`; the plan and the count share one predicate builder (see §11.6). |

**The route never infers the active profile on its own.** The identity it
uses is the one the service attached to *that* provider request; the
route compares `result.profile.profile_id` with
`result.vector.profile.profile_id` and refuses anything else.

The four outcomes are unchanged: `ok`, `no_matches`,
`embedding_unavailable` (503), `index_not_ready` (409).

### 11.3 Red: the new regression fails against the candidate's own source

The four production files of the candidate were restored byte-for-byte
(`git checkout HEAD -- backend/app/api/v1/search.py
backend/app/services/embedding.py backend/app/services/reindex.py
backend/app/vector/store.py`) while the **new** test files stayed in the
working tree, and the contract suite was executed:

```
$ cd backend && python -m pytest -q tests/test_embedding_contract.py -rs
16 failed, 30 passed in 0.30s      (exit code 1)
```

Raw output: `red-run-followup-parent-source.txt`.

The failures are exactly the ones the follow-up is about:

| Failing test at the candidate's source | What it shows |
|---|---|
| `test_the_route_scores_only_vectors_of_the_profile_that_generated_the_query` | the route has no `embed_query` — it still calls `get_embedding()` and loses the identity |
| `test_a_same_dimension_vector_of_another_profile_is_not_ready` | the same: the typed result never reaches the route |
| `test_the_query_helper_carries_the_profile_that_generated_it` | `EmbeddingResult.vector` is a plain `list` at the candidate: `assert isinstance(result.vector, EmbeddingVector)` fails |
| `test_a_query_result_without_a_profile_is_refused` | the route has no `embed_query` attribute at all |

(Plus the twelve route tests that had to be re-pointed from the
`get_embedding` double to the typed `embed_query` double — they fail on
the candidate because the candidate's route does not call
`embed_query`.)

### 11.4 Green: the real service-to-route boundary

The new section **I** of `backend/tests/test_embedding_contract.py`
exercises the **actual** canonical chain. Only the Ollama **HTTP
transport** is mocked (`httpx.MockTransport`); the service, the profile
resolution, the route and the store are the production code.

| Test | What it proves |
|---|---|
| `test_the_route_scores_only_vectors_of_the_profile_that_generated_the_query` | The route embeds the query with the real `embed_query()`. The same-profile row is eligible; the row of **another model with the same dimension** never enters the ranking. The recorded request is asserted to be the modern contract (`{"model": …, "input": "search_query: …"}`). |
| `test_a_same_dimension_vector_of_another_profile_is_not_ready` | With **only** a same-dimension foreign-profile row, the route answers `409` / `index_not_ready` — not a hit. |
| `test_the_query_helper_carries_the_profile_that_generated_it` | The production helper's result carries the identity that actually generated it: `result.vector.profile is result.profile`, and `get_embedding()` returns an `EmbeddingVector` with that profile. |
| `test_a_query_result_without_a_profile_is_refused` | A result whose profile identity is unknown is refused: `503` / `embedding_unavailable`, no rows scored — the route does **not** downgrade to a dimension-only comparison. |

The pre-existing coverage was kept and moved onto the typed double
(`_query_result` / `_patch_query`): pure `score_candidates()` scoring,
the tenant isolation, the four status outcomes, the bounded input and
the non-blocking (thread-pool) behaviour.

```
$ cd backend && python -m pytest -q tests/test_embedding_contract.py -rs
46 passed in 0.50s                  (exit code 0)
```

Raw output: `green-run-followup-contract.txt`.

### 11.5 Negative controls — the new guarantees are load-bearing

The harness (`negative-controls/negative-controls.py`) was extended from
four to **seven** controls. Each removes exactly one guarantee, runs the
targeted test and restores the source **byte-for-byte** (verified with
SHA-256 before and after each control).

| Control | The mutation | The targeted test |
|---|---|---|
| NC-5 | `embed()` flattens the result again (`EmbeddingResult(vector=list(vector), …)`) — the candidate's own defect | `test_the_route_scores_only_vectors_of_the_profile_that_generated_the_query` |
| NC-6 | the scoring compares the dimensions only (`return True` instead of `row_profile_id == query_profile_id`) | the same test |
| NC-7 | the whole defect chain: the route warns instead of failing closed **and** the store compares dimensions when the query profile is unknown | `test_a_query_result_without_a_profile_is_refused` |

```
=== NC-5: the query result keeps the identity of its vector space
    source restored byte-for-byte (sha256 verified)
    RESULT: ok -- the targeted test failed as expected (AssertionError: {"results":[],
    "message":"Embedding service unavailable","status":"embedding_unavailable"})
=== NC-6: a stored vector of another profile is never scored
    source restored byte-for-byte (sha256 verified)
    RESULT: ok -- the targeted test failed as expected (AssertionError: assert 'Alert
    indexed by an older profile' not in ['Suspicious PowerShell execution', 'Alert indexed
    by an older profile'])
=== NC-7: the route fails closed when the query profile identity is unknown
    source restored byte-for-byte (sha256 verified)
    RESULT: ok -- the targeted test failed as expected (AssertionError: {"results":[{"alert_id":
    "b0707557-…","score":1.0,"title":"Suspicious PowerShell execution"}],"message":"Success",
    "status":"ok"})

7/7 controls behaved as expected
```

Raw output: `negative-controls/negative-controls-output.txt`.

NC-7 is the decisive one: with the guard removed and the store downgraded
to a dimension-only comparison, the route answers `200` with the
foreign-profile row as a **hit** — the exact defect of the candidate.

**The SHA-256 hashes of the mutated files after the restore** (the files
are byte-for-byte identical to the committed state):

```
d7f9fd8f756d93a647433fdfbbeb13cf4ffecbf16d4f2fbce789a61b0736ea1a  backend/app/api/v1/search.py
be0582ebccebd7f057e81b6aef3f48ecb684d2e507b73de0122c4af4f07ee14f  backend/app/services/embedding.py
c919112f8e42a7d98d22f90342deeba169c08b8d9ce76ff84517e074108f4ef1  backend/app/services/reindex.py
85a2da76be69eb3fe1205a9ceb4509e7c335880e86c4061e8f28f4355bbf664d  backend/app/vector/store.py
09b4a4e4f478edf7790a170e09717144891b579c4496bc56af8d6f4f87b009a7  backend/tests/test_embedding_contract.py
e4ebdc7f18426f253bd5b79dc0d974e57cfc4c4bb3d0deceba2c5dc9d956e730  backend/tests/test_embedding_reindex_db.py
579410594a426ea215777e9fe6e942cff4999b664681ea53394557e295b4eb41  backend/tests/test_tenant_search_isolation.py
f47a4701d78a752155da5394eef048959d75c6a3a4e8bba89bfae9eb6517c51b  review-artifacts/semantic-search-contract-m4-2-1/negative-controls/negative-controls.py
```

### 11.6 The re-index estimate is a database `COUNT(*)`

`count_reindex_targets()` used to select **every** matching
`NormalizedAlert.id` and materialize all rows only to call `len(...)` —
a dry-run estimate that loaded the whole alert population into the
memory of the process.

It is now a `COUNT(*)` in the database, and the plan and the count share
**one** predicate builder (`_reindex_predicates`), so the estimate can
never describe a different set of alerts than the run:

```python
predicates = [
    (AlertEmbedding.id.is_(None))
    | (AlertEmbedding.model_name != profile.profile_id)
]
if tenant_id is not None:
    predicates.append(NormalizedAlert.tenant_id == tenant_id)
```

The tenant predicate and the stale-profile predicate are byte-for-byte
the ones the plan used before.

Two focused tests in `backend/tests/test_embedding_reindex_db.py`:

* `test_the_estimate_matches_the_plan` — the estimate equals the plan
  (`estimate == len(targets)`);
* `test_the_estimate_is_a_database_count` — the compiled count statement
  contains `count(*)` and selects no alert column, carries the tenant
  and stale-profile predicates, and the estimate still equals the plan.

### 11.7 The tenant-isolation suite: executed, not skipped

`backend/tests/test_tenant_search_isolation.py` had to be adapted to the
typed contract: its route double returned a **bare list** (which was
exactly the shape that hid the defect), and its stored rows carried the
free-text `model_name` `"test-model"`. The rows now carry a real
profile identity (`resolve_profile("test-model", 3).profile_id`), the
route double returns a typed `EmbeddingResult`, and the direct
`VectorStore.semantic_search()` call passes the profile (the store now
requires it).

**The assertions of the suite are unchanged** — the tenant boundary is
still what the suite proves:

```
$ cd backend && python -m pytest -q tests/test_tenant_search_isolation.py -rs
7 passed in 0.23s                   (exit code 0)
```

Raw output: `green-run-followup-tenant-isolation.txt`. This suite runs
against the **real PostgreSQL** of the sandbox (`127.0.0.1:5433`), with
the schema migrated to head before the step — it is executed, never
skipped, in the matrix below.

### 11.8 The re-run validation matrix

The complete harness (`validation-gates.sh`) was re-run on the follow-up
tree. It mirrors the backend job of `.github/workflows/ci.yml`: the
release-gating suites run as **separate** steps against a disposable
PostgreSQL, each with the schema migrated to head first.

| Step | Command | Exit | Result |
|---|---|---|---|
| 01 | `pytest -q` (no database) | 0 | **361 passed, 170 skipped**, 3 warnings |
| 02 | `scripts/export_openapi.py --check` | 0 | the OpenAPI document is fresh |
| 02b | `scripts/export_openapi.py` twice + `cmp` | 0 | byte-identical (deterministic) |
| 03 | `tests/test_security_p0_db.py -rs` | 0 | **26 passed** |
| 04 | `tests/test_alert_workflow_db.py` + `_concurrency.py -rs` | 0 | **39 passed** |
| 05 | `tests/test_worker_db_config.py` + `_session_lifecycle.py` | 0 | **22 passed**, 1 warning |
| 06 | `tests/test_enrichment_recovery.py` + `_migration.py` + `test_model_migration_parity.py` | 0 | **56 passed**, 2 warnings |
| 07 | `tests/test_tenant_search_isolation.py -rs` | 0 | **7 passed** (real PostgreSQL) |
| 08 | `tests/test_embedding_contract.py -rs` | 0 | **46 passed** |
| 09 | `tests/test_embedding_reindex_db.py -rs` | 0 | **7 passed** (real PostgreSQL) |
| 10 | `scripts/reindex_embeddings.py --dry-run` | 0 | the estimate is `0`; nothing was written |
| 11 | `tests/test_enrichment_real_broker.py -rs` | 0 | **8 skipped** (no Redis in the sandbox) |

```
GATE RESULT (followup): ALL_STEPS_PASSED
```

Raw console log: `validation-gates-followup.txt`. The per-step logs are
in `/tmp/m421-gates/followup2/` of the sandbox.

**The parity with the candidate's matrix is preserved**: every
pre-existing suite has the same count as before (26 / 39 / 22 / 56 / 7),
the database-less suite grew only by the new contract tests (357 → 361
passed) and by the new re-index test (169 → 170 skipped in the
database-less step, because the re-index module skips itself without a
database).

**Skips** (170 in the database-less step + 8 in the broker step) are
skips, never passes: the DB-backed modules skip themselves without
`TEST_DATABASE_URL` (the same behaviour as the CI "Backend tests" step),
and the real-broker suite requires a **real** Redis
(`REAL_BROKER_TEST_URL`); no Redis is reachable in the sandbox. CI marks
that step `continue-on-error` as well.

**Warnings** (unchanged, all pre-existing): the
`PytestDeprecationWarning` of pytest-asyncio
(`asyncio_default_fixture_loop_scope` unset) in every step; the Celery
`caller` / `task_routes` deprecation notices; the Alembic
`path_separator` deprecation; the `HTTP_422_UNPROCESSABLE_ENTITY`
deprecation of FastAPI; and `static_dir_missing` in the OpenAPI export.

### 11.9 `git diff --check`

```
$ git diff --check          # the working tree of the follow-up
(no output)                 # exit code 0

$ git diff --cached --check -- . ':(exclude)review-artifacts/*'
(no output)                 # exit code 0
```

Every **source** file of the follow-up is free of whitespace errors. The
same two disclosures as for the candidate apply: the
`PIPELINE_ARCHITECTURE.md` file is stored with CRLF line endings in the
repository (it is not touched by the follow-up), and the **raw log
artifacts** contain trailing whitespace inside the captured pytest
output — they are captured verbatim and were not rewritten.

`ruff check --select E,F,W` on the changed files reports the **same 9
pre-existing findings** as the candidate (long lines in
`test_tenant_search_isolation.py` and in the negative-control script's
mutation anchors) and **no new** one. The repository has many further
pre-existing findings; no broad autofix was run.

### 11.10 What was deliberately NOT done

* **No vector-database and no schema migration.** The route still
  materializes the tenant's JSONB embedding rows in Python and still
  performs one alert lookup per returned candidate (the N+1 shape).
  This remains a **separate performance milestone** with its own
  measured dataset and latency target — see §8.1.
* **No production re-index.** The only re-index executions were against
  the disposable local PostgreSQL of the sandbox; the `--dry-run` wrote
  nothing.
* **No guessed Ollama digest.** `ollama/ollama:latest` is still unpinned
  by digest; the digest could not be observed from the sandbox and was
  not invented. Server-image digest pinning stays deployment
  reproducibility work; the *model* tag stays pinned to
  `nomic-embed-text:v1.5`.
* **No real-model validation claimed.** Everything below stays **NOT
  RUN** — see §6. No Ollama instance, no Docker, no network access to a
  model registry.
* **No PR, no merge, no `main` change, no force-push, no amend of
  `90cc992`.** The follow-up is one **normal** child commit on
  `arena/464ccb9a-socopilot`, pushed fast-forward.

### 11.11 The Git state of the follow-up

| Item | Value |
|------|-------|
| Base (the candidate, unchanged) | `90cc99239056f6a0d8ad4ec17223a2b2cfcfe4d9` |
| Required parent / integration pin | `b2192d83be00cb3f443f8ac5a248523f59e8916b` |
| `main` | `000ae7b8ebd96d2f187d85fe5150b5864aceb5b7` — unchanged |
| `fix/enrichment-outbox-recovery-20261108` | `b2192d83be00cb3f443f8ac5a248523f59e8916b` — unchanged |
| Follow-up commit | one normal commit, parent = `90cc992…` (its own SHA is reported in the final report) |
| PR | none created, none merged (the user owns both) |
| Push | fast-forward to `origin/arena/464ccb9a-socopilot`, no force-push |

The read-only preflight was executed **before the first edit** and
**again before the push**: the branch is exactly
`arena/464ccb9a-socopilot`, the HEAD was exactly `90cc992…`, the parent
was exactly `b2192d83…`, the worktree was clean, there was no stash and
exactly one worktree, and the remote `main` / integration branch /
candidate branch matched their pins. Nothing was reset, rebased,
amended or force-pushed.

### 11.12 Reproducing the follow-up evidence

```bash
# the gates (needs a disposable PostgreSQL with pgvector on 127.0.0.1:5433)
bash review-artifacts/semantic-search-contract-m4-2-1/validation-gates.sh followup

# the negative controls (7 controls, the sources are restored byte-for-byte)
python3 review-artifacts/semantic-search-contract-m4-2-1/negative-controls/negative-controls.py

# the red baseline of the follow-up (the candidate's own source)
git checkout HEAD -- backend/app/api/v1/search.py backend/app/services/embedding.py \
    backend/app/services/reindex.py backend/app/vector/store.py
cd backend && python -m pytest -q tests/test_embedding_contract.py -rs
```
