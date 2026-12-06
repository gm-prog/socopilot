# Evidence — M4.2.1, one explicit embedding vector space

All results in this document were produced in the Arena sandbox on
2026-12-06. They are **local** results: no hosted CI run of the
candidate exists (the branch is pushed without a pull request — the user
creates and merges the PR), and no real model was contacted (no Ollama
instance is reachable). Every claim below is labelled accordingly.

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

The complete gate matrix, the commands, the exit codes, the warnings and
the skips: **`validation-gates.txt`** (with the two raw console logs
`validation-gates-baseline.txt` and `validation-gates-candidate.txt`).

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
