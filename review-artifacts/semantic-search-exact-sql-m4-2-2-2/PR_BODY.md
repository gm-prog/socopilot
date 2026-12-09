# M4.2.2.2 Stage B — exact SQL semantic retrieval

**Base:** `70f96ed53ea680641152bad76cc86498d5b45db4` (Stage A / PR #22, merged)
**Target:** `fix/enrichment-outbox-recovery-20261108` (unchanged by this stage)
**Head of this pull request:** `68cc7cdc1701a439a528c866bed7488092055b9f`
**Hosted CI of that head:** run **`48369511630`** (run number **100**) — **success**
**The head the measurements were made on:** `c496843006289f77c5b0841d7bb4029d6b03f560`
**Hosted CI of that head:** run **`48364380905`** (run number **95**) — **success**

> The head of the pull request is the commit that carries this file. A
> pull request's run is created *after* the commit it runs, so the file
> in the tree quotes the run of the commit the **measurements** were
> made on (`c496843`, run #95) and leaves the run of the pull
> request's own head to this live description.

> **This pull request was corrected by an independent review on
> 2026-12-09, and corrected again by a second independent review on
> 2026-12-09.** The corrections are described in §"The correction"
> below. Every number was regenerated from a measurement — no number
> was edited by hand. The pull request is kept in **draft**.

---

## The correction

The review reproduced the Stage B evidence independently, found that
it was not reproducible, and found three problems in it. All three
were fixed. A **second** review then found three *further* problems in
the first correction — an invalid before/after comparison, an
over-stated measurement scope, and a two-statement claim that was
generalised past what it proves. Those are corrected too.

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
   `pg_prepared_statements` and recorded **per block**.
3. **The statement bound the vectors as text — a ten-fold regression.**
   The query vector and the zero vector travelled as text parameters
   that the statement cast to `vector`. The custom plan folds the cast
   into a constant; the **generic** plan — the plan a long-lived pooled
   connection uses — evaluated it **once per row**. The two vector
   parameters are now declared with the `vector` type, so the database
   parses them once per execution. The operators, the branches and the
   results are unchanged. The query vector travels as byte for byte the
   same text as before; the zero vector travels as the same **vector**
   in a different text (`[0,0,0,0,0]` became `[0.0,0.0,0.0,0.0,0.0]`),
   and the database itself is asked to confirm the equality.

### The second correction

4. **The before/after comparison was invalid, and the ratio it
   published was not proved by it.** The first correction compared the
   statement of *before* the change, measured through the **database
   retrieval path**, with the statement of *after* it, measured through
   the **ranking helper alone**. The two numbers came from two
   **different layers**, so the ratio was not apples-to-apples, and the
   **10.1×** it published is **withdrawn**.

   The comparison has been redone through **one** layer, on **one**
   connection, in **one** session, **interleaved** — one execution of
   each form per round, **8 warm-ups** and **30 measured executions**
   each, same tenant, same statistics, same warm cache. Both forms ran
   their measured executions on the **generic** plan (30 generic / 0
   custom plans each), and both issued **two** statements per
   execution:

   | the form of the statement, through the **database retrieval path**, 10 000 rows | p50 | p95 | min | max |
   |---|---|---|---|---|
   | **before** the correction (the vectors as text) | **1 001.657 ms** | 1 134.521 ms | 925.075 ms | 1 187.983 ms |
   | **after** the correction (the vectors as vectors) | **104.519 ms** | 118.204 ms | 92.208 ms | 143.097 ms |

   The ratio of the two p50 is **9.58×**, and it is now a ratio of the
   two forms of the **same statement through the same layer**. It is
   **not** the ratio of the endpoint, and it is **not** the ratio of the
   separate five-form root-cause experiment (which used one connection
   per form and therefore cannot support a same-session comparison).
   The raw samples are in
   `review-artifacts/semantic-search-exact-sql-m4-2-2-2/plans/application-plan-probe.json`,
   and the table above is **rendered from that file** by
   `render_probe_comparison.py` — it is never typed by hand.
5. **The benchmark scope was over-stated.** The harness measures the
   **database retrieval path** — the readiness aggregate, the rollout
   decision and the retrieval helper the route then takes. It does
   **not** measure the endpoint. The embedding call, the validation
   before the database work, the HTTP/ASGI/authentication overhead and
   the response serialization are all outside it, and the **full
   endpoint / end-to-end latency is neither measured nor estimated**.
   Three latencies are now kept apart everywhere:
   * the **exact ranking helper** latency (one statement);
   * the **database retrieval path** latency (the measured scope);
   * the **full endpoint / end-to-end** latency — **not measured**.
6. **The two-statement claim was generalised past what it proves.** The
   ordinary **result-bearing** exact retrieval issues **two**
   statements on the route (one readiness aggregate, one ranking). The
   **empty-ranking** branch asks **one more question** — a compatibility
   check that tells *"the tenant holds no comparable vector"*
   (`index_not_ready`) apart from *"comparable vectors, but no alert
   matched"* (`no_matches`) — so that branch issues **three**. The
   branch changes **no** response semantics, and a new regression test
   pins both the third statement and the `no_matches` status.

### The local environment observation

The whole backend without a database fails **one** test in this
sandbox (`test_openapi_health_contract.py`). The first correction
called it "pre-existing" on the strength of a claim about the base
commit; the second review required a **pinned base-versus-head
reproduction with logs** before that word may be used. It now exists:

* `reproduce_base_vs_head.sh` runs the test at the pinned base
  `70f96ed` and at the head, in the same environment;
* the transcripts are saved in
  `review-artifacts/semantic-search-exact-sql-m4-2-2-2/base-vs-head/`
  (`base.txt`, `head.txt`, `environment.txt`, `comparison.txt`);
* **both** sides fail **identically** —
  `/api/v1/health should have exactly one GET route; found 0` — so the
  failure is **not** caused by this pull request;
* the **cause** is the sandbox's **FastAPI 0.166.0**, which is
  **outside** the range the repository pins
  (`fastapi>=0.115.0,<0.136.0` in `backend/requirements.txt`). The
  newer FastAPI keeps the routes of an included router behind a lazy
  `_IncludedRouter`; the application carries a compatibility patch for
  exactly that class, the *test* does not.

The hosted CI installs the pinned requirements, and there the backend
suite is green.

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
| the `OFFSET 0` fence is **kept**, not removed | the interleaved measurement does **not** show a latency benefit; the fence is a **structural** guarantee that the planner may not pull the sub-select up. The source comment and the evidence say exactly that, and claim no measured speed-up. |

## Evidence

The full evidence document — including the measurement protocol, the
benchmark tables, the plan analyses, the findings, the negative controls
and their transcripts — is in
[`review-artifacts/semantic-search-exact-sql-m4-2-2-2/EVIDENCE.md`](review-artifacts/semantic-search-exact-sql-m4-2-2-2/EVIDENCE.md).

In short:

* **30 tests** against a **real PostgreSQL with pgvector**
  (`backend/tests/test_semantic_search_exact_db.py`), through the real ASGI
  application on a real `AsyncSession` over `postgresql+asyncpg` — a mocked
  session would prove nothing about the SQL. The suite has been run against
  **pgvector 0.6.2 and 0.8.0**.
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
* the **benchmark** measures the production code, and its scope is the
  **database retrieval path** — *not* the endpoint — at 1 000 / 10 000 /
  50 000 / 120 000 rows: the p50, the p95, the minimum, the maximum, the
  sample count, the number of statements, the payload size, the growth of
  the resident memory, the plan state and the parity — with the
  `EXPLAIN (ANALYZE, BUFFERS)` plans stored next to the numbers.
  Every block performs **8 warm-ups and 30 measured executions** on the
  same connection, with a warm page cache.
* the **statement count does not depend on the limit**: the exact ranking
  path issues **one** statement and the route issues **two** for a fully
  converted tenant **on the result-bearing path**; the **empty-ranking
  branch asks one more question** and issues **three**; and the legacy
  path issues `1 + 3 × limit`.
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
* the **hosted CI run of this pull request**: run **`48369511630`** (run
  number **100**) of the head **`68cc7cd`** is **success**: the job
  `Backend tests (3.12)` succeeded, and the fail-closed Stage B gate
  reports **`30 passed; skipped=0; collected=30`** — the whole suite
  **ran** on the hosted service, and no test was skipped. The head the
  measurements were made on, `c496843`, has its own green run #95
  (`48364380905`) with the same gate result. The gate rejects a
  skip, so that number means that the suite **ran** on the hosted
  service. The runs of the pull request are:

  | run number | run id | head | conclusion |
  |---|---|---|---|
  | 92 | `48343184383` | `a8478ea3c21f36de9ad00fabdec931f8875684bb` | success |
  | 93 | `48344497526` | `636493263e3a59cc031575670f7ca6362b82f7ba` | success |
  | 94 | `48345826051` | `0820c67ddbe43f893d3091613766c7cf97547169` | success |
  | 95 | `48364380905` | `c496843006289f77c5b0841d7bb4029d6b03f560` | success |
  | 96 | `48365811644` | `b1e31f0010c4732e4d5692ab984820ed0b378623` | success |
  | 97 | `48367042915` | `08c6a258d175ed1ed7f239844ff369d60b295f43` | success |
  | 98 | `48367247385` | `647a8a25b8d5d6182800b7354505901f39501438` | success |
  | 99 | `48368377969` | `a976608c03b95b60aecbc57297ce84c0110e0eed` | success |
  | **100** | **`48369511630`** | **`68cc7cdc1701a439a528c866bed7488092055b9f`** | **success** |

  Run #92 carries the implementation correction; runs #93 and #94 are the
  **two documentation-only commits** on top of it; run #95 carries the
  **second correction**.

## The scope of every published latency

| Latency | Published? |
|---|---|
| the **exact ranking helper** (one statement, in isolation) | **yes** — separately, and labelled |
| the **database retrieval path** (readiness + rollout decision + retrieval) | **yes** — this is the scope of the benchmark and of the before/after comparison |
| the **full endpoint / end-to-end** (embedding call, request validation, HTTP/ASGI/authentication, response serialization) | **no — neither measured nor estimated** |

The numbers are the numbers of the **sandbox** (two cores, PostgreSQL
16.2, pgvector 0.8.0), of a **warm cache**, and of a **single
connection**. The hosted service is PostgreSQL 16.16, and its
**pgvector version was not queried**, so no version parity with the
sandbox is claimed.

## The CI gate

`tests/test_semantic_search_exact_db.py` skips itself when
`TEST_DATABASE_URL` is absent, and pytest exits **zero** for a skip-only
module — so without a gate the suite would never be executed in CI at all.
`.github/workflows/ci.yml` therefore gains a **fail-closed** step that
requires the variable, requires the suite, requires a successful collection,
resets the schema, and then parses the **actual** outcome counts
(`collected`, `passed`, `skipped`, `failed`, `xfailed`, `xpassed`,
`deselected`). A skip is a rejection, exactly like in the typed-vector gate.
