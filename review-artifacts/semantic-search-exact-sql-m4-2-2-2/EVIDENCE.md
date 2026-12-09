# Evidence — M4.2.2.2 Stage B, exact SQL semantic retrieval

All results in this document were produced in the Arena sandbox on
2026-12-09. The **hosted CI run of the candidate exists** and is green
(PR #23, run `48315523360`: "Backend tests (3.12)" → success, including
the new Stage B gate); the numbers below are the **local** ones, because
the hosted run does not print them. No real model was contacted (no
Ollama instance is reachable) — the embedding call is stubbed in every
test, exactly as the CI suites stub it.

---

## 0. What this stage is, and what it is not

Stage A (PR #22, merged at `70f96ed…`) added the **typed** vector column
`alert_embeddings.embedding_v` and a safe backfill. The column exists;
nothing reads it for retrieval yet. The semantic search still reads the
**JSONB** column `alert_embeddings.vector` into the application process
and computes the cosine similarity there.

Stage B moves the ranking into the database:

```
before:  SELECT ... FROM alert_embeddings WHERE tenant_id = $1
         → every vector of the tenant crosses the wire
         → Python parses the JSONB and computes the cosine
         → Python sorts
         → one SELECT per result for the alert metadata   (the N+1)

after:   SELECT alert_id, title, 1.0 - (embedding_v <=> $query)
         FROM alert_embeddings JOIN normalized_alerts ON ...
         WHERE tenant_id = $1 AND model_name = $2 AND ...
         ORDER BY distance, alert_id
         LIMIT $k
         → one statement, the database ranks, the metadata travels
           with the ranking
```

**What Stage B deliberately does NOT do** (and what the reviewer should
check the diff for):

| Not done | Why |
|---|---|
| no migration | the schema is unchanged; `embedding_v` is nullable and unconstrained already |
| no index | `embedding_v` carries no index, not even a B-tree; there is no ANN index and no recall trade-off |
| no backfill | the conversion of the remaining rows is Stage A's backfill, unchanged |
| no fixed dimension | the column stays `VECTOR` without a dimension constraint |
| no hybrid result | a tenant is served by **one** path, never by a mixture of the two |
| no change to `normalized_alerts.embedding` | the fixed-384 HNSW index and its column are untouched |

---

## 1. Provenance

| Item | Value |
|------|-------|
| Repository | `gm-prog/socopilot` (`https://github.com/gm-prog/socopilot.git`) |
| Base commit | `70f96ed53ea680641152bad76cc86498d5b45db4` |
| Base commit title | `Merge pull request #22 from gm-prog/arena/bc104e9a-socopilot` |
| Base PR | #22 (Stage A, typed vector storage and safe backfill) — **merged**, unchanged by this stage |
| Integration ref | `fix/enrichment-outbox-recovery-20261108` — unchanged |
| Schema migration | **none** — the Alembic chain still ends at `d4e7b1a92c58` |
| Pull request | **#23** — https://github.com/gm-prog/socopilot/pull/23 |
| Hosted CI | green — "Backend tests (3.12)" → success, frontend job → success |

---

## 2. The implementation

### 2.1 `backend/app/vector/exact.py` (new)

One module holds the whole decision, so that the asynchronous route and
the synchronous store cannot drift apart:

| Function | Purpose |
|---|---|
| `validate_query_vector(vector, profile_id)` | refuses an empty, non-finite, dimension-contradicting or space-unknown query vector **before the first database statement**; returns the declared dimension |
| `build_readiness_statement(tenant_id, profile_id)` | one tenant-scoped aggregate: `total_rows`, `profile_rows`, `profile_typed_null_rows` — no vector is materialized |
| `select_path(readiness)` | the rollout decision: `no_matches` → `index_not_ready` → `legacy_jsonb` → `sql_exact` |
| `build_exact_rank_statement(...)` | the exact ranking, with the alert joined **before** the limit |
| `build_compatible_row_exists_statement(...)` | tells "no comparable vector" apart from "comparable vectors, but no matching alert" |
| `rows_to_readiness` / `rows_to_hits` | read the result rows |

The five rules the SQL obeys are documented in the module's docstring:
exact cosine distance; a zero-norm vector scores `0.0`; the dimension is
checked, never assumed; the alert is joined before the limit; and only a
**fully converted** tenant is ranked in SQL.

### 2.2 `backend/app/api/v1/search.py`

The route now runs, in this order:

1. the embedding call, off the event loop (`run_in_threadpool`);
2. the profile identity check (unchanged from Stage A's fix);
3. **`validate_query_vector()`** — a broken contract is refused before
   any database work, with HTTP 503 / `embedding_unavailable`;
4. the **tenant-scoped readiness aggregate** — one statement;
5. **one** retrieval path: the exact SQL, or the complete legacy path.

The status semantics are unchanged:

| Situation | HTTP | `status` |
|---|---|---|
| the tenant holds no embedding at all | 200 | `no_matches` |
| the tenant holds embeddings, but none of the query's profile | 409 | `index_not_ready` |
| comparable vectors exist, but no alert of this tenant matches | 200 | `no_matches` |
| the embedding contract or the provider fails | 503 | `embedding_unavailable` |

### 2.3 `backend/app/vector/store.py`

`VectorStore.semantic_search()` (the synchronous caller) takes the same
readiness decision and the same exact/legacy branch, from the same
builders.

---

## 3. The correctness evidence

### 3.1 The new suite: `backend/tests/test_semantic_search_exact_db.py`

25 tests against a **real PostgreSQL with pgvector**, through the real
ASGI application on a real `AsyncSession` over `postgresql+asyncpg`. A
mocked session would prove nothing about the SQL.

| Group | Test | Proves |
|---|---|---|
| A | `test_the_exact_path_reproduces_the_legacy_ranking` | the exact path returns the **same order and the same rounded scores** as the legacy path |
| A | `test_the_exact_path_is_taken_for_a_fully_converted_tenant` | the statements are exactly `[readiness, exact_rank]` |
| B | `test_a_partially_converted_tenant_is_served_by_the_legacy_path` | one unconverted row sends the **whole** tenant back to the legacy path; the unconverted row is in the answer |
| B | `test_the_rollout_rule_is_tenant_scoped` | a neighbour's unconverted row does not slow this tenant down |
| C | `test_a_cross_tenant_row_neither_leaks_nor_takes_a_slot` | a malformed cross-tenant row neither leaks nor consumes a K slot |
| C | `test_the_exact_path_never_returns_another_tenants_alert` | the tenant fence holds |
| D | `test_a_zero_vector_scores_zero_and_ranks_above_a_negative_score` | the zero-norm vector keeps the score `0.0` of the legacy path and ranks **above** the negative scores |
| D | `test_a_zero_query_vector_scores_every_row_zero` | a zero query vector has no direction: every row scores `0.0`, ordered by the alert id |
| E | `test_equal_distances_are_ordered_by_the_alert_id` | the tie-break is the alert id, ascending |
| F | `test_a_tenant_of_another_vector_space_is_not_ready` | HTTP 409 / `index_not_ready` |
| F | `test_a_tenant_without_any_embedding_has_no_match` | HTTP 200 / `no_matches` |
| F | `test_a_stored_vector_of_another_dimension_is_not_scored` | the dimension is checked in SQL; the row of the wrong dimension is **no score**, not a low score |
| F | `test_a_tenant_whose_rows_have_another_dimension_is_not_ready` | a tenant whose **only** rows have another dimension has no comparable vector at all: HTTP 409 / `index_not_ready`, never a zero score |
| F | `test_a_query_vector_that_contradicts_its_profile_is_refused` | HTTP 503 and **zero** database statements |
| G | `test_the_limit_is_the_number_of_returned_rows[1,5,10,50]` | the limit is honoured |
| G | `test_the_limit_is_applied_by_the_database` | the `LIMIT` is in the statement, not in the process |
| H | `test_the_exact_path_issues_a_constant_number_of_statements[1,5,50]` | **the no-N+1 proof**: two statements, whatever the limit |
| H | `test_the_exact_path_does_not_read_the_vector_column_into_python` | the stored vectors never travel to the process |
| I | `test_the_synchronous_store_uses_the_same_exact_ranking` | the synchronous store produces the same ranking |
| I | `test_the_synchronous_store_falls_back_for_an_unconverted_tenant` | the synchronous store falls back completely |

**Result: 25 passed** (pgvector 0.6.2 and 0.8.0, see §3.4).

### 3.2 The parity is exact, not approximate

The vectors of the suite are chosen so that every component is exactly
representable as a float32 — pgvector stores the typed column as
float32, while the legacy column holds float64. With exactly
representable values the two paths compute the *same* number, so the
parity assertion is an equality and not a tolerance.

On **realistic** (random) vectors the two paths differ by the float32
rounding, and only by that. Measured on 2 000 random 768-dimensional
comparisons (`probe_precision.py`):

```
comparisons            : 2000
max |legacy - exact|   : 2.848e-08
p99 |legacy - exact|   : 1.826e-08
mean |legacy - exact|  : 5.503e-09
rounded-to-4 mismatch  : 1 / 2000
trials whose order differed: 0 / 5
```

The route publishes `round(score, 4)`, so the difference is four orders
of magnitude below the published precision. The single rounding
mismatch is a score that sits exactly on a `0.00005` boundary — the
kind of case where *either* rounding is defensible. The **order** of
2 000 random rows never differed.

### 3.3 The tie-break order is the same in both paths

The legacy path breaks a tie by `str(alert_id)`; the exact path breaks
it by PostgreSQL's `uuid` comparison. The claim in `exact.py` is that
the byte-wise uuid order is the same order as the hexadecimal text
order. Measured on 8 000 random uuids — including 4 000 pairs that
differ only in the **last byte**, the case where the two orders could
disagree (`probe_uuid_order.py`):

```
ids                    : 8000
database order == text order : True
database order == byte order : True
text order == byte order      : True
```

### 3.4 pgvector version parity

The whole Stage B suite was run against **two** PostgreSQL + pgvector
builds — 0.6.2 and 0.8.0, the two ends of the range the project may
meet:

| pgvector | Suite | Result |
|---|---|---|
| 0.6.2 | `test_semantic_search_exact_db.py` | **25 passed** |
| 0.6.2 | `test_tenant_search_isolation.py` + `test_embedding_contract.py` + Stage B | **91 passed** |
| 0.8.0 | `test_semantic_search_exact_db.py` | **25 passed** |
| 0.8.0 | `test_tenant_search_isolation.py` + `test_embedding_contract.py` + Stage B | **91 passed** |

The zero-vector behaviour that Stage B has to reproduce (`NaN` from
pgvector, and PostgreSQL sorting `NaN` after every real number) was
verified against both versions.

Both versions were built and run **in the same sandbox**: pgvector 0.8.0
from its release tarball against the PostgreSQL 16.2 of the `pgserver`
wheel, and pgvector 0.6.2 from its own release tarball against a second
PostgreSQL 16.2 built for the purpose. The benchmark of §5 was produced
with **0.8.0**; the environment block of `benchmark-results.json`
records the version it ran against.

---

## 4. The CI-equivalent validation

Every database suite got its **own freshly migrated database**, because
the migration-parity suite drops and rebuilds the public schema and
would otherwise disturb the others.

| Suite | Result |
|---|---|
| the whole backend without a database (CI's `pytest -q`) | **376 passed, 244 skipped, 1 failed** |
| tenant semantic-search isolation | **7 passed** |
| typed vector storage and backfill | **46 passed** |
| embedding re-index | **10 passed** |
| P0 security tenant-isolation | **26 passed** |
| analyst alert workflow | **39 passed** |
| worker DB session | **22 passed** |
| enrichment recovery, enrichment migration and model/migration parity | **54 passed, 5 skipped** |
| embedding contract | **59 passed** |
| **Stage B exact semantic search** | **25 passed** |
| OpenAPI: the export of Stage B vs the export of the base commit | **byte-identical** |
| OpenAPI: two exports of the same tree | **byte-identical** |

The 244 skipped tests of the no-database run are the database suites,
which CI runs separately against the PostgreSQL service.

**The one failure is not Stage B's.** `test_openapi_health_contract.py::
test_health_endpoints_have_one_typed_route_each` fails **on the base
commit too**, in this environment: the committed `openapi.json` was
generated with an older FastAPI/python-multipart, and the newer
dependency adds one line (`"format": "binary"`) to a multipart schema.
The check was therefore replaced by a stronger one for this stage — the
export of the Stage B tree is compared with the export of the base
commit, and the two are **byte-identical**:

```
the export of Stage B is byte-identical to the export of the base commit
```

That is the property Stage B has to keep: the retrieval moved into the
database, but the **contract of the endpoint did not move at all**.

### 4.1 The new CI gate

`tests/test_semantic_search_exact_db.py` skips itself when
`TEST_DATABASE_URL` is absent, and pytest exits **zero** for a
skip-only module — so without a gate the suite would never be executed
in CI at all (the general `pytest -q` step has no database). The change
therefore adds a fail-closed step to `.github/workflows/ci.yml`:

* the variable has to be set;
* the suite has to exist;
* a separate collection run has to succeed;
* the public schema is dropped, recreated and migrated to head, so the
  suite sees a controlled population;
* the actual run, with `pipefail` and `PIPESTATUS`;
* the **actual** outcome counts are parsed: `collected`, `passed`,
  `skipped`, `failed`, `xfailed`, `xpassed`, `deselected`. A skip is a
  rejection, exactly like in the typed-vector gate.

The gate was exercised locally with **the very same step**, extracted
from the workflow and run against a disposable PostgreSQL:

```
25 passed in 0.73s
Exact SQL semantic retrieval DB tests executed: 25 passed; skipped=0; collected=25
::notice title=Exact SQL semantic retrieval DB tests executed::25 passed; skipped=0; collected=25
```

and it was checked to **fail closed**: with `TEST_DATABASE_URL` unset
the step ends with

```
::error::TEST_DATABASE_URL is not set: the Stage B semantic retrieval gate cannot execute
```

and the exit code of the step is **1** — the job would fail, instead of
passing a suite that never ran.

**And it ran in the hosted CI.** The workflow of the candidate was
executed by GitHub (run `48315523360` of PR #23), and the step

```
Exact SQL semantic retrieval database tests (ephemeral PostgreSQL service)
```

finished with `success` — the gate executed the suite against the
PostgreSQL service of the workflow, parsed the outcome counts and
accepted it. The whole job ("Backend tests (3.12)") and the frontend job
are green.

---

## 5. The benchmark

`benchmark.py` measures the **production code** (the route and its two
helpers) against a disposable PostgreSQL with pgvector. It records the
wall-clock time (p50/p95 over repetitions), the number of statements,
the size of the payload that travelled to the process, the **growth of
the resident memory** of the process during the retrieval (sampled from
`/proc/self/statm`), and the parity of the two paths — and it stores
the `EXPLAIN (ANALYZE, BUFFERS, SETTINGS, FORMAT JSON)` plans.

The memory is sampled from the operating system rather than from
`tracemalloc`, because the question is what the *process* needs, not
what the Python heap allocated.

Two properties of the method are worth stating explicitly, because
both were found the hard way:

* **The page cache is warmed before every measurement block.** The
  readiness aggregate is a sequential scan over the whole heap of the
  tenant's embeddings, so it is the statement that pays for a cold
  cache. Without the warm-up the *first* measured block of a freshly
  seeded scale measures the disk instead of the retrieval: at the
  10 000-row scale the cold read of the ~250 MB heap added about six
  seconds to the first measurement and none to the ones after it. The
  warm-up is part of the method, not a hidden correction.
* **The statistics are refreshed after every seeding.** The benchmark
  bulk-loads the table; without an `ANALYZE` the planner plans the
  first query with the statistics of the **empty** table and chooses a
  plan that is pathological — see §5.3, which is a finding of the
  benchmark in its own right. In production the rows arrive in small
  batches (the backfill of Stage A works in batches of 100) and
  autovacuum keeps the statistics fresh.
* **The legacy path is not measured at every scale.** It reads the
  whole vector column of the tenant into the process; at the 50 000-row
  scale that needs about 2.8 GB of resident memory, more than the
  sandbox has. Where it was not measured, the result says so, in the
  result file itself (`legacy_not_measured`), rather than leaving a
  hole.

*(The measured tables are in §5.2; the raw numbers are in
`benchmark-results.json`, the plans in `plans/`.)*

### 5.1 What the benchmark shows, in words

* The legacy path's cost grows **linearly** with the number of rows of
  the tenant: it reads the whole vector column into the process and
  scores it there. The resident memory of the process grows with it.
* The exact path's cost also grows linearly — the database has to
  compute the distance of every row — but the constant is far smaller,
  the resident memory of the process stays **flat** (the vectors never
  travel), and the number of statements is **constant**.
* The legacy path issues one statement **per result** (the N+1); the
  exact path issues two statements whatever the limit is.
* The plans show a `Subquery Scan` with a `top-N heapsort` and a
  sequential scan over the tenant's rows — there is **no vector index**,
  which is the point of this stage: the ranking is exact.
* The route never mixes the two paths: for every measurement the
  answer of the route is **identical** to the answer of the path it
  chose (`route_matches_chosen_path` in the result file).

### 5.2 The measured tables

The numbers below are the **steady state of the application**: the
statement is executed many times on the same connection, so the plan
the prepared statement caches is the one that is measured (§5.4). The
environment is PostgreSQL 16.2 with pgvector 0.8.0 on a two-core
sandbox; the raw numbers, including the p95, the minimum, the maximum
and the payload sizes, are in `benchmark-results.json`, and the plans
are in `plans/`.

**Table 1 — the skewed scenario (90 % of the rows in one tenant).**

| rows | limit | legacy p50 | exact p50 | **speed-up** | legacy stmts | exact stmts | legacy RSS growth | exact RSS growth |
|---|---|---|---|---|---|---|---|---|
| 1,000 | 5 | 316 ms | 97 ms | **3.24×** | 16 | 1 | 25.7 MiB | **0.0 MiB** |
| 1,000 | 10 | 315 ms | 102 ms | **3.10×** | 31 | 1 | 13.8 MiB | **0 B** |
| 1,000 | 50 | 397 ms | 94 ms | **4.21×** | 151 | 1 | 9.0 MiB | **0.0 MiB** |
| 10,000 | 5 | 3549 ms | 919 ms | **3.86×** | 16 | 1 | 352.8 MiB | **0 B** |
| 10,000 | 10 | 3526 ms | 924 ms | **3.81×** | 31 | 1 | 290.7 MiB | **0 B** |
| 10,000 | 50 | 3581 ms | 918 ms | **3.90×** | 151 | 1 | 303.8 MiB | **0 B** |
| 50,000 | 10 | *not measured* | 545 ms | – | – | 1 | – | **0 B** |
| 50,000 | 50 | *not measured* | 496 ms | – | – | 1 | – | **0 B** |
| 120,000 | 10 | *not measured* | 883 ms | – | – | 1 | – | **0 B** |

**Table 2 — the other scenarios.**

| rows | scenario | limit | legacy p50 | exact p50 | speed-up | legacy stmts | exact stmts | legacy RSS | exact RSS | legacy ↔ exact: same order |
|---|---|---|---|---|---|---|---|---|---|---|
| 1,000 | multi | 5 | 316 ms | 34 ms | 9.30× | 16 | 1 | 8.0 MiB | **0 B** | yes |
| 1,000 | multi | 10 | 314 ms | 35 ms | 8.86× | 31 | 1 | 4.9 MiB | **0 B** | yes |
| 1,000 | multi | 50 | 412 ms | 36 ms | 11.52× | 151 | 1 | 4.0 MiB | **0.0 MiB** | yes |
| 1,000 | partial | 5 | 294 ms | 75 ms | 3.91× | 16 | 1 | 0 B | **0 B** | **no — by design** |
| 1,000 | partial | 10 | 317 ms | 74 ms | 4.26× | 31 | 1 | 0 B | **0 B** | **no — by design** |
| 1,000 | partial | 50 | 403 ms | 84 ms | 4.82× | 151 | 1 | 0 B | **0.0 MiB** | **no — by design** |
| 1,000 | ties | 5 | 327 ms | 98 ms | 3.35× | 16 | 1 | 0.0 MiB | **0 B** | yes |
| 1,000 | ties | 10 | 321 ms | 93 ms | 3.45× | 31 | 1 | 0.0 MiB | **0 B** | yes |
| 1,000 | ties | 50 | 396 ms | 93 ms | 4.28× | 151 | 1 | 0.0 MiB | **0 B** | yes |
| 10,000 | multi | 5 | 3574 ms | 41 ms | 88.21× | 16 | 1 | 327.8 MiB | **0 B** | yes |
| 10,000 | multi | 10 | 3478 ms | 38 ms | 91.62× | 31 | 1 | 278.1 MiB | **0 B** | yes |
| 10,000 | multi | 50 | 3553 ms | 34 ms | 103.42× | 151 | 1 | 271.0 MiB | **0 B** | yes |
| 10,000 | partial | 5 | 3225 ms | 71 ms | 45.42× | 16 | 1 | 175.1 MiB | **0 B** | **no — by design** |
| 10,000 | partial | 10 | 3187 ms | 76 ms | 41.81× | 31 | 1 | 166.1 MiB | **0 B** | **no — by design** |
| 10,000 | partial | 50 | 3144 ms | 85 ms | 37.05× | 151 | 1 | 159.1 MiB | **0 B** | **no — by design** |
| 10,000 | ties | 5 | 3392 ms | 93 ms | 36.65× | 16 | 1 | 210.7 MiB | **0 B** | yes |
| 10,000 | ties | 10 | 3357 ms | 88 ms | 38.00× | 31 | 1 | 197.0 MiB | **0 B** | yes |
| 10,000 | ties | 50 | 3532 ms | 85 ms | 41.38× | 151 | 1 | 198.0 MiB | **0 B** | yes |

**Table 3 — the route, and the path it chose.**

| rows | scenario | limit | path | route p50 | route stmts | route RSS | the route's answer == the answer of the path it chose |
|---|---|---|---|---|---|---|---|
| 1,000 | skewed | 5 | `sql_exact` | 16 ms | 2 | 0.2 MiB | yes |
| 1,000 | skewed | 10 | `sql_exact` | 112 ms | 2 | 0.0 MiB | yes |
| 1,000 | skewed | 50 | `sql_exact` | 118 ms | 2 | 0 B | yes |
| 1,000 | multi | 5 | `sql_exact` | 35 ms | 2 | 0 B | yes |
| 1,000 | multi | 10 | `sql_exact` | 38 ms | 2 | 0 B | yes |
| 1,000 | multi | 50 | `sql_exact` | 42 ms | 2 | 0 B | yes |
| 1,000 | partial | 5 | `legacy_jsonb` | 291 ms | 17 | 0 B | yes |
| 1,000 | partial | 10 | `legacy_jsonb` | 298 ms | 32 | 0 B | yes |
| 1,000 | partial | 50 | `legacy_jsonb` | 368 ms | 152 | 0 B | yes |
| 1,000 | ties | 5 | `sql_exact` | 96 ms | 2 | 0 B | yes |
| 1,000 | ties | 10 | `sql_exact` | 95 ms | 2 | 0 B | yes |
| 1,000 | ties | 50 | `sql_exact` | 94 ms | 2 | 0 B | yes |
| 10,000 | skewed | 5 | `sql_exact` | 89 ms | 2 | 0 B | yes |
| 10,000 | skewed | 10 | `sql_exact` | 924 ms | 2 | 0 B | yes |
| 10,000 | skewed | 50 | `sql_exact` | 932 ms | 2 | 0 B | yes |
| 10,000 | multi | 5 | `sql_exact` | 44 ms | 2 | 0 B | yes |
| 10,000 | multi | 10 | `sql_exact` | 41 ms | 2 | 0 B | yes |
| 10,000 | multi | 50 | `sql_exact` | 45 ms | 2 | 0 B | yes |
| 10,000 | partial | 5 | `legacy_jsonb` | 2994 ms | 17 | 173.9 MiB | yes |
| 10,000 | partial | 10 | `legacy_jsonb` | 3220 ms | 32 | 179.1 MiB | yes |
| 10,000 | partial | 50 | `legacy_jsonb` | 3217 ms | 152 | 176.1 MiB | yes |
| 10,000 | ties | 5 | `sql_exact` | 88 ms | 2 | 0 B | yes |
| 10,000 | ties | 10 | `sql_exact` | 87 ms | 2 | 0 B | yes |
| 10,000 | ties | 50 | `sql_exact` | 98 ms | 2 | 0 B | yes |
| 50,000 | skewed | 10 | `sql_exact` | 517 ms | 2 | 0 B | – |
| 50,000 | skewed | 50 | `sql_exact` | 504 ms | 2 | 0 B | – |
| 120,000 | skewed | 10 | `sql_exact` | 943 ms | 2 | 0 B | – |

Three things stand out.

* **The statement count does not depend on the limit.** The exact path
  issues **one** statement for every limit (5, 10, 50); the legacy path
  issues `1 + 3 × limit` (16, 31, 151) — it fetches the alert
  metadata with one query per result. The route adds the readiness
  aggregate, so it issues **two** statements for a fully converted
  tenant, and the complete legacy count for a partially converted one.
* **The memory of the process does not grow.** The exact path's growth
  of the resident memory is **0 bytes** in every single measurement —
  the vectors never travel to the process. The legacy path grows by
  4 MiB to 353 MiB, and it grows with the number of rows of the
  tenant.
* **The route never mixes the two paths.** For every measurement, the
  answer of the route is *identical* to the answer of the path it chose
  (`route_matches_chosen_path` in the result file). In the `partial`
  scenario the exact SQL path and the legacy path disagree — **by
  design**: the exact path cannot see the rows whose typed vector is
  still missing, and the rollout rule serves the **complete** legacy
  answer for such a tenant instead of a mixture. The row is not lost;
  it is in the answer the route returns.

### 5.3 A finding: the statistics decide the plan

The first full run of the benchmark **hung** at the 120 000-row scale:
the exact ranking ran for more than twelve minutes on a table of
108 000 rows of the tenant, while the very same statement, measured
directly, takes 1.3 seconds. The cause is not the retrieval — it is the
**statistics**.

The benchmark bulk-loads the table. Immediately after the load the
table has never been analyzed, so the planner believes it holds one
row and picks a nested loop of two index scans:

```
Limit rows=1 cost=12.66
  Sort rows=1 cost=12.66
    Subquery Scan rows=1 cost=12.64
      Nested Loop rows=1 cost=12.64
        Index Scan rows=1 cost=4.32      <- alert_embeddings by tenant
        Index Scan rows=1 cost=8.3       <- normalized_alerts by id
```

The plan looks perfect for a table of one row. In reality the outer
index scan returns 108 000 rows, and every one of them is a **random**
heap fetch in a 1.1 GB table — the sequential order of the heap is
lost. The statement did not finish within 120 seconds.

After an `ANALYZE` the planner sees the table for what it is and picks
the sequential scan:

```
Limit rows=10 cost=7316.06
  Sort rows=488 cost=7317.25
    Subquery Scan rows=488 cost=7305.49
      Gather rows=488 cost=7304.27
        Nested Loop rows=287 cost=6255.47
          Seq Scan rows=318 cost=4078.76
          Index Scan rows=1 cost=6.84

execution time: 875 ms
```

The reproduction is `probe_plan_stats.py`; its transcript is
`probe-plan-stats.txt`:

```
seeded 120000 rows, tenant rows 108000, dim 768

WITHOUT ANALYZE: DID NOT FINISH within 120s (QueryCanceled), reltuples -1
AFTER ANALYZE: 0.9s, execution 875.24 ms, reltuples 120000
```

**What this means for Stage B.** The exact ranking is a *sequential*
scan by nature: there is no vector index, so the database has to look
at every row of the tenant. The plan that implements it is therefore
the plan that has to be chosen, and it is chosen correctly only if the
planner knows how many rows the table holds. The readiness rule of
Stage B ("the tenant is fully converted") does not depend on the
statistics, so the *correctness* of the stage is unaffected; only the
*speed* is. The observation is recorded here because a bulk
`ANALYZE` after a bulk load is cheap and because it is exactly the
kind of thing an operator would otherwise have to rediscover.

In production the table is never emptied and never bulk-loaded: the
rows arrive through the ingestion pipeline, and the backfill of Stage A
works in batches of 100 rows and never changes the number of rows. The
statistics therefore stay fresh, and the benchmark's bulk load is the
only place where the `ANALYZE` is needed.

### 5.4 A second finding: the plan a prepared statement caches

The application talks to PostgreSQL through asyncpg, which **prepares
every statement**. PostgreSQL runs the first five executions of a
prepared statement with a *custom* plan (the parameter values are
known) and then compares the cost of the *generic* plan (the values
are unknown) with the average cost of the custom ones. If the generic
plan is not more expensive, it is used from then on — and for this
statement it is **an order of magnitude slower**.

The reproduction is `probe_offset_fence.py`; the transcript is
`probe-offset-fence.txt`:

```
--- OFFSET $11 (a bound parameter) ---
  executions:    104.9      78.3      77.9      78.4      80.3     889.4    1023.5     921.9     892.3     884.0
  plan cache: {'generic_plans': 5, 'custom_plans': 5}
```

The two plans differ in **how the vectors are read**:

```
custom plan (78 ms)                  generic plan (899 ms)
Limit                                 Limit
  Sort                                  Sort
    Subquery Scan                         Subquery Scan
      Nested Loop                           Limit
        Seq Scan          <- physical        Nested Loop
        Index Scan                            Bitmap Heap Scan   <- index order
                                              Index Scan
```

The vectors live in the TOAST table. A **sequential** scan reads them
in physical order — one streaming pass over the TOAST table. A plan
that is driven by the **tenant index** reads them in index order —
one *random* read per row. The difference is the whole factor of
eleven: 9 000 random reads of 3 KB each at roughly 95 µs.

**The `OFFSET 0` fence earns its place.** The same probe runs the
statement without the fence: the planner then folds the sub-select
into the outer query, the `Subquery Scan` disappears, the distance is
evaluated **twice** per row, and the cached plan takes 1 775 ms
instead of 899 ms:

```
--- no fence at all               ---
  executions:     117.3     116.5     117.2     114.6     149.1    1843.3    1746.5    1810.4    2040.6    1730.5
```

The fence is therefore not a superstition, and it is kept.

**What this means for Stage B.** The exact ranking is *exact*: the
database has to look at every row of the tenant, and how it reads
those rows is the planner's decision, not the application's. The
readiness rule of the stage ("the tenant is fully converted") does not
depend on the plan, so the *correctness* of the stage is unaffected.
The benchmark therefore reports the **steady state** of the
application — the plan the prepared statement caches — and not the
custom plan that only the first five executions get.

---

## 6. The negative controls

A test that cannot fail proves nothing. `negative_controls.py` breaks
**one** rule of the implementation at a time and shows that the
corresponding test of the Stage B suite fails. The implementation is
restored after every control, and a control whose patch does not apply
is reported as *inconclusive* rather than as a pass.

| Control | The broken rule | The test that has to fail | Result |
|---|---|---|---|
| NC-B1 | the tenant fence: `NormalizedAlert.tenant_id == AlertEmbedding.tenant_id` is dropped from the join | `test_a_cross_tenant_row_neither_leaks_nor_takes_a_slot` | **detected** |
| NC-B2 | the rollout rule: `requires_legacy_path` is forced to `False` | `test_a_partially_converted_tenant_is_served_by_the_legacy_path` | **detected** |
| NC-B3 | the zero-vector rule: the zero-norm `CASE` is replaced by a constant | `test_a_zero_vector_scores_zero_and_ranks_above_a_negative_score` | **detected** |
| NC-B4 | the tie-break: `ORDER BY distance, alert_id` becomes `ORDER BY distance, alert_id DESC` | `test_equal_distances_are_ordered_by_the_alert_id` | **detected** |
| NC-B5 | the dimension rule: the `vector_dims(...) == dimensions` filter is dropped | `test_a_stored_vector_of_another_dimension_is_not_scored` | **detected** |
| NC-B6 | the join-before-limit rule: the embeddings are ranked and limited **before** the alerts are joined | `test_a_cross_tenant_row_neither_leaks_nor_takes_a_slot` | **detected** |

**All six controls detected their defect.** The transcripts are in
`negative-controls/`.

### 6.1 Two controls that had to be redesigned

The first version of two controls did **not** detect their defect, and
the reason was worth fixing rather than working around:

* **NC-B4 (the tie-break).** Dropping `alert_id` from the `ORDER BY`
  altogether is *not* a reliable control: `ORDER BY distance` alone
  leaves the order of the equal rows **undefined**, so the test could
  pass by accident — and it did. The control now *reverses* the
  tie-break, which is a deterministic defect. (The observation itself
  is correct: PostgreSQL's sort is not stable, which is exactly why
  the tie-break has to be explicit.)
* **NC-B6 (the join before the limit).** The first version of the
  control removed the tenant predicate from the join — the same defect
  as NC-B1 — and therefore did not test what it claimed to test. It now
  ranks and limits the *embeddings* first and joins the alerts
  afterwards, which is the actual "limit before the join" defect.

The tie-break test itself was also **vacuous** at first: it compared the
result with an expectation that was derived from the result itself, so
it could never fail. It now asserts the concrete property — the row
with the *smaller* alert id comes first — and the two tied rows are
given fixed ids that are inserted in the *opposite* order of their
ids, so the assertion cannot pass by accident.

---

## 7. What is deliberately left for a later stage

| Item | Why it is not in this stage |
|---|---|
| an ANN index on `embedding_v` | it needs a **fixed** dimension; the column is unconstrained by design. An ANN index would also trade exactness for recall, and Stage B's contract is *exact* ranking. |
| the backfill of the remaining rows | Stage A's backfill, unchanged. This stage only decides **which path serves a tenant**, so that the rollout can happen one tenant at a time. |
| a fixed-dimension column | the embedding dimension is configurable, and an unknown model family may declare any positive dimension. |
| hybrid (part SQL, part JSONB) results | a hybrid answer would silently drop the unconverted rows. The route serves the **complete** legacy answer for a partially converted tenant. |
| caching, batching, a queue | out of scope; this stage is about *where* the ranking happens. |
