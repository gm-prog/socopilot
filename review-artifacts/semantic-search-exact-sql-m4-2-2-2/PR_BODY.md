# M4.2.2.2 Stage B — exact SQL semantic retrieval

**Base:** `70f96ed53ea680641152bad76cc86498d5b45db4` (Stage A / PR #22, merged)
**Target:** `fix/enrichment-outbox-recovery-20261108` (unchanged by this stage)

---

## What this stage does

Stage A added the typed vector column `alert_embeddings.embedding_v` and a
safe backfill. Nothing read it for retrieval yet: the semantic search still
pulled the whole **JSONB** vector column of the tenant into the application
process, scored it there in Python, and then issued **one extra query per
result** to fetch the alert metadata (the N+1).

This stage moves the ranking into PostgreSQL.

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
         → one statement, the database ranks, the metadata travels with
           the ranking
```

## The route

`backend/app/api/v1/search.py` now runs, in this order:

1. the embedding call, off the event loop;
2. the profile identity check (Stage A's fix, unchanged);
3. **`validate_query_vector()`** — a broken contract is refused *before*
   any database work (HTTP 503 / `embedding_unavailable`);
4. the **tenant-scoped readiness aggregate** — one statement, three counts,
   no vector materialized;
5. **one** retrieval path: the exact SQL, or the complete legacy path.

The status semantics are unchanged:

| Situation | HTTP | `status` |
|---|---|---|
| the tenant holds no embedding at all | 200 | `no_matches` |
| the tenant holds embeddings, but none of the query's profile | 409 | `index_not_ready` |
| comparable vectors exist, but no alert of this tenant matches | 200 | `no_matches` |
| the embedding contract or the provider fails | 503 | `embedding_unavailable` |

## The rules the SQL obeys

1. **Exact cosine distance.** `score = 1.0 - cosine_distance`, ordered by
   the distance and then by `alert_id` ascending. No ANN index, no
   approximation, no recall trade-off.
2. **A zero-norm vector scores `0.0`.** pgvector answers `NaN` for the
   cosine distance of a zero-norm vector, and PostgreSQL sorts `NaN` *after*
   every real number — which would put a zero vector behind every negative
   score. The zero case is therefore detected *before* the distance operator
   runs and mapped to the distance of a score of `0.0`.
3. **The dimension is checked, not assumed.** Rows of another dimension are
   filtered out in SQL (`vector_dims`), never scored.
4. **The alert is joined *before* the limit.** The join carries the tenant
   predicate on *both* sides, so a row whose alert belongs to another tenant
   can neither leak nor consume one of the K slots.
5. **Only a fully converted tenant is ranked in SQL.** A single
   current-profile row without its typed vector sends the **whole** tenant
   back to the complete legacy path. A partial answer — some rows from SQL,
   some from JSONB — is never produced.

`backend/app/vector/exact.py` holds the whole decision, so the asynchronous
route and the synchronous `VectorStore.semantic_search()` cannot drift apart.

## What is deliberately NOT in this stage

| Not done | Why |
|---|---|
| no migration | the schema is unchanged; `embedding_v` is nullable and unconstrained already |
| no index | `embedding_v` carries no index, not even a B-tree; there is no ANN index |
| no backfill | the conversion of the remaining rows is Stage A's backfill, unchanged |
| no fixed dimension | the column stays `VECTOR` without a dimension constraint |
| no hybrid result | a tenant is served by **one** path, never by a mixture of the two |
| no change to `normalized_alerts.embedding` | the fixed-384 HNSW index and its column are untouched |

## Evidence

The full evidence document — including the benchmark tables, the plan
analyses, the negative controls and their transcripts — is in
[`review-artifacts/semantic-search-exact-sql-m4-2-2-2/EVIDENCE.md`](review-artifacts/semantic-search-exact-sql-m4-2-2-2/EVIDENCE.md).

In short:

* **25 new tests** against a **real PostgreSQL with pgvector**
  (`backend/tests/test_semantic_search_exact_db.py`), through the real ASGI
  application on a real `AsyncSession` over `postgresql+asyncpg` — a mocked
  session would prove nothing about the SQL. Passed against **pgvector 0.6.2
  and 0.8.0** (25 / 25, and 91 / 91 together with the tenant-isolation and
  embedding-contract suites).
* the **parity with the legacy path is exact**: the same order, the same
  rounded scores, on vectors chosen so that every component is exactly
  representable as a float32.
* on random (realistic) vectors the two paths differ only by the float32
  rounding: max `2.848e-08`, p99 `1.826e-08` over 2 000 comparisons, and
  the **order never differed**.
* **six negative controls**, one per rule: every one of them breaks the
  rule and the corresponding test fails. The implementation is restored
  after every control, and a control whose patch does not apply is reported
  as *inconclusive*, never as a pass.
* the **benchmark** measures the production code (the route and its two
  helpers) at 1 000 / 10 000 / 50 000 / 120 000 rows: wall-clock time, the
  number of statements, the payload size, the growth of the resident
  memory, and the parity — with the `EXPLAIN (ANALYZE, BUFFERS)` plans
  stored next to the numbers. At 10 000 rows of one tenant: the exact path
  needs **919 ms and one statement** where the legacy path needs
  **3 549 ms and 16 statements**, and the resident memory of the process
  grows by **0 bytes** where the legacy path grows by **353 MiB**. At
  120 000 rows the exact path still needs one statement and 0 bytes, while
  the legacy path would have to hold ~2.8 GB of Python floats in the
  process — which is why it was not measured there, and why the result
  file says so instead of leaving a hole.
* the **CI-equivalent validation**: every database suite against its own
  freshly migrated database, plus the OpenAPI determinism check and a
  comparison of the exported OpenAPI document with the one of the base
  commit — the two are **byte-identical**, so the endpoint's contract did
  not move.
* the **hosted CI run of this pull request is green** (run `48315523360`):
  "Backend tests (3.12)" → success, including the new fail-closed Stage B
  gate, and the frontend job → success.
* two **findings** the benchmark produced, both with a reproduction and a
  transcript: the statistics decide the plan (§5.3), and the plan a
  prepared statement caches (§5.4).

## The CI gate

`tests/test_semantic_search_exact_db.py` skips itself when
`TEST_DATABASE_URL` is absent, and pytest exits **zero** for a skip-only
module — so without a gate the suite would never be executed in CI at all.
`.github/workflows/ci.yml` therefore gains a **fail-closed** step that
requires the variable, requires the suite, requires a successful collection,
resets the schema, and then parses the **actual** outcome counts
(`collected`, `passed`, `skipped`, `failed`, `xfailed`, `xpassed`,
`deselected`). A skip is a rejection, exactly like in the typed-vector gate.
