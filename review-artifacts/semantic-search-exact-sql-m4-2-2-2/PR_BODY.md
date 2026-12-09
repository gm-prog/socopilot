# M4.2.2.2 Stage B — exact SQL semantic retrieval

**Base:** `70f96ed53ea680641152bad76cc86498d5b45db4` (Stage A / PR #22, merged)
**Target:** `fix/enrichment-outbox-recovery-20261108` (unchanged by this stage)

> **This pull request was corrected by an independent review on
> 2026-12-09.** The first version of its evidence was wrong; the
> correction is described in §"The correction" below. The pull request
> is kept in **draft** until the review is finished.

---

## The correction

The review reproduced the Stage B evidence independently and found three
problems. All three are fixed, and **every number was regenerated from
a measurement** — no number was edited by hand.

1. **The p95 was not a percentile.** The old formula selected an
   *index* (`ordered[int(n * 0.95) - 1]`); with two samples it
   published the **minimum**, so the p95 could be **below** the p50.
   The percentile is now the inclusive linear-interpolation method
   (NumPy/Excel `PERCENTILE.INC`, NIST method 5), it is monotone in the
   quantile, and **a p95 is not published from fewer than 30 measured
   samples**. The unit tests cover the sample sizes 2, 5, 20 and 40 and
   prove that the p95 can never be below the p50.
2. **The measurement was not the application's method.** The blocks
   measured with one warm-up and 2 to 7 repetitions, and the plan state
   of the prepared statement was not controlled. Every block now
   performs **8 warm-ups and 30 measured executions** on the **same
   connection**, the page cache is labelled **warm**, and the plan
   state of the measured executions is read from
   `pg_prepared_statements` and recorded **per block**. The complete
   route and the ranking helper are measured and published separately.
3. **The statement bound the vectors as text — a ten-fold regression.**
   The query vector and the zero vector travelled as text parameters
   that the statement cast to `vector`. The custom plan folds the cast
   into a constant; the **generic** plan — the plan a long-lived pooled
   connection uses — evaluated it **once per row**, and the route went
   from 87 ms to 881 ms. The two vector parameters are now declared
   with the `vector` type, so the database parses them once per
   execution. Measured in the **same session**, on the same connection
   and with the same data, the statement of before the correction takes
   **918.7 ms** and the statement of after it **91.2 ms** — a ratio of
   **10.1**. The operators, the branches and the results are unchanged.
   The query vector travels as byte for byte the same text as before;
   the zero vector travels as the same **vector** in a different text
   (`[0,0,0,0,0]` became `[0.0,0.0,0.0,0.0,0.0]`), and the database
   itself is asked to confirm the equality. Four new tests pin the
   correction.

Nothing else was touched: not the tenant fence, not the authorisation,
not the profile provenance, not the fallback rule, not the zero-vector
semantics, not the dimension filter, not the join before the limit, not
the response semantics, not the migrations, not the backfill, not the
`OFFSET 0` fence, not the dimension of the column. No ANN/HNSW/IVFFlat,
no Qdrant, no OpenSearch, no global setting, no change of the pool, no
production data.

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

`backend/app/vector/exact.py` holds the whole decision, so that the asynchronous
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

The full evidence document — including the measurement protocol, the
benchmark tables, the plan analyses, the findings, the negative controls
and their transcripts — is in
[`review-artifacts/semantic-search-exact-sql-m4-2-2-2/EVIDENCE.md`](review-artifacts/semantic-search-exact-sql-m4-2-2-2/EVIDENCE.md).

In short:

* **29 tests** against a **real PostgreSQL with pgvector**
  (`backend/tests/test_semantic_search_exact_db.py`), through the real ASGI
  application on a real `AsyncSession` over `postgresql+asyncpg` — a mocked
  session would prove nothing about the SQL. Passed against **pgvector 0.6.2
  and 0.8.0**.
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
* the **benchmark** measures the production code — the complete route and
  the ranking helper, separately — at 1 000 / 10 000 / 50 000 / 120 000
  rows: the p50, the p95, the minimum, the maximum, the sample count, the
  number of statements, the payload size, the growth of the resident
  memory, the plan state and the parity — with the
  `EXPLAIN (ANALYZE, BUFFERS)` plans stored next to the numbers.
  Every block performs **8 warm-ups and 30 measured executions** on the
  same connection, with a warm page cache.
* the **statement count does not depend on the limit**: the exact path
  issues **one** statement, the route issues **two** for a fully converted
  tenant, and the legacy path issues `1 + 3 × limit`.
* the **memory of the process does not grow**: the exact path's growth of
  the resident memory is **0 bytes** in every single measurement — the
  vectors never travel to the process.
* the **route never mixes the two paths**: for every measurement the answer
  of the route is *identical* to the answer of the path it chose.
* the **CI-equivalent validation**: every database suite against its own
  freshly migrated database, plus the OpenAPI determinism check and a
  comparison of the exported OpenAPI document with the one of the base
  commit — the two are **byte-identical**, so the endpoint's contract did
  not move.
* **three findings**, each with a reproduction through the actual
  application path, a transcript and a raw report: the statistics decide
  the plan; the plan a prepared statement caches; and the `OFFSET 0`
  fence. The fence is **retained**: it costs nothing measurable — the
  three forms of the inner sub-select are within the noise of each
  other in an *interleaved* measurement — and it is a structural
  guarantee that the planner may not pull the sub-select up.
* the **hosted CI run of this pull request**: run **48343184383** (run number
  92) of the head `a8478ea` is **green** — the job `Backend tests (3.12)`
  succeeded, and the fail-closed Stage B gate reports
  **`29 passed; skipped=0; collected=29`**. The gate rejects a skip, so
  that number means that the suite **ran** on the hosted service. The
  documentation-only commit on top of that head has its own green run
  (**48344497526**) with the same gate result.

## The CI gate

`tests/test_semantic_search_exact_db.py` skips itself when
`TEST_DATABASE_URL` is absent, and pytest exits **zero** for a skip-only
module — so without a gate the suite would never be executed in CI at all.
`.github/workflows/ci.yml` therefore gains a **fail-closed** step that
requires the variable, requires the suite, requires a successful collection,
resets the schema, and then parses the **actual** outcome counts
(`collected`, `passed`, `skipped`, `failed`, `xfailed`, `xpassed`,
`deselected`). A skip is a rejection, exactly like in the typed-vector gate.
