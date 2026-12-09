# Evidence — M4.2.2.2 Stage B, exact SQL semantic retrieval

All results in this document were produced in the Arena sandbox on
2026-12-09. No real model was contacted (no Ollama instance is
reachable) — the embedding call is stubbed in every test, exactly as the
CI suites stub it.

> **This document was rewritten by an independent review on 2026-12-09.**
> The first version of it was **wrong** in three ways, and the correction
> is described in §0. Every number below was **regenerated** from a
> measurement; no number was edited by hand.

---

## 0. The correction of 2026-12-09

The review of PR #23 was asked to reproduce the Stage B evidence
independently. It found that the evidence was not reproducible, and
that three things were wrong with it. All three are corrected here.

### 0.1 The percentile was not a percentile

The first version of `benchmark.py` computed the p95 like this:

```python
"p95_ms": round(ordered[max(0, int(len(ordered) * 0.95) - 1)], 3)
```

That selects an **index**, not a percentile. It is off by one against
the nearest-rank convention, and it collapses:

| samples | the index the old formula chose | what it published as "p95" |
|---|---|---|
| 2 | `int(1.9) - 1 = 0` | the **minimum** |
| 5 | `int(4.75) - 1 = 3` | the fourth of five values |
| 30 | `int(28.5) - 1 = 27` | the 28th of thirty values |

With two samples the published p95 was **below** the p50, which is
impossible for a percentile. Every p95 in the first version of
`benchmark-results.json` was therefore wrong and **none of it was
reused**.

The correction uses the **inclusive linear-interpolation** method: the
rank of the quantile is `(n - 1) * q` and the value is the linear
interpolation between the two samples that surround it. That is the
method NumPy's `numpy.percentile` uses by default, the method Excel's
`PERCENTILE.INC` uses, and the method NIST describes as **method 5**
("linear interpolation of the empirical distribution function"). The
method is monotone in `q`, so `p95 >= p50` cannot be violated by the
arithmetic.

The new implementation is in `benchmark.py::_percentile` and
`benchmark.py::_percentiles`. Its unit tests are in the companion
`test_benchmark.py` — **28 tests**, all of them runnable without a
database:

| Test | What it proves |
|---|---|
| `test_the_percentile_is_the_linear_interpolation_of_the_ranks` | the known answers of the method, for the sample sizes 1, 2, 5, 20 and 40 |
| `test_the_percentile_agrees_with_the_reference_implementation` | the same, against an independent reference implementation of the method, for the sample sizes 2, 5, 20 and 40 |
| `test_the_reported_statistics_of_a_known_sample_set` | the reported p50 / p95 / min / max / sample count, for the sample sizes 2, 5, 20 and 40 |
| `test_the_reported_p95_is_never_below_the_reported_p50` | the property the old implementation violated — checked over 2 950 random sample sets of every size from 1 to 59 |
| `test_the_percentile_is_monotone_in_the_quantile` | the percentile never decreases when the quantile increases, and `p50 <= p95 <= p100` |
| `test_the_old_index_formula_would_have_published_an_impossible_number` | the old formula is *shown* to be wrong, so that the correction is pinned |
| `test_the_sample_size_of_a_percentile_is_enforced_at_the_boundary` | 29 samples → no p95; 30 samples → a p95 |
| `test_the_percentile_refuses_an_empty_sample_set`, `test_the_percentile_refuses_a_quantile_outside_the_unit_interval`, `test_the_statistics_need_at_least_one_sample` | the boundary cases of the API |
| `test_the_median_of_an_even_sample_set_is_the_mean_of_the_two_middle_ones`, `test_the_statistics_do_not_depend_on_the_order_of_the_samples` | the median and the order-independence of the report |

**The rule that a p95 needs at least 30 samples** is enforced in the
harness itself (`MIN_SAMPLES_FOR_PERCENTILE = 30`): below it, the p95
is `null` and the result carries a `percentile_note` that says why. The
p50 is published whenever there is at least one sample, because the
median of a handful of samples is still the median of those samples.

### 0.2 The measurement method was not the application's method

The first version measured with **one** warm-up and **2 to 7** measured
executions per shape, and it published a p95 computed from those. Three
things were wrong with that:

* **Too few samples.** A percentile of two or seven samples is not a
  percentile (§0.1).
* **The plan state was not controlled.** PostgreSQL plans the first
  five executions of a prepared statement with the *custom* plan (the
  parameter values are known) and may switch to the *generic* plan
  (the values unknown) afterwards. The two plans did **not** cost the
  same — see §8. A measurement that mixes them measures neither.
* **The headline was the helper, not the route.** The tables mixed the
  ranking helper (one statement) with the complete route (the readiness
  aggregate plus the path), and the two were not always separated.

The corrected protocol is in §6. Every block now performs **8 warm-ups
and 30 measured executions** on the **same connection**, and the plan
state of the measured executions is read from
`pg_prepared_statements` and **recorded per block**.

### 0.3 The statement bound the vectors as text — a ten-fold regression

The review reproduced the generic-plan regression through the **actual
application path** (§8) and found its cause: the query vector and the
zero vector travelled as **text** parameters that the statement cast to
`vector` (`CAST($1::VARCHAR AS VECTOR)`).

With the custom plan the cast is folded into a constant at planning
time. With the generic plan — the plan a long-lived pooled connection
uses — the parameter is unknown at planning time, the cast is no longer
constant, and PostgreSQL parses the text of the query vector **again for
every row of the tenant**.

This was a defect in the code of the very pull request under review, so
it was **fixed** (§8.3), with a targeted change and **four** new tests.
The operators, the branches and therefore the results are unchanged;
only the *declared type* of two parameters changed.

**One nuance, measured and not assumed.** The *value* of the query
vector travels as byte for byte the same text as before; the text of
the **zero** vector does not — it was `[0,0,0,0,0]` and it is now
`[0.0,0.0,0.0,0.0,0.0]`. The two are different strings and the very
same **vector**: the probe of §4.1.1 asks the database itself, with
`vector_in` as the judge, and the answer is `true` in every case.

### 0.4 What was **not** changed

| Not touched | Why |
|---|---|
| the tenant fence, the authorisation, the profile provenance | the correction is about two parameter types, nothing else |
| the fallback rule (a partially converted tenant is served by the complete legacy path) | unchanged, and re-proven by the suite |
| the zero-vector semantics (a zero-norm vector scores `0.0` and outranks the negative scores) | unchanged, and re-proven by the suite |
| the dimension filter (`vector_dims`) | unchanged |
| the join before the limit | unchanged |
| the `OFFSET 0` fence | **retained** — see §8.4 |
| the response semantics and the status codes | unchanged; the OpenAPI export is byte-identical to the base commit's |
| the migrations | there is none; the Alembic chain still ends at `d4e7b1a92c58` |
| the backfill of Stage A | unchanged |
| the ANN/HNSW/IVFFlat/Qdrant/OpenSearch question | there is no vector index, before or after |
| the dimension of the column | `embedding_v` stays `VECTOR` without a dimension constraint |
| any production data | every probe ran against a **disposable** database |
| the global settings, the pool, the server configuration | nothing of the sort was introduced |

### 0.5 The artifacts of the review

Everything in this directory is reproducible; nothing of it is a
hand-written number.

| File | What it is |
|---|---|
| `benchmark.py` | the measurement harness: it drives the **production** code against a disposable PostgreSQL with pgvector |
| `benchmark-results.json` | the raw result of the last complete run of the harness |
| `render_evidence_tables.py` | renders the tables of §7 **from** `benchmark-results.json`, so that a table and the result file cannot disagree |
| `test_benchmark.py` | the unit tests of the percentile and of the statistics (28 tests, no database needed) |
| `probe_application_plan.py` | the reproduction of the finding of §8, through the actual application path |
| `probe_root_cause.py` | the isolation of the cause of §8.2: the five forms of the statement, measured interleaved |
| `probe_stale_statistics.py` | the reproduction of the finding of §9, through the actual application path |
| `probe_wire_format.py` | the measurement of §4.1.1: what the two vector parameters look like on the wire |
| `negative_controls.py` | the six controls of §10 |
| `negative-controls/` | the transcript of every control |
| `plans/` | the raw plans and reports: the `EXPLAIN (ANALYZE, BUFFERS)` plan of every measured block, and the raw report of every probe |

---

## 1. What this stage is, and what it is not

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

## 2. Provenance

| Item | Value |
|------|-------|
| Repository | `gm-prog/socopilot` (`https://github.com/gm-prog/socopilot.git`) |
| Base commit | `70f96ed53ea680641152bad76cc86498d5b45db4` |
| Base commit title | `Merge pull request #22 from gm-prog/arena/bc104e9a-socopilot` |
| Base PR | #22 (Stage A, typed vector storage and safe backfill) — **merged**, unchanged by this stage |
| Integration ref | `fix/enrichment-outbox-recovery-20261108` — unchanged |
| Schema migration | **none** — the Alembic chain still ends at `d4e7b1a92c58` |
| Pull request | **#23** — https://github.com/gm-prog/socopilot/pull/23 (kept in **draft**) |
| Hosted CI | see §5.3 — the run of the **current** head, verified green |

The pins were verified before anything was changed: the remote base
branch tip, the base of PR #23, the remote head branch and the head of
PR #23 were compared with the required values, and the pull request was
found to hold exactly one commit, directly parented by the required
base. The pull request was put back into **draft** before the work
started and was never marked ready, merged or force-pushed.

---

## 3. The implementation

### 3.1 `backend/app/vector/exact.py`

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

### 3.2 `backend/app/api/v1/search.py`

The route runs, in this order:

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

### 3.3 `backend/app/vector/store.py`

`VectorStore.semantic_search()` (the synchronous caller) takes the same
readiness decision and the same exact/legacy branch, from the same
builders.

---

## 4. The correctness evidence

### 4.1 The suite: `backend/tests/test_semantic_search_exact_db.py`

29 tests against a **real PostgreSQL with pgvector**, through the real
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
| H | `test_the_vector_parameters_are_bound_as_vectors` | **the guard of the correction of §0.3**: the statement declares the vector parameters with the `vector` type and casts **no** text parameter |
| H | `test_the_prepared_statement_binds_the_vectors_as_vectors` | the **database** agrees: `pg_prepared_statements.parameter_types` holds `vector` for the two vector parameters |
| H | `test_the_vector_travels_as_the_very_same_text_as_before` | the **value** of the query vector did not change: pgvector's own bind processor writes byte for byte the text the old code wrote |
| H | `test_the_zero_vector_is_the_same_vector_as_the_one_of_before` | the zero vector's *text* changed (`[0,0,…]` → `[0.0,0.0,…]`), its *vector* did not — and the **database** is the judge |
| I | `test_the_synchronous_store_uses_the_same_exact_ranking` | the synchronous store produces the same ranking |
| I | `test_the_synchronous_store_falls_back_for_an_unconverted_tenant` | the synchronous store falls back completely |

The four tests of group H are **new** in the correction of §0.3. The
first one is a pure assertion on the rendered statement — it cannot be
satisfied by a statement that casts a text parameter, and it does not
depend on a timing. The second one reads the type of the parameters
from the catalogue of the server itself, so it proves that the
*database* sees the vectors as vectors. The last two pin the *value*.

#### 4.1.1 The wire format, measured

`probe_wire_format.py` compares the two formatters of the code of
**before** the correction with the two formatters of the code of
**after** it, and asks the database whether the two texts are the same
vector. Its raw report is `plans/wire-format-probe.json`.

| the parameter | the text | the vector |
|---|---|---|
| the query vector | **byte for byte identical** in the 6 representative cases and in the 200 random ones | identical in every case |
| the zero vector | **different**: `[0,0,0,0,0]` became `[0.0,0.0,0.0,0.0,0.0]` | **identical** in every case — `vector_in` parses both to the same vector |

```
the query vector
  ordinary         text identical: True  same vector: True
  negative         text identical: True  same vector: True
  integral         text identical: True  same vector: True
  tiny             text identical: True  same vector: True
  large            text identical: True  same vector: True
  one dimension    text identical: True  same vector: True
the zero vector
  ordinary         text identical: False same vector: True
  negative         text identical: False same vector: True
  integral         text identical: False same vector: True
  tiny             text identical: False same vector: True
  large            text identical: False same vector: True
  one dimension    text identical: False same vector: True
200 random query vectors: {'samples': 200, 'text_identical': 200, 'same_vector': 200}
```

The zero vector could have been kept byte-identical by binding it as a
text parameter — and that is exactly what **must not** be done: a text
parameter is cast **per row** under the generic plan, which is the
defect of §0.3. The measurement of §8.2 shows the difference: binding
only the query vector as a vector left the statement at 208 ms, and
binding both brought it to 88 ms. The text of the zero vector is a
traded byte for a two-and-a-half-fold gain, and the *vector* that
reaches the database is unchanged.

### 4.2 The parity is exact, not approximate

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

### 4.3 The tie-break order is the same in both paths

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

### 4.4 pgvector version parity

The whole Stage B suite was run against **two** PostgreSQL + pgvector
builds — 0.6.2 and 0.8.0, the two ends of the range the project may
meet:

| pgvector | Suite | Result |
|---|---|---|
| 0.6.2 | `test_semantic_search_exact_db.py` | **29 passed** (the suite of the correction) |
| 0.6.2 | `test_tenant_search_isolation.py` + `test_embedding_contract.py` + Stage B | **95 passed** |
| 0.8.0 | `test_semantic_search_exact_db.py` | **29 passed** (the suite of the correction) |
| 0.8.0 | `test_tenant_search_isolation.py` + `test_embedding_contract.py` + Stage B | **95 passed** |

The zero-vector behaviour that Stage B has to reproduce (`NaN` from
pgvector, and PostgreSQL sorting `NaN` after every real number) was
verified against both versions.

Both versions were built and run **in the same sandbox**: pgvector 0.8.0
from its release tarball against the PostgreSQL 16.2 of the `pgserver`
wheel, and pgvector 0.6.2 from its own release tarball against a second
PostgreSQL 16.2 built for the purpose. The benchmark of §7 was produced
with **0.8.0**; the environment block of `benchmark-results.json`
records the version it ran against.

---

## 5. The CI-equivalent validation

Every database suite got its **own freshly migrated database**, because
the migration-parity suite drops and rebuilds the public schema and
would otherwise disturb the others.

| Suite | Result |
|---|---|
| the whole backend without a database (CI's `pytest -q`) | **376 passed, 248 skipped, 1 failed** — the one failure is the pre-existing one of §5.1 |
| tenant semantic-search isolation | **7 passed** |
| typed vector storage and backfill | **46 passed** |
| embedding re-index | **10 passed** |
| P0 security tenant-isolation | **26 passed** |
| analyst alert workflow | **39 passed** |
| worker DB session | **22 passed** |
| enrichment recovery, enrichment migration and model/migration parity | **59 passed** |
| embedding contract | **59 passed** |
| **Stage B exact semantic search** | **29 passed, 0 skipped** |
| OpenAPI: the export of Stage B vs the export of the base commit | **byte-identical** |
| OpenAPI: two exports of the same tree | **byte-identical** |

The 248 skipped tests of the no-database run are the database suites,
which CI runs separately against the PostgreSQL service.

### 5.1 The one pre-existing failure

`test_openapi_health_contract.py::test_health_endpoints_have_one_typed_route_each`
fails **on the base commit too**, in this environment: the committed
`openapi.json` was generated with an older FastAPI/python-multipart, and
the newer dependency adds one line (`"format": "binary"`) to a multipart
schema. The check was therefore replaced by a stronger one for this
stage — the export of the Stage B tree is compared with the export of
the base commit, and the two are **byte-identical**:

```
the export of Stage B is byte-identical to the export of the base commit
```

That is the property Stage B has to keep: the retrieval moved into the
database, but the **contract of the endpoint did not move at all**.

### 5.2 The fail-closed CI gate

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
29 passed in 1.34s
Exact SQL semantic retrieval DB tests executed: 29 passed; skipped=0; collected=29
```

and it was checked to **fail closed**: with `TEST_DATABASE_URL` unset
the step ends with

```
::error::TEST_DATABASE_URL is not set: the Stage B semantic retrieval gate cannot execute
```

and the exit code of the step is **1** — the job would fail, instead of
passing a suite that never ran.

### 5.3 The hosted CI

The hosted CI run of the **current head** of PR #23 is green, including
the Stage B gate:

```
run                : 48343184383   (run number 92)
head               : a8478ea3c21f36de9ad00fabdec931f8875684bb
workflow           : CI
conclusion         : success
job "Backend tests (3.12)" : success  (21 steps)
job "Frontend lint, typecheck, test & build" : success

the annotations of the run:
  Exact SQL semantic retrieval DB tests executed : 29 passed; skipped=0; collected=29
  Tenant semantic-search isolation executed      : 7 passed in 0.27s; skipped=0; collected=7
  Typed vector storage and backfill DB tests executed : 46 passed; skipped=0; collected=46
  Semantic embedding re-index DB tests executed  : 10 passed; skipped=0; collected=10
  Analyst alert workflow executed                 : 39 passed in 7.13s; skipped=0; collected=39
  P0 tenant-isolation executed                   : 26 passed in 2.27s; skipped=0; collected=26
```

The head of the pull request carries **one documentation-only commit**
on top of `a8478ea` — the commit that records this run in this document
and in the pull-request body. It changes no executable file, and its
own run **48344497526** is green with the same gate result
(`29 passed; skipped=0; collected=29`).

The Stage B gate of §5.2 is **fail-closed**: it parses the *actual*
outcome counts of the suite and rejects a skip. A green gate therefore
means that the 29 tests of the suite **ran** on the hosted service — not
that they were skipped.

The hosted service is reported as **PostgreSQL 16.16**; the **pgvector
version of the hosted service was not queried**, and none is claimed
here — the version parity of §4.4 was proven against 0.6.2 and 0.8.0 in
the sandbox, not against the hosted service.

The hosted workflow uses the **floating** image `pgvector/pgvector:pg16`
for its PostgreSQL service. That is the workflow's own choice and it was
not changed by this stage; it does mean that the hosted pgvector version
is whatever that tag currently carries.

### 5.4 The environment of the local measurements

| | local benchmark | hosted CI |
|---|---|---|
| PostgreSQL | **16.2** (the `pgserver` wheel, built for the purpose) | **16.16** (the service of the workflow) |
| pgvector | **0.8.0** (built from the release tarball) | **not queried** — the service uses the floating tag `pgvector/pgvector:pg16` |
| driver | asyncpg over SQLAlchemy `AsyncSession` | the same |
| CPU | two cores of the sandbox | the hosted runner |

The two environments are kept apart on purpose: the numbers of §7 are
**local** numbers, and the hosted run proves that the code passes the
gate, not that it has the same latency.

---

## 6. The measurement protocol

`benchmark.py` measures the **production code** against a disposable
PostgreSQL with pgvector. The protocol is part of the result: the
`protocol` block of `benchmark-results.json` states it, and the tables of
§7 are rendered from that file by `render_evidence_tables.py` — a table
and the result file therefore cannot disagree.

| Property | The protocol |
|---|---|
| the measured path | the **complete route**: the readiness aggregate, the rollout decision and the retrieval path the route then takes, through the real `AsyncSession` over `postgresql+asyncpg` |
| the helper path | the exact ranking helper **in isolation**: one ranking statement, no readiness aggregate. It is published next to the route and is never confused with it |
| warm-ups | **8** executions per block, before the measured ones, on the same connection |
| measured executions | **30** per block (the minimum a percentile needs) |
| the connection | **one** connection per block; every execution of a block uses the same prepared statement |
| the page cache | **warm** — the cache is warmed before the block, and every execution of a block is a warm-cache execution. No cold-cache number is published anywhere |
| the plan state | read from `pg_prepared_statements` **before and after** the measured executions, so that the delta says which plan the measured executions ran with. It is recorded per block |
| the plan states, separately | the block of the plan the connection chose, and a **separate** block on a fresh measurement session whose session is told to keep the custom plan. The setting belongs to the *measurement session*: it is not a global setting, it touches neither the server, nor the database, nor the pool, and **production does not use it** |
| the percentile | inclusive linear interpolation (NumPy/Excel `PERCENTILE.INC`, NIST method 5); a p95 is published only from **30** or more measured samples |
| the statement count | the number of statements the measured block issues, counted by the engine's event hook |
| the memory | the largest growth of the resident memory of the process during a single execution of the block, sampled from `/proc/self/statm` |
| the statistics | refreshed with `ANALYZE` after the bulk load and before anything is measured; the stale-statistics case is measured **separately**, in §9 |

The warm-ups have two jobs, and both matter:

* they put the pages of the tenant into the page cache, so that the
  block measures the retrieval and not the disk;
* they push the prepared statement past PostgreSQL's `custom_plans`
  threshold, so that the measured executions run with the plan the
  application really uses.

---

## 7. The benchmark

The environment is PostgreSQL 16.2 with pgvector 0.8.0 on a two-core
sandbox. The raw numbers — the p50, the p95, the minimum, the maximum,
the sample count, the statement count, the payload size, the growth of
the resident memory, the plan state and the parity — are in
`benchmark-results.json`, and the plans are in `plans/`.

### Table 1 — the skewed scenario, the complete route

| rows | limit | path | route p50 | route p95 | route min | route max | samples | plan state | route stmts | route RSS growth |
|---|---|---|---|---|---|---|---|---|---|---|
| 1,000 | 5 | `sql_exact` | 14 ms | 18 ms | 12 ms | 19 ms | 30 | generic (30G/0C) | 2 | 0.1 MiB |
| 1,000 | 10 | `sql_exact` | 12 ms | 14 ms | 11 ms | 16 ms | 30 | generic (30G/0C) | 2 | **0 B** |
| 1,000 | 50 | `sql_exact` | 13 ms | 14 ms | 12 ms | 14 ms | 30 | generic (30G/0C) | 2 | **0 B** |
| 10,000 | 5 | `sql_exact` | 97 ms | 111 ms | 93 ms | 117 ms | 30 | custom (0G/30C) | 2 | **0 B** |
| 10,000 | 10 | `sql_exact` | 98 ms | 117 ms | 91 ms | 135 ms | 30 | custom (0G/30C) | 2 | **0 B** |
| 10,000 | 50 | `sql_exact` | 90 ms | 97 ms | 86 ms | 109 ms | 30 | custom (0G/30C) | 2 | **0 B** |
| 50,000 | 10 | `sql_exact` | 544 ms | 636 ms | 484 ms | 665 ms | 30 | custom (0G/30C) | 2 | **0 B** |
| 50,000 | 50 | `sql_exact` | 518 ms | 603 ms | 466 ms | 608 ms | 30 | custom (0G/30C) | 2 | **0 B** |
| 120,000 | 10 | `sql_exact` | 892 ms | 975 ms | 853 ms | 1.10 s | 30 | custom (0G/30C) | 2 | **0 B** |

### Table 2 — the skewed scenario, the helpers next to the route

| rows | limit | legacy p50 | exact p50 | exact p95 | exact min | exact max | exact samples | legacy stmts | exact stmts | legacy RSS growth | exact RSS growth |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 1,000 | 5 | 307 ms | 11 ms | 12 ms | 10 ms | 12 ms | 30 | 16 | 1 | 21.7 MiB | 0.0 MiB |
| 1,000 | 10 | 315 ms | 12 ms | 14 ms | 11 ms | 16 ms | 30 | 31 | 1 | 11.8 MiB | **0 B** |
| 1,000 | 50 | 373 ms | 12 ms | 15 ms | 11 ms | 15 ms | 30 | 151 | 1 | 1.0 MiB | **0 B** |
| 10,000 | 5 | 3.45 s | 103 ms | 142 ms | 87 ms | 154 ms | 30 | 16 | 1 | 344.3 MiB | **0 B** |
| 10,000 | 10 | 3.46 s | 91 ms | 136 ms | 85 ms | 141 ms | 30 | 31 | 1 | 361.3 MiB | **0 B** |
| 10,000 | 50 | 3.32 s | 85 ms | 123 ms | 84 ms | 138 ms | 30 | 151 | 1 | 276.6 MiB | **0 B** |
| 50,000 | 10 | not measured | 471 ms | 511 ms | 444 ms | 540 ms | 30 | – | 1 | – | **0 B** |
| 50,000 | 50 | not measured | 494 ms | 584 ms | 455 ms | 627 ms | 30 | – | 1 | – | **0 B** |
| 120,000 | 10 | not measured | 911 ms | 995 ms | 825 ms | 1.05 s | 30 | – | 1 | – | **0 B** |

### Table 3 — the plan states, measured separately

| rows | scenario | limit | route p50 (the plan the connection chose) | route p50 (custom plan) | exact p50 (the plan the connection chose) | exact p50 (custom plan) |
|---|---|---|---|---|---|---|
| 1,000 | skewed | 5 | 14 ms (generic (30G/0C)) | 12 ms (custom (0G/30C)) | 11 ms (generic (30G/0C)) | 12 ms (custom (0G/30C)) |
| 1,000 | skewed | 10 | 12 ms (generic (30G/0C)) | 13 ms (custom (0G/30C)) | 12 ms (generic (30G/0C)) | 12 ms (custom (0G/30C)) |
| 1,000 | skewed | 50 | 13 ms (generic (30G/0C)) | 13 ms (custom (0G/30C)) | 12 ms (generic (30G/0C)) | 12 ms (custom (0G/30C)) |
| 1,000 | multi | 5 | 9 ms (custom (0G/30C)) | 6 ms (custom (0G/30C)) | 5 ms (custom (0G/30C)) | 5 ms (custom (0G/30C)) |
| 1,000 | multi | 10 | 6 ms (generic (30G/0C)) | 7 ms (custom (0G/30C)) | 5 ms (generic (30G/0C)) | 6 ms (custom (0G/30C)) |
| 1,000 | multi | 50 | 6 ms (generic (30G/0C)) | 7 ms (custom (0G/30C)) | 5 ms (generic (30G/0C)) | 6 ms (custom (0G/30C)) |
| 1,000 | partial | 5 | 286 ms (no ranking statement (the legacy path)) | 292 ms (no ranking statement (the legacy path)) | 10 ms (generic (30G/0C)) | 11 ms (custom (0G/30C)) |
| 1,000 | partial | 10 | 299 ms (no ranking statement (the legacy path)) | 304 ms (no ranking statement (the legacy path)) | 11 ms (generic (30G/0C)) | 11 ms (custom (0G/30C)) |
| 1,000 | partial | 50 | 358 ms (no ranking statement (the legacy path)) | 391 ms (no ranking statement (the legacy path)) | 13 ms (generic (30G/0C)) | 11 ms (custom (0G/30C)) |
| 1,000 | ties | 5 | 14 ms (generic (30G/0C)) | 14 ms (custom (0G/30C)) | 13 ms (generic (30G/0C)) | 13 ms (custom (0G/30C)) |
| 1,000 | ties | 10 | 14 ms (generic (30G/0C)) | 14 ms (custom (0G/30C)) | 11 ms (generic (30G/0C)) | 12 ms (custom (0G/30C)) |
| 1,000 | ties | 50 | 13 ms (generic (30G/0C)) | 15 ms (custom (0G/30C)) | 12 ms (generic (30G/0C)) | 13 ms (custom (0G/30C)) |
| 10,000 | skewed | 5 | 97 ms (custom (0G/30C)) | 96 ms (custom (0G/30C)) | 103 ms (custom (0G/30C)) | 92 ms (custom (0G/30C)) |
| 10,000 | skewed | 10 | 98 ms (custom (0G/30C)) | 95 ms (custom (0G/30C)) | 91 ms (custom (0G/30C)) | 89 ms (custom (0G/30C)) |
| 10,000 | skewed | 50 | 90 ms (custom (0G/30C)) | 92 ms (custom (0G/30C)) | 85 ms (custom (0G/30C)) | 90 ms (custom (0G/30C)) |
| 10,000 | multi | 5 | 46 ms (custom (0G/30C)) | 40 ms (custom (0G/30C)) | 38 ms (custom (0G/30C)) | 37 ms (custom (0G/30C)) |
| 10,000 | multi | 10 | 44 ms (generic (30G/0C)) | 43 ms (custom (0G/30C)) | 37 ms (generic (30G/0C)) | 38 ms (custom (0G/30C)) |
| 10,000 | multi | 50 | 38 ms (generic (30G/0C)) | 40 ms (custom (0G/30C)) | 38 ms (generic (30G/0C)) | 38 ms (custom (0G/30C)) |
| 10,000 | partial | 5 | 3.18 s (no ranking statement (the legacy path)) | 3.08 s (no ranking statement (the legacy path)) | 74 ms (generic (30G/0C)) | 74 ms (custom (0G/30C)) |
| 10,000 | partial | 10 | 3.15 s (no ranking statement (the legacy path)) | 3.45 s (no ranking statement (the legacy path)) | 82 ms (generic (30G/0C)) | 77 ms (custom (0G/30C)) |
| 10,000 | partial | 50 | 3.22 s (no ranking statement (the legacy path)) | 3.16 s (no ranking statement (the legacy path)) | 76 ms (generic (30G/0C)) | 84 ms (custom (0G/30C)) |
| 10,000 | ties | 5 | 97 ms (generic (30G/0C)) | 94 ms (custom (0G/30C)) | 87 ms (generic (30G/0C)) | 88 ms (custom (0G/30C)) |
| 10,000 | ties | 10 | 101 ms (generic (30G/0C)) | 94 ms (custom (0G/30C)) | 94 ms (generic (30G/0C)) | 91 ms (custom (0G/30C)) |
| 10,000 | ties | 50 | 95 ms (generic (30G/0C)) | 100 ms (custom (0G/30C)) | 94 ms (generic (30G/0C)) | 99 ms (custom (0G/30C)) |
| 50,000 | skewed | 10 | 544 ms (custom (0G/30C)) | 519 ms (custom (0G/30C)) | 471 ms (custom (0G/30C)) | 493 ms (custom (0G/30C)) |
| 50,000 | skewed | 50 | 518 ms (custom (0G/30C)) | 502 ms (custom (0G/30C)) | 494 ms (custom (0G/30C)) | 510 ms (custom (0G/30C)) |
| 120,000 | skewed | 10 | 892 ms (custom (0G/30C)) | 893 ms (custom (0G/30C)) | 911 ms (custom (0G/30C)) | 1.01 s (custom (0G/30C)) |

### Table 4 — the other scenarios

| rows | scenario | limit | path | route p50 | route p95 | samples | route stmts | route RSS growth | legacy p50 | exact p50 | the route's answer == the answer of the path it chose |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 1,000 | multi | 5 | `sql_exact` | 9 ms | 12 ms | 30 | 2 | **0 B** | 303 ms | 5 ms | yes |
| 1,000 | multi | 10 | `sql_exact` | 6 ms | 7 ms | 30 | 2 | **0 B** | 309 ms | 5 ms | yes |
| 1,000 | multi | 50 | `sql_exact` | 6 ms | 7 ms | 30 | 2 | **0 B** | 371 ms | 5 ms | yes |
| 1,000 | partial | 5 | `legacy_jsonb` | 286 ms | 352 ms | 30 | 17 | **0 B** | 297 ms | 10 ms | yes |
| 1,000 | partial | 10 | `legacy_jsonb` | 299 ms | 376 ms | 30 | 32 | **0 B** | 300 ms | 11 ms | yes |
| 1,000 | partial | 50 | `legacy_jsonb` | 358 ms | 427 ms | 30 | 152 | **0 B** | 387 ms | 13 ms | yes |
| 1,000 | ties | 5 | `sql_exact` | 14 ms | 17 ms | 30 | 2 | 0.0 MiB | 334 ms | 13 ms | yes |
| 1,000 | ties | 10 | `sql_exact` | 14 ms | 16 ms | 30 | 2 | **0 B** | 340 ms | 11 ms | yes |
| 1,000 | ties | 50 | `sql_exact` | 13 ms | 14 ms | 30 | 2 | **0 B** | 428 ms | 12 ms | yes |
| 10,000 | multi | 5 | `sql_exact` | 46 ms | 58 ms | 30 | 2 | **0 B** | 3.35 s | 38 ms | yes |
| 10,000 | multi | 10 | `sql_exact` | 44 ms | 55 ms | 30 | 2 | **0 B** | 3.32 s | 37 ms | yes |
| 10,000 | multi | 50 | `sql_exact` | 38 ms | 46 ms | 30 | 2 | **0 B** | 3.34 s | 38 ms | yes |
| 10,000 | partial | 5 | `legacy_jsonb` | 3.18 s | 3.36 s | 30 | 17 | 202.8 MiB | 3.13 s | 74 ms | yes |
| 10,000 | partial | 10 | `legacy_jsonb` | 3.15 s | 3.31 s | 30 | 32 | 180.3 MiB | 3.21 s | 82 ms | yes |
| 10,000 | partial | 50 | `legacy_jsonb` | 3.22 s | 3.62 s | 30 | 152 | 158.5 MiB | 3.18 s | 76 ms | yes |
| 10,000 | ties | 5 | `sql_exact` | 97 ms | 135 ms | 30 | 2 | **0 B** | 3.38 s | 87 ms | yes |
| 10,000 | ties | 10 | `sql_exact` | 101 ms | 132 ms | 30 | 2 | **0 B** | 3.37 s | 94 ms | yes |
| 10,000 | ties | 50 | `sql_exact` | 95 ms | 115 ms | 30 | 2 | **0 B** | 3.55 s | 94 ms | yes |

### 7.1 What the benchmark shows, in words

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

---

## 8. Finding: the plan a prepared statement caches

### 8.1 The reproduction, through the actual application path

The application talks to PostgreSQL through asyncpg, which **prepares
every statement**. PostgreSQL runs the first five executions of a
prepared statement with a *custom* plan (the parameter values are
known) and then compares the cost of the *generic* plan (the values
are unknown) with the average cost of the custom ones. If the generic
plan is not more expensive, it is used from then on.

The reproduction is `probe_application_plan.py`, which drives the real
`AsyncSession` over `postgresql+asyncpg`, the real statement builder
of `app.vector.exact` and the real helper of `app.api.v1.search`. It
writes its raw report to `plans/application-plan-probe.json`.

The first version of this document quoted a *standalone* probe
(`probe_offset_fence.py`), which reproduced the effect with a
hand-written statement on a raw asyncpg connection. The effect is
**the same**, but the reproduction through the application is the one
that counts, and it is the one that showed the cause.

### 8.2 The cause

The two forms of the statement differed by a factor of **ten** on the
skewed shape (9 000 rows of one tenant). The cause is **not** the plan
shape: with the vector bound as a vector, the two plans cost the same
(§8.3). The cause is the **cast**:

```sql
-- the statement as it was
... WHEN (alert_embeddings.embedding_v = CAST($4::VARCHAR AS VECTOR)) THEN $5::FLOAT
    ELSE coalesce(alert_embeddings.embedding_v <=> CAST($6::VARCHAR AS VECTOR), $7::FLOAT) END
```

With the **custom** plan the parameter values are known, so PostgreSQL
folds `CAST('[...]'::VARCHAR AS VECTOR)` into a constant at planning
time: the vector is parsed **once** for the whole statement.

With the **generic** plan the parameter is unknown at planning time, the
cast is no longer constant, and PostgreSQL evaluates it **once per row**
of the tenant: it parses the text of the query vector again for every
one of the 9 000 rows.

The reproduction is direct. `probe_root_cause.py` builds **five** forms
of the very same statement, differing only in the way the two vectors
reach the database, and measures them **interleaved** — one execution
of each form per round — on one connection per form, each warmed up
first so that the measured executions run with the **generic** plan.
Its raw report is `plans/root-cause-probe.json`.

| the two vectors reach the database as | the plan | p50 |
|---|---|---|
| two **text parameters**, cast per row (the form of before the correction) | generic | **942.772 ms** |
| the query vector as a text parameter, the zero vector as a literal | generic | **818.106 ms** |
| the query vector as a literal, the zero vector as a text parameter | generic | **208.464 ms** |
| two **literals** | generic | **83.765 ms** |
| two **`vector` parameters** (the production form) | generic | **87.828 ms** |

The table isolates the cause exactly:

* the **query vector** costs **734 ms** of the 943 ms — its text is
  about 10 kB and it was parsed once for every row of the tenant;
* the **zero vector** costs **125 ms** of the 943 ms — it is a short
  text, but it was parsed once per row as well;
* together the two casts cost **859 ms** of the 943 ms.

And the production form — the two vectors bound as `vector` — is
**as fast as inlining them as literals** (87.8 ms against 83.8 ms).
That is the proof that the parameter *type*, and nothing else, was the
defect: the production statement now costs what a statement with the
vectors hard-coded into it costs.

### 8.3 The correction

The two vector parameters are now declared with the **`vector`** type:

```sql
... WHEN (alert_embeddings.embedding_v = CAST($4 AS VECTOR)) THEN $5::FLOAT
    ELSE coalesce(alert_embeddings.embedding_v <=> CAST($6 AS VECTOR), $7::FLOAT) END
```

PostgreSQL resolves a parameter that is cast to a known type to that
type, so the value is parsed by `vector_in` **when the parameter is
bound** — once per execution — and not once per row.

| | before the correction | after the correction |
|---|---|---|
| the generic plan of the route, 9 000 rows | **881 ms** (p50 of 30) | **87 ms** (p50 of 30) |
| the custom plan of the route | 84 ms | 84 ms |
| the route at 120 000 rows, stale statistics | see §9 | see §9 |

**The same session, the two statements, one after the other.** The
numbers above come from two separate runs. The probe of §8.1 was
extended so that it runs the statement of **before** the correction and
the statement of **after** it **in the same session**, on the same
connection, with the same data — so that the comparison cannot be
explained by the state of the machine:

| the statement of the **complete route**, 10 000 rows | p50 | p95 | min | max |
|---|---|---|---|---|
| **before** the correction (the vectors as text) | **918.712 ms** | 1 050.375 ms | 888.020 ms | 1 100.335 ms |
| **after** the correction (the vectors as vectors) | **91.172 ms** | 100.518 ms | 88.002 ms | 101.575 ms |

The ratio is **10.1**. Both statements ran on the same connection, in
the same session, with the same prepared-statement cache and the same
data; the only difference is the declared type of the two parameters.

The change is deliberately minimal:

* the **vectors** are the same vectors — the query vector travels as
  byte for byte the same text as before, and the zero vector travels
  as the same vector in a different text (§4.1.1);
* the **operators** are the same (`<=>`, `=`);
* the **branches** are the same, so the zero-vector semantics, the
  dimension filter and the fallback rule are untouched;
* the `OFFSET 0` fence is untouched;
* there is **no** global setting, **no** change of the pool, **no**
  change of the server or of the database configuration;
* the statement is still one statement, and the route still issues two
  statements for a fully converted tenant.

The four new tests of §4.1 (group H) pin the correction, so that the
defect cannot come back unnoticed.

**The alternative was not used.** Forcing the custom plan
(`SET plan_cache_mode = force_custom_plan`) would also have removed the
penalty, but it is a setting of the session or of the server, it would
have to be maintained, and it changes the plan of *every* statement of
that session. The correction removes the cause instead of the symptom,
and it is now unnecessary: with the vectors bound as vectors, the
custom plan and the generic plan cost the same, and the measurement
session does not need the setting any more.

### 8.4 The `OFFSET 0` fence is retained

The fence was **not** removed, and the review did not remove it on
speculation. The three forms of the inner sub-select were measured
through the application path, with the same 8 warm-ups and the same 30
measured executions.

**The measurement is interleaved.** The first version of this probe
measured the three variants one after the other — all 30 executions of
the first, then all 30 of the second — and it reported a difference
that the interleaved measurement does **not** reproduce. The drift of
the machine between two blocks of 30 executions is larger than the
effect that was being looked for, so the probe now runs **one
execution of each variant per round**, with one connection per variant:

| the inner sub-select | p50 | p95 | min | max |
|---|---|---|---|---|
| `LIMIT ALL OFFSET $11::INTEGER` (the production form) | **81.836 ms** | 89.000 ms | 80.377 ms | 98.241 ms |
| `LIMIT ALL OFFSET 0` (the fence as a literal) | **86.845 ms** | 95.814 ms | 84.129 ms | 114.004 ms |
| no fence at all | **85.702 ms** | 93.454 ms | 84.084 ms | 110.318 ms |

The three forms are within the noise of each other: the fence does not
change the *latency* of the statement.

**And the plan shape does not change either — on the production
statement.** The plan of the three variants was captured as well, and
all three are the same shape, for the statement of **after** the
correction and for the statement of **before** it:

```
Limit
  Sort
    Subquery Scan
      Nested Loop
        Seq Scan
        Index Scan
```

**A claim of the first version of this document is corrected here.** It
said that without the fence the planner folds the sub-select into the
outer query, the `Subquery Scan` disappears, and the distance
expression is evaluated twice per row. That was measured with a
**hand-written** statement (`probe_offset_fence.py`), not with the
production statement, and it does **not** reproduce on the production
statement: the `Subquery Scan` is there with the fence, without the
fence, and with the fence written as a literal.

The fence is nevertheless kept, and the reason is a **structural
guarantee**, not a performance measurement. `LIMIT ALL OFFSET 0` makes
the sub-select *not simple* for PostgreSQL, so the planner is not
allowed to pull it up: the inner query keeps its own projection and its
own `LIMIT`/`OFFSET` semantics, and the distance expression is
evaluated once per row inside the sub-select. Whether a particular
parameter mix would have led the planner to fold it away is not a
property the code should depend on — the fence removes the
possibility, it changes no row of the result, and it costs nothing
measurable.

### 8.5 The acceptable operating conditions

* The measurement is a **warm-cache** measurement of a **single**
  connection. A cold cache, a cold operating system and a *cold*
  connection (the first five executions of a prepared statement) are
  **not** what the published numbers describe, and they are not
  published.
* The numbers are the numbers of the **sandbox**: two cores, PostgreSQL
  16.2, pgvector 0.8.0. They are not a capacity plan and not a
  service-level objective.
* The scale of a tenant is what drives the cost. At 120 000 rows the
  exact path needs about 1.5 s per request, because the ranking is
  exact and there is no vector index. That is the price of exactness in
  this stage, and it is the reason the stage ships **without** an ANN
  index on purpose.
* The plan a connection settles on depends on the scale and on the
  statistics (§9). It is **recorded** for every block, so that a reader
  always knows which plan a number belongs to.

---

## 9. Finding: the statistics decide the plan

### 9.1 The reproduction, through the actual application path

The reproduction is `probe_stale_statistics.py`, which seeds 120 000
rows into a **disposable** database, asks for the state of the
planner's statistics, asks for the plan, and then runs the **complete
route** — before and after an `ANALYZE`. Its raw report is
`plans/stale-statistics-probe.json`.

Immediately after the bulk load, before any refresh:

```
the planner's statistics: {"alert_embeddings": {"reltuples": -1.0, "relpages": 0}, ...}
```

`reltuples = -1` means: *the table has never been analyzed*. The plan
the planner builds from that is the plan for a table of **one** row.

### 9.2 What the refresh changes

At the 120 000-row scale, on the disposable database of the probe, with
the **complete route** (the readiness aggregate plus the ranking):

| | before the `ANALYZE` | after the `ANALYZE` |
|---|---|---|
| `pg_class.reltuples` of `alert_embeddings` | **-1** — the table has never been analyzed | **120 000** |
| the rows the planner **estimates** for the limit | **1** | **10** |
| the plan the planner builds | `Limit` → `Sort` → `Subquery Scan` → `Nested Loop` → `Bitmap Heap Scan` + `Memoize` → `Index Scan` | `Limit` → `Sort` → `Subquery Scan` → `Gather` → `Nested Loop` → `Seq Scan` + `Index Scan` |
| the cost the planner estimates | 570.03 | 7 457.83 |
| the route, one execution | 2 105 ms | – |
| the route, twelve executions | 1 593 ms … 1 702 ms | – |
| the route, **30 measured executions** | – | **p50 1 540 ms, p95 1 581 ms, min 1 496 ms, max 1 618 ms** |

The duration of the refresh itself was **1.0 s** (and 0.27 s on a second
run) — an `ANALYZE` of a 120 000-row table is cheap.

**The interesting part is what the correction of §0.3 changed here.**
The same probe also runs the route with the statement of **before** the
correction (the vectors bound as text), in the very same session, in the
state where the statistics are stale:

| the statement | the first four executions (the custom plan) | from the fifth execution on (the generic plan) |
|---|---|---|
| the statement of **before** the correction (the vectors as text) | 866 ms, 871 ms, 878 ms, 866 ms | **11 703 ms, 11 522 ms, 11 666 ms, 11 555 ms, 11 755 ms, 11 401 ms, 11 727 ms, 11 393 ms** |
| the statement of **after** the correction (the vectors as vectors) | 1 676 ms, 1 640 ms, 1 606 ms, 1 621 ms | 1 593 ms, 1 635 ms, 1 629 ms, 1 624 ms, 1 694 ms, 1 702 ms, 1 649 ms, 867 ms |

So the anomaly that the first version of this document reported — a
ranking that "did not finish within 120 seconds" on a table of 108 000
rows — was the **combination** of the stale statistics and the per-row
cast of the text parameter. The stale statistics alone made the planner
*estimate* one row instead of 120 000; the per-row cast turned the
resulting plan into a disaster. The correction removed the cast, and
with it the disaster: in the same state, the same session, the same
plan, the route now takes 1.6 s instead of 11.7 s.

**This does not make the statistics irrelevant.** The planner still
*estimates* one row before the refresh, and a plan built on that
estimate is a plan for a table of one row. The estimate is what decides
whether the plan is the sequential scan the exact ranking needs, or an
index-driven plan that reads the TOAST table in index order — one random
read per row. The correction made the *worst* case bearable; it did not
make the wrong estimate right.

### 9.3 What this means for Stage A's backfill and for the operations

* The **readiness rule of Stage B does not depend on the statistics** —
  it is a count of the rows of the tenant, computed by the database
  itself. So the *correctness* of the stage is unaffected by a stale
  plan; only the *speed* is.
* The exact ranking is a **sequential** scan by nature: there is no
  vector index, so the database has to look at every row of the tenant.
  The plan that implements it is therefore the plan that has to be
  chosen, and it is chosen correctly only if the planner knows how many
  rows the table holds.
* **Stage A's backfill** writes the typed column in batches of 100 rows
  and never empties the table, so it does not create the situation of
  an unanalyzed bulk load. The transition from the legacy path to the
  exact path is therefore **not** the moment of the risk: a tenant
  becomes eligible for the exact path row by row, and the planner's
  view of the table does not change discontinuously.
* **The operational note.** The risk is real for any table that is
  populated in bulk — a restore, a data migration, a backfill that
  truncates and reloads. The remedy is cheap: an `ANALYZE` of the
  table after the bulk load. It took **1.0 s** on the 120 000-row
  table of the probe.
* **No claim about autovacuum.** PostgreSQL's autovacuum does
  refresh the statistics of a table, and it does so on its own
  schedule — which is *not* a promise that it happens right after a
  bulk load. This document therefore does **not** say that the
  statistics are refreshed promptly; it says that an operator who
  bulk-loads a table has to refresh them, and that the refresh is
  cheap.

---

## 10. The negative controls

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

### 10.1 Two controls that had to be redesigned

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

## 11. What is deliberately left for a later stage

| Item | Why it is not in this stage |
|---|---|
| an ANN index on `embedding_v` | it needs a **fixed** dimension; the column is unconstrained by design. An ANN index would also trade exactness for recall, and Stage B's contract is *exact* ranking. |
| the backfill of the remaining rows | Stage A's backfill, unchanged. This stage only decides **which path serves a tenant**, so that the rollout can happen one tenant at a time. |
| a fixed-dimension column | the embedding dimension is configurable, and an unknown model family may declare any positive dimension. |
| hybrid (part SQL, part JSONB) results | a hybrid answer would silently drop the unconverted rows. The route serves the **complete** legacy answer for a partially converted tenant. |
| caching, batching, a queue | out of scope; this stage is about *where* the ranking happens. |

---

## 12. The limits of this evidence, and the remaining risks

| Limit / risk | Why it is a limit, and what it would take to remove it |
|---|---|
| the numbers are **local** | two cores, PostgreSQL 16.2, pgvector 0.8.0. The hosted service is PostgreSQL 16.16 and its pgvector version was not queried. A capacity number needs a capacity environment. |
| the numbers are **warm-cache** | every published execution runs with the pages of the tenant in the page cache. A cold-cache number was not published; it would depend on the storage of the deployment. |
| the exact path is **linear** in the rows of the tenant | 1 540 ms at 120 000 rows, because the ranking is exact and there is no vector index. An ANN index would change that — and the trade-off is out of scope for this stage. |
| the plan a connection settles on depends on the scale and on the statistics | it is recorded per block, and the correction of §8.3 removed the case where the two plans differed in cost. It can still differ in *shape*, which is the planner's decision. |
| the **hosted** gate proves the tests pass, not the latency | the hosted run prints the outcome counts, not the benchmark numbers. |
| the **Stage A backfill** was not run at scale here | the probe of §9 used a bulk load, which is the worst case for the statistics; the backfill itself writes in batches of 100 and does not create that situation. |
| the **negative controls** cover six rules | they cover the rules that the suite pins. A rule that no test pins has no control. |
