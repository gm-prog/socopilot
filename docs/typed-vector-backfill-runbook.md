# Typed-vector backfill runbook — converting `alert_embeddings.vector` to `embedding_v`

**Status of this document.** This is the staged procedure for an operational
rollout of the typed-vector conversion (Stage C). **No production, staging or
persistent database was touched by the change that introduced this
document.** The only database the procedure was executed against is the
disposable PostgreSQL of the test environment (see `backend/tests/test_typed_vector_backfill_runner_db.py`).

**This procedure does not establish production readiness.** See
[§13](#13-production-readiness-statement).

Implementation: `backend/scripts/backfill_typed_vectors.py` (the command),
`backend/app/services/vector_backfill.py` (the conversion — the single source
of truth for classification, fencing, conditional updates, rejections and
conflicts), `backend/tests/test_typed_vector_backfill_runner_db.py` (the
database-backed tests).

---

## 1. Scope and non-goals

### What the tool does

It converts the **already stored** JSONB embeddings of **one tenant** into
the **nullable typed** `alert_embeddings.embedding_v` column, using the
embedding profile the deployment is currently configured with. It writes
nothing else: the JSONB `vector` and the `model_name` are not touched, and
no row is created or deleted.

### What the tool explicitly does **not** do

| Non-goal | Why |
|---|---|
| It never calls an embedding provider. | The numbers are already stored. The conversion is a *type change*, not an *embedding*. Re-embedding is a different job (`backend/scripts/reindex_embeddings.py`) with different semantics. |
| It never re-embeds, regenerates or re-indexes. | Re-embedding changes the vector values and therefore the vector space of the stored rows. This tool changes only the representation of values that are already there. |
| It never changes the retrieval behaviour. | Stage B (`backend/app/vector/exact.py`, `backend/app/api/v1/search.py`) decides between `sql_exact` and `legacy_jsonb` from the tenant's readiness. This tool only *moves that readiness*, one tenant at a time, under operator control. |
| It never runs as a migration. | A migration would run inside a schema change, would hold locks for the length of the change and would have no operator in the loop. See [§12](#12-why-this-must-not-run-as-a-migration-or-as-an-api-request). |
| It never runs as an API request. | An HTTP request has a timeout, a request-scoped transaction and no durable report. See [§12](#12-why-this-must-not-run-as-a-migration-or-as-an-api-request). |
| It never creates a scheduled job, a startup hook or a durable job table. | The rollout is operator-driven on purpose. |
| It never adds a vector index. | The typed column is unconstrained (`Vector()` without a dimension), so it cannot carry a pgvector ANN index. Exact SQL is this stage's behaviour. |
| It never touches another tenant. | `--tenant` is mandatory and every statement the service issues carries it. |
| It never runs unattended. | There is no daemon, no retry loop and no scheduling. |

### The scope of one run

One run converts the rows of **one tenant** whose stored `model_name` equals
the **active** profile identity and whose `embedding_v` is still `NULL`.

Rows of another profile are **not** selected. That is deliberate: the
readiness rule of Stage B counts only the rows of the *current* profile
(`profile_typed_null_rows`), so a row of another profile does not keep a
tenant on the legacy path, and converting it would not change anything for
the rollout.

---

## 2. Preconditions

1. The schema is at Alembic head — the typed column exists:
   ```bash
   cd backend && python -m alembic current
   ```
2. The deployment is configured with the embedding profile the rows were
   written under. The tool prints the resolved profile and refuses to guess:
   if `EMBEDDING_DIMENSIONS` / `OLLAMA_EMBED_MODEL` do not describe the
   stored rows, the rows are of another profile and are **not** selected —
   the run converts nothing and says so.
3. The database is reachable from the operator's host with the
   synchronous driver (`postgresql+psycopg2://`).
4. No other backfill run for the same tenant is running. Two concurrent runs
   do not corrupt anything (the conversion is conditional and
   tenant-fenced), but they make the per-batch numbers harder to read.
5. The operator has the tenant UUID. It is **not** guessed and it is
   **not** taken from an alert payload.

---

## 3. The command surface

```
python scripts/backfill_typed_vectors.py --tenant <uuid> [options]
```

| Argument | Default | Meaning |
|---|---|---|
| `--tenant <uuid>` | *required* | The tenant to convert. Required — there is no "all tenants" mode. |
| `--dry-run` | **default** | Report what would be converted; write nothing. |
| `--apply` | off | Actually write. Requires `--confirm-tenant` as well. |
| `--confirm-tenant <uuid>` | none | Must be **exactly** the `--tenant` UUID. Required with `--apply`. |
| `--batch-size <n>` | `100` | Rows per batch. One transaction per batch. |
| `--limit <n>` | none | Operator-controlled bound: at most *n* rows are **examined** in this run (a canary). |
| `--report <path>` | none | Where the JSON report is written (atomically). **Required with `--apply`** — the report is the per-batch checkpoint of the run. A dry run may omit it: the report is then printed to stdout. |
| `--resume-from <path>` | none | Continue from a previous report: the rows that report rejected are not examined again. A checkpoint whose excluded-row inventory is not known to be complete is refused. |
| `--full-retry` | off | Examine **every** typed-NULL row again, including the rows a previous run rejected. Mutually exclusive with `--resume-from`. |
| `--max-report-entries <n>` | `1000` | Upper bound on the **human-readable** rejection/conflict entries written into the report (the run itself is never bounded by it, and the excluded-row ID inventory is never truncated — see [§9](#9-reading-the-report)). |

### Safety defaults

* **Dry-run is the default.** Writing requires `--apply` *and* a second
  argument that repeats the tenant UUID. Typing the UUID twice is the point:
  it makes the target of a destructive operation explicit.
* A missing or mismatched `--confirm-tenant` is refused **before any
  database connection is opened**.
* **`--apply` requires `--report <path>`.** The report is written after
  every batch, so it is the checkpoint a crashed run leaves behind, the
  hand-over to `--resume-from` and the audit trail of what was written. A
  mutating run without one cannot be resumed and cannot be audited, so it
  is refused — before a database session is opened and before anything is
  written. There is no opt-out flag.
* `--tenant` has no default and no "all tenants" value.
* `--limit` bounds the work; an unbounded run is the operator's explicit
  choice.
* The report never contains vector values, credentials or alert payloads.

---

## 4. Dry run (writes nothing)

```bash
cd backend
python scripts/backfill_typed_vectors.py --tenant 3f6b1c2e-0000-4000-8000-000000000001
```

The run prints the resolved profile, the estimate and the scope, and exits
`0`. Nothing is written to the database. The output is the same report the
apply mode writes, so it can be inspected before anything is mutated.

```
  mode                 : dry-run (no writes)
  tenant               : 3f6b1c2e-0000-4000-8000-000000000001
  active profile id    : ollama:nomic-embed-text:v1.5:768:nomic-task-prefix-v1:8000
  provider / model     : ollama / nomic-embed-text:v1.5
  dimensions           : 768
  prefix policy        : nomic-task-prefix-v1
  max input chars      : 8000
  typed-NULL rows (tenant + active profile) : 1234
```

A dry run reports the **readiness of the tenant** — the retrieval path Stage B
would choose for it — and the three counts that decision is made from. It
does not infer the readiness from the number of rows it would convert,
because "no typed-NULL row of the active profile is left" is a different
statement from "this tenant is served by the exact SQL path".

```
  typed-NULL rows (tenant + active profile) : 4
  remaining typed-NULL : 4
  outcome              : dry_run (dry_run)
  readiness (Stage B)  : legacy_jsonb (total rows 4, active-profile rows 4, active-profile typed-NULL 4)
  tenant fully converted: NO -- the tenant is served by the legacy_jsonb path
```

The four states are the ones Stage B distinguishes (see
[§10.2](#102-sql_exact-versus-legacy_jsonb)):

| State | `readiness.retrieval_path` | What it means |
|---|---|---|
| the tenant holds no embedding at all | `no_matches` | There is nothing to match. The search succeeds and returns nothing. |
| the tenant's embeddings all belong to **another** vector space | `index_not_ready` | The index has to be re-indexed for this profile — not converted. |
| the tenant still holds one active-profile row without its typed vector | `legacy_jsonb` | Not fully converted: the complete legacy path serves the result. |
| every active-profile row has its typed vector | `sql_exact` | PostgreSQL ranks the tenant's typed vectors. |

A dry run that finds `0` typed-NULL rows of the active profile is **not**
by itself a converted tenant: an empty tenant and a tenant whose embeddings
all belong to another vector space have none either, and the readiness line
is what tells them apart.

---

## 5. Canary (bounded apply)

```bash
python scripts/backfill_typed_vectors.py \
    --tenant 3f6b1c2e-0000-4000-8000-000000000001 \
    --apply --confirm-tenant 3f6b1c2e-0000-4000-8000-000000000001 \
    --limit 500 --batch-size 50 \
    --report /var/tmp/backfill-canary.json
```

`--limit` bounds the number of rows **examined** in the run (a row that is
examined and found malformed counts against the limit — it consumed a batch
slot). A canary that runs cleanly exits `0`; the report says
`"outcome": "bounded"` and `"tenant_fully_converted": false` while the
tenant still holds typed-NULL rows. The exit code of a canary describes the
*run*, the report describes the *tenant*.

Read the canary report before scaling up:

* `totals.rows_converted` close to `totals.rows_examined` — the stored
  vectors are convertible;
* `rejections` empty — the stored vectors are well-formed;
* `remaining_typed_null_rows` — how much is left.

---

## 6. Bounded apply (the full tenant)

```bash
python scripts/backfill_typed_vectors.py \
    --tenant 3f6b1c2e-0000-4000-8000-000000000001 \
    --apply --confirm-tenant 3f6b1c2e-0000-4000-8000-000000000001 \
    --batch-size 100 \
    --report /var/tmp/backfill-tenant.json
```

Without `--limit` the run keeps going until there is nothing left for it to
examine. The run is **bounded by the data**, not by a time or a row count.

The exit code of an unbounded run is the authoritative answer:

| Exit | Meaning |
|---|---|
| `0` | The tenant is fully converted: `remaining_typed_null_rows == 0`. |
| `1` | The tenant is **not** fully converted, the run stalled, or an unexpected failure occurred. |
| `2` | Usage error (unknown flag, missing `--tenant`, missing/mismatched `--confirm-tenant`, unusable `--resume-from` report). Nothing was written. |

---

## 7. Resume

A run that was interrupted — or that stopped with rejections — can be
continued from its report:

```bash
python scripts/backfill_typed_vectors.py \
    --tenant 3f6b1c2e-0000-4000-8000-000000000001 \
    --apply --confirm-tenant 3f6b1c2e-0000-4000-8000-000000000001 \
    --resume-from /var/tmp/backfill-tenant.json \
    --report /var/tmp/backfill-tenant-2.json
```

`--resume-from` seeds the **exclusion set** with the rows the previous report
rejected. Those rows are then not selected again, so they do not consume a
batch slot of the continuation run and cannot starve the valid rows behind
them. The exclusion happens **in the selection**, before `LIMIT` and before
the row lock.

The resume report is checked before anything is written: if its tenant or
its profile does not match the requested scope, the run refuses to start
(exit `2`). A resume report of another tenant is never applied to this one.

### The excluded-row inventory must be complete

The exclusion set is the list of rows the previous run rejected. A resume
that inherits an **incomplete** list would silently examine the forgotten
rows again: the run would not corrupt anything, but it would re-do work the
operator was told had been done, and the rejection it produces may differ
from the original one. The tool therefore **fails closed**: a checkpoint
whose excluded-row inventory is not known to be complete is refused, before
a database session is opened and before anything is written.

Every report of this tool carries the completeness of its inventory
explicitly, in the `resume` block:

```json
"resume": {
  "rejected_row_ids_complete": true,
  "rejected_row_ids_recorded": 1005,
  "rejected_row_ids_total": 1005,
  "rejections_detail_truncated": true,
  "conflicts_detail_truncated": false
}
```

A checkpoint is refused when

* it carries no `resume` block, or no `rejected_row_ids_complete` flag — an
  unknown inventory is not a complete inventory;
* the flag is `false` — the inventory is truncated;
* `rejected_row_ids_recorded` and `rejected_row_ids_total` disagree, or
  they do not match the length of the `rejected_row_ids` list — the
  checkpoint contradicts itself;
* its legacy `rejected_row_ids_truncated` flag says `true` while the
  `resume` block says the inventory is complete — two statements that
  disagree mean the checkpoint cannot be trusted.

The refusal names the recovery path:

```
the resume report /var/tmp/backfill-tenant.json cannot be used: its
'resume.rejected_row_ids_complete' flag is false: the excluded-row
inventory of the checkpoint is truncated. ... Nothing was written to the
database. Recover with --full-retry (it re-examines every typed-NULL row,
including the rows a previous run rejected, and needs no exclusion
inventory), or resume from a checkpoint whose inventory is complete.
```

**The truncation of the human-readable details is a different thing.** The
`rejections` and `conflicts` lists carry the *reasons* and are capped at
`--max-report-entries` (1 000 by default); the `rejected_row_ids`
**inventory is not capped**, because a truncated exclusion set is a
silently forgotten rejection. A checkpoint whose details are truncated but
whose inventory is complete is therefore accepted — and it excludes every
row, not only the first 1 000.

> A report of a tenant with *n* rejected rows carries *n* row ids — about
> 37 bytes each. A pathological tenant produces a large report; that is the
> price of an inventory that can be trusted.

### The supported recovery path

| Situation | What to do |
|---|---|
| the checkpoint's inventory is complete | `--resume-from <report>` — the rejected rows are excluded, everything else is examined again. |
| the checkpoint's inventory is truncated, missing or inconsistent | `--full-retry` — it starts with **no** exclusion and re-examines every typed-NULL row, including the rows a previous run rejected. It needs no inventory, so it cannot inherit an incomplete one. |
| the report was lost | `--full-retry` as well. A lost report cannot be reconstructed; the rows it rejected are re-examined. |

`--resume-from` and `--full-retry` are mutually exclusive: one inherits an
exclusion set, the other starts without one.

---

## 8. Full retry (re-examine prior rejections)

```bash
python scripts/backfill_typed_vectors.py \
    --tenant 3f6b1c2e-0000-4000-8000-000000000001 \
    --apply --confirm-tenant 3f6b1c2e-0000-4000-8000-000000000001 \
    --full-retry \
    --report /var/tmp/backfill-retry.json
```

`--full-retry` starts with **no** exclusions: every typed-NULL row of the
tenant is examined again, including the rows a previous run rejected. This
is the mode that recovers rows whose stored JSONB was repaired after they
were rejected — and it is the mode that recovers the rejections a **lost
report** could not record (see [§11](#11-interruption-and-recovery-the-honest-crash-model)).

`--full-retry` and `--resume-from` are mutually exclusive: one re-examines
everything, the other re-examines nothing that was already rejected.

---

## 9. Reading the report

The report is a single JSON document. It is written **atomically** (a
temporary file in the same directory, `fsync`, `os.replace`), so a reader
never sees a half-written document.

| Key | Meaning |
|---|---|
| `schema_version` | The report format version (`2`). A version 1 report predates the completeness metadata and **cannot** be resumed — see [§7](#the-excluded-row-inventory-must-be-complete). |
| `run` | `run_id`, start/end timestamps, duration, mode, host, Python version, the redacted database target. |
| `scope` | Tenant, the complete active profile (id, provider, model, dimensions, prefix policy, input bound), batch size, limit, report path, resume source, full-retry flag. |
| `estimate.initial_typed_null_rows` | The number of typed-NULL rows of the tenant **and** the active profile when the run started. This is the size of the job. |
| `estimate.initial_typed_null_rows_excluding_prior_rejections` | The same number without the rows a resumed run excludes. |
| `batches[]` | One entry per batch: `planned`, `converted`, `rejected`, `conflicts`, `reason_counts`, timings, and the number of excluded rows at that point. |
| `totals` | `batches`, `rows_examined`, `rows_converted`, `rows_rejected`, `rows_conflicted`, `excluded_row_ids`. |
| `rejections[]` | The rows that were **not** converted because their stored value is malformed, with the reason code, the observed/expected dimensions and a safe detail. Capped at `--max-report-entries`. |
| `conflicts[]` | The rows whose conditional update matched nothing — somebody else wrote them, or their tenant/profile/source changed after they were selected. The backfill did not touch them. Capped at `--max-report-entries`. |
| `rejected_row_ids[]` | **The authoritative excluded-row inventory** of a resumed run: every row id this run rejected, plus every row id it inherited from a resumed run. Never truncated. |
| `resume` | The completeness metadata of the excluded-row inventory (`rejected_row_ids_complete`, `rejected_row_ids_recorded`, `rejected_row_ids_total`) and the truncation state of the human-readable details (`rejections_detail_truncated`, `conflicts_detail_truncated`). A resumed run refuses a checkpoint whose `resume` block does not establish a complete inventory. |
| `readiness` | The readiness of the tenant **as Stage B computes it**: `total_rows`, `profile_rows`, `profile_typed_null_rows`, the three predicates (`is_empty`, `has_current_profile`, `requires_legacy_path`) and the resulting `retrieval_path` (`no_matches`, `index_not_ready`, `legacy_jsonb`, `sql_exact`). `null` when the readiness could not be read — the report then carries the failure in `error`. |
| `remaining_typed_null_rows` | **The authoritative number**: the typed-NULL rows of the tenant and the active profile, re-counted in the database *after* the last commit. |
| `outcome` | `dry_run`, `complete`, `bounded`, `incomplete` or `failed`. |
| `stop_reason` | Why the loop ended (`limit_reached`, `no_convertible_rows_remain`, `no_progress_rows_locked`, `transaction_error`, …). |
| `requested_scope_complete` | Whether the run finished its own scope without an error and without a stall. |
| `tenant_fully_converted` | Whether **Stage B would serve this tenant with the exact SQL path** — that is, `readiness.retrieval_path == "sql_exact"`. It is *not* `remaining_typed_null_rows == 0`: an empty tenant and a tenant whose embeddings all belong to another vector space have no typed-NULL row either, and neither of them is served by `sql_exact`. |

> `outcome` and `tenant_fully_converted` answer different questions.
> `outcome` describes the **run** ("did it do what it was asked to do?"),
> `tenant_fully_converted` describes the **tenant** ("which path serves it
> now?"). A run can complete successfully and leave the tenant on the
> legacy path.

### What the report never contains

* **No vector values.** The rejection entries carry the reason code, the
  dimension metadata and a *sanitised* detail. The detail of the two
  reasons whose text can embed stored content (`conversion_failed` — the
  database's error message can quote the rejected text — and
  `non_finite_component` — the text names the offending literal) is
  withheld and the entry is marked `"detail_redacted": true`. The IDs, the
  reason code and the dimensions are always present.
* **No credentials.** The database target is the redacted URL (the password
  is hidden by the application's own `redacted_database_url_sync`).
* **No alert payloads.** Only identifiers (`alert_embeddings_id`,
  `alert_id`), the profile identity and counts.

### Reason codes

The codes are the ones of the conversion service
(`backend/app/services/vector_backfill.py`); the tool does not invent its
own taxonomy.

| Reason | Meaning | Repair |
|---|---|---|
| `not_a_json_array` | The stored `vector` is not a JSON array. | Re-write the row's `vector`. |
| `empty_array` | The stored array is empty. | Re-write the row's `vector`. |
| `boolean_component` | A component is `true`/`false`. | Re-embed or re-write the row. |
| `non_numeric_component` | A component is a string or `null`. | Re-embed or re-write the row. |
| `non_finite_component` | A component is `NaN`/infinity. | Re-embed or re-write the row. |
| `float32_overflow` | A component is outside the float32 range the storage keeps. | Re-embed or re-write the row. |
| `dimension_mismatch` | The array length contradicts the dimension the stored profile declares. | Re-embed under the correct profile. |
| `unsupported_dimension` | The stored profile declares more dimensions than the storage can hold. | Configuration problem — resolve before retrying. |
| `unknown_profile_dimension` | The stored profile identity declares no usable dimension. | The row was written by something else; re-index it. |
| `conversion_failed` | The database refused the write. | Read the row, check the server log, retry. |
| `source_changed_concurrently` | The conditional update matched no row (reported as a **conflict**, not a rejection). | Nothing to do: the row is not the row the conversion was planned for. |

---

## 10. Final verification

### 10.1 The remaining count

The tool re-counts the typed-NULL rows of the tenant and the active profile
in the database after the last commit and writes it to
`remaining_typed_null_rows`. **Success is never inferred from the loop
having ended.** The loop can end because every remaining row was locked by
another transaction; only the re-count says whether the tenant is converted.

The same number can be checked by hand:

```sql
SELECT count(*) FILTER (WHERE model_name = :profile_id AND embedding_v IS NULL) AS typed_null_rows,
       count(*) FILTER (WHERE model_name = :profile_id)                   AS profile_rows
  FROM alert_embeddings
 WHERE tenant_id = :tenant_id;
```

`typed_null_rows = 0` means the tenant is fully converted.

### 10.2 `sql_exact` versus `legacy_jsonb`

Stage B decides the retrieval path from that same aggregate
(`backend/app/vector/exact.py`, `build_readiness_statement` +
`select_path`). The tool reads **the same statement** and applies **the
same decision function** — there is no second definition of "is this tenant
ready" that could drift from the one that actually serves the search.

The aggregate has three counts, and the decision uses all three:

| `total_rows` | `profile_rows` | `profile_typed_null_rows` | Readiness | Path |
|---:|---:|---:|---|---|
| `0` | `0` | `0` | `is_empty` | `no_matches` — the tenant holds nothing at all; there is nothing to match. |
| `> 0` | `0` | `0` | `not has_current_profile` | `index_not_ready` — the tenant's embeddings all belong to another vector space; they have to be re-indexed, not converted. |
| `> 0` | `> 0` | `> 0` | `requires_legacy_path` | `legacy_jsonb` — the complete legacy path serves the result. |
| `> 0` | `> 0` | `0` | fully converted | `sql_exact` — PostgreSQL ranks the tenant's typed vectors. |

The first two rows are the ones a count of typed-NULL rows cannot
distinguish from the last one: an empty tenant and a tenant whose
embeddings all belong to another profile have **no** typed-NULL row of the
active profile either. Their `profile_typed_null_rows` is `0`, but they
are not converted, and they are not served by `sql_exact`.

A tenant is **never** served by a mixture: while a single current-profile
row lacks its typed vector, the whole result is served by the legacy path.

The path that served a request is logged by the search route:

```
semantic_search_path path=sql_exact total_rows=1234 profile_rows=1234 typed_null_rows=0
```

The tool reports the same four counts and the same path in its `readiness`
block, so the operator's console and the search route cannot disagree.

### 10.3 The typed value really is the stored value

The typed column stores **float32** (`pgvector`'s `vector` type), while the
JSONB column stores the numbers as they were written (float64). The typed
value is therefore the float32 *rounding* of the stored value — the two
representations agree to the precision of the typed column, not bit for bit.
The comparison has to cast **both** sides to float32; a comparison against
float64 reports a mismatch for every converted row and is meaningless:

```sql
SELECT count(*) AS mismatched_rows
  FROM alert_embeddings
 WHERE tenant_id = :tenant_id
   AND model_name = :profile_id
   AND embedding_v IS NOT NULL
   AND (SELECT array_agg(x::real ORDER BY ord)
          FROM jsonb_array_elements(vector) WITH ORDINALITY AS t(x, ord))
       IS DISTINCT FROM embedding_v::real[];
```

`mismatched_rows = 0` means every converted row carries exactly the stored
numbers, to the precision the typed column keeps.

A second, cheaper check is that the dimension of the typed value is the
dimension the stored profile declares:

```sql
SELECT count(*) AS wrong_dimension_rows
  FROM alert_embeddings
 WHERE tenant_id = :tenant_id
   AND model_name = :profile_id
   AND embedding_v IS NOT NULL
   AND vector_dims(embedding_v) <> 768;   -- the dimension of the active profile
```

Use the dimension that the tool printed in its header, not a literal.

---

## 11. Interruption and recovery: the honest crash model

A database commit and a filesystem write **cannot be atomic with each
other**. There is no transaction that spans both, and pretending otherwise
would be the classic "checkpoint that lies". The model this tool implements
is therefore explicit:

| Crash point | What survives | What is lost | Recovery |
|---|---|---|---|
| **Before** the batch's DB commit | Nothing of that batch — the transaction rolls back, the rows keep `embedding_v IS NULL`. | The batch's work. | The next run selects the same rows again. Nothing has to be undone. |
| **After** the batch's DB commit, **before** the checkpoint write | The conversion — the rows are converted in the database. | The report's knowledge of that batch: its rejections and conflicts. | The next run selects only the rows that are **still** typed-NULL, so the converted rows are never re-examined. The rejections the lost batch found are re-discovered by a **full retry**. |
| **During** the checkpoint write | The previous checkpoint. The write is atomic (temp file + `fsync` + `os.replace`), so the file on disk is either the old document or the new one — never a partial one. | Nothing. | Continue from the last checkpoint. |

### The rules that follow from it

1. **The database is the source of truth.** "Is this row converted?" is
   answered by `embedding_v IS NULL`, not by the report. The report is an
   **observational checkpoint** — a record of what the operator saw, not the
   state of the world.
2. **The report is written after every batch**, not only at the end, so a
   crash leaves the newest checkpoint on disk. The final write adds the
   authoritative remaining count and the outcome.
3. **Reruns are safe and idempotent.** A converted row is never selected
   again (the selection is `embedding_v IS NULL`), and the write is
   conditional (`embedding_v IS NULL AND model_name = … AND vector = …`),
   so a row somebody else wrote in the meantime is reported as a conflict
   and never overwritten.
4. **A full retry recovers what a lost report missed.** Because
   `--full-retry` examines every typed-NULL row again, the malformed rows
   whose rejection was lost with the report are found again — and converted
   if the stored data was repaired in the meantime.
5. **A checkpoint that cannot be trusted is refused, not used.** A resume
   whose excluded-row inventory is truncated, missing or inconsistent is
   refused before anything is written — see
   [§7](#the-excluded-row-inventory-must-be-complete). The alternative —
   silently inheriting a partial exclusion set — would re-examine rows the
   operator was told had been rejected, and that is exactly the kind of
   "checkpoint that lies" this model refuses. The recovery is a full
   retry.

---

## 12. Locking, transactions, monitoring and why this is not a migration

### 12.1 The transaction discipline

* **One session and one transaction per batch.** The session is committed
  promptly and closed before the next batch opens. A run never holds two
  sessions open at the same time.
* The conversion service never commits — the transaction belongs to the
  caller. The tool is that caller, and it commits the batch.
* A batch that fails unexpectedly is **rolled back and the run stops**. The
  rows of that batch keep `embedding_v IS NULL` and are selected again by
  the next run. The tool does not retry a failing batch in a loop.

### 12.2 What `SKIP LOCKED` does — and what it does not

The selection uses `FOR UPDATE SKIP LOCKED`:

* two concurrent runs never select the same row;
* the backfill never *waits* for a row that another session holds locked —
  it skips it and a later run processes it.

**`SKIP LOCKED` is not a complete no-contention guarantee.** It only
protects the *reader* against a locked row:

* a writer that arrives **after** the backfill locked a row **waits** for
  the backfill's transaction to end. The row is locked; the writer cannot
  proceed until the batch commits or rolls back. The final state is still
  correct (the writer's newer embedding wins, in both representations), but
  it is *delayed*.
* a lock that is not released delays the other side; it does not corrupt
  anything.
* `SKIP LOCKED` also takes a table-level lock, and it does not give a
  strict order: the rows it returns are simply the ones that were free.

That is why the transactions are short and why the tool stops when a batch
makes no progress: a run that cannot get a row must not spin.

### 12.3 Monitoring during a run

| Signal | Where | What it means |
|---|---|---|
| Batch duration | the report (`batches[].duration_seconds`) | A batch that gets slower holds its locks longer and delays concurrent writers. |
| Rows converted per batch | the report | Zero for a whole batch means the stored vectors of that batch are unusable. |
| `no_progress_rows_locked` | `stop_reason` | Every remaining row was locked by another transaction. Wait for the other writer to finish and run again. |
| `remaining_typed_null_rows` | the report | The authoritative "not converted yet" number. |
| `pg_locks` / `pg_stat_activity` | the database | The backfill holds `FOR UPDATE` row locks for the duration of a batch and nothing longer. |
| Autovacuum | the database | The conversion updates rows, which creates dead tuples. A long-running transaction elsewhere holds back the cleanup. |

### 12.4 Why this must not run as a migration or as an API request

* **A migration** runs inside a schema change: it holds the schema's locks,
  it has no operator to confirm a tenant UUID, it cannot be bounded by a
  canary, it cannot be resumed from a report and it fails the deployment
  when it fails. The conversion is a **data migration of existing rows**,
  and it is deliberately an operator step. The Alembic chain that added the
  column (`d4e7b1a92c58`) is additive and touches no rows — that part
  belongs in a migration, and it is already there.
* **An API request** has a request-scoped timeout, no durable report, no
  operator in the loop and a transaction that is closed by the framework
  when the response is written. A long conversion under a request timeout
  would be killed mid-batch; the rows of that batch would roll back (which
  is safe) but the operator would learn nothing.

---

## 13. Production readiness statement

**This change does not establish production readiness.**

What was done: an operator tool, a report format, a runbook and
database-backed tests were implemented and executed against a **disposable**
PostgreSQL. The tool is not wired into any deployment process: it is not
scheduled, not triggered by the API and not part of any migration.

What has **not** been done:

* No production, staging or persistent database was converted. The rollout
  is still to be performed, tenant by tenant, by an operator.
* No load test at production row counts, no measurement of the lock
  pressure the conversion puts on the live writers, and no evidence about
  the runtime of a whole-tenant run.
* No monitoring, alerting or dashboard for the conversion itself.
* The retrieval path (`sql_exact`) has not been validated against
  production data through this tool.
* The repository as a whole is explicitly **not production-ready** (see the
  project README: no TLS, no secrets management, no scaling, no hardened
  deployment documentation).

The tool is therefore **staged for an operator rollout**, not a finished
production procedure. The first tenant of a real rollout must still be a
canary, and the canary's report must be read before the next tenant is
converted.

---

## 14. Design review — what was challenged, and what was rejected

This section records the adversarial review of the report/checkpoint design
that was carried out **before** the implementation. The questions were
asked in the worst order on purpose: "what does this design get wrong?"

### 14.1 The atomically-impossible pair

> A database commit and a file write cannot happen atomically. What does the
> tool claim, and what is true?

**Rejected — a two-phase commit between PostgreSQL and the filesystem.**
There is no such protocol here, and inventing one would produce a report
that claims more than it can guarantee.

**Rejected — writing the report *before* the commit.** The report would then
describe conversions that may still roll back. That is worse than the
opposite: the operator would read "converted" for rows that are not
converted.

**Rejected — writing the report *inside* the database transaction.** A file
write is not a transactional resource. The commit of the transaction and the
`os.replace` of the file are two independent events, and there is no order
of them that makes both atomic. Pretending otherwise is the failure mode
this section exists to prevent.

**Accepted — the report is an *observational checkpoint*, and the database is
the source of truth.** "Is this row converted?" is answered by
`embedding_v IS NULL`. The report records what the operator *saw*; it never
decides what the database holds. The crash model of
[§11](#11-interruption-and-recovery-the-honest-crash-model) is stated in
those terms, and the tool's exit code is derived from a **re-count in the
database**, not from the report.

### 14.2 The rejected alternative: persist the rejections in the database

> The rejections are the one thing the database cannot tell us. Should they
> be stored?

**Rejected for this stage — a new table or column would be needed.** The
task forbids a migration or a durable job table unless the evidence proves
the file checkpoint insufficient. The evidence says it is sufficient:

* a rejection is **re-derivable at any time**: the row keeps
  `embedding_v IS NULL` and its original source, so any later run can look
  at it again (this is exactly what `--full-retry` does);
* the exclusion set is what makes a malformed row cheap, and the tool keeps
  it **in memory for the whole run** and **in the report for the next run**;
* the cost of not persisting it is that a *resumed* run re-examines the
  previously rejected rows once more. That is a small, bounded cost — and
  it is the price of not changing the schema.

A schema change was therefore **not** made. If the evidence of a real
rollout contradicts this (for example: a tenant with millions of malformed
rows whose resume repeatedly re-examines them), the escalation is a
**migration that adds a rejection table**, not a silent change of the
tool's behaviour.

### 14.3 The rejected alternative: the report as the checkpoint of "what was converted"

**Rejected.** The database already knows which rows are converted
(`embedding_v IS NULL`). A second copy in the file could drift from it — and
a drift between "the report says converted" and "the row is converted" is
the failure the report format is supposed to prevent. The report therefore
carries **no** list of converted rows; it carries counts, and the
authoritative remaining count.

### 14.4 The rejected alternative: one transaction for the whole run

**Rejected.** One long transaction would hold the row locks of every row it
converted for the whole run. Every concurrent dual-write of those rows would
wait — `SKIP LOCKED` does not help there, it only protects the reader.
A long transaction also holds back autovacuum and keeps dead tuples alive.
The tool commits each batch and closes the session before the next one is
opened.

### 14.5 The rejected alternative: "the loop ended, so it worked"

**Rejected.** The loop can end for three very different reasons: the data is
converted, everything that is left is locked by another transaction, or the
operator's limit was reached. Only a **re-count in the database** tells them
apart, so the tool re-counts the typed-NULL rows of the tenant and the
active profile after the last commit and derives its exit code from that
number. A run that ended with locked rows exits `1` and says
`no_progress_rows_locked`.

### 14.6 The rejected alternative: a soft exit code for a canary

**Considered — exit `0` whenever the run did what it was asked, and let the
report describe the tenant.** *Accepted*, with the report fields
`requested_scope_complete` and `tenant_fully_converted` making the
difference explicit, and the console printing the tenant state in plain
words ("tenant fully converted: NO (… typed-NULL rows remain)"). A canary
that exits `0` has run cleanly; it has **not** converted the tenant, and
the report says so.

### 14.7 The rejected alternative: a "pending" or "failed" marker per row

**Rejected.** A status column would be a second source of truth for the
same fact, and it would need a migration. The conversion is expressed
entirely by `embedding_v IS NULL`, and the conflicts are reported in the
file. The consequence is accepted: a row somebody else changed is left
exactly as the other writer left it, which is the correct outcome.

### 14.8 The rejected alternative: retrying a failing batch

**Rejected.** A batch that fails unexpectedly is rolled back and the run
**stops** with a non-zero exit code. An automatic retry loop hides a
persistent problem (a broken constraint, a connection limit, a corrupted
value) behind a process that appears to make progress. The rows of the
failed batch are still typed-NULL, so the next run picks them up.

---

## 15. What was executed, and what was not

### 15.1 The environment

| Item | Value |
|---|---|
| Python | 3.11.2 |
| PostgreSQL | **16.2** (disposable, `pgserver` bundle, listening on `127.0.0.1:55432`) |
| pgvector | **0.6.2** (`SELECT extversion FROM pg_extension WHERE extname='vector'`) |
| Schema | migrated to Alembic head `d4e7b1a92c58` before every database-backed suite |
| Integration base | `f9a8d561e9cec58e8cda5ae4ab87d577bf1bdc9e` |
| The commit the evidence below belongs to | `e53ba1f0d03d3c988a278fa65df11bd7e81b0aec` — *"fix: harden typed-vector backfill readiness and resume"* |
| Production / staging / persistent database | **never contacted** — every command below points at the disposable instance |

Every number in this section was produced by the commands below, on the
disposable instance, against that commit — the tree that carries the
corrections. The commit that names it is a documentation-only follow-up.

### 15.2 The database-backed suites

Each command ran with `TEST_DATABASE_URL` and `DATABASE_URL` pointing at the
disposable instance, after the public schema had been dropped, recreated
and migrated to head. The exit code is the exit code of `pytest` itself.

| Command (`cd backend && …`) | Exit | Result |
|---|---:|---|
| `pytest -q tests/test_typed_vector_backfill_runner_db.py -rs` | 0 | **55 passed, 0 skipped** |
| `pytest -q tests/test_typed_vector_storage_db.py -rs` (Stage A) | 0 | **46 passed, 0 skipped** — the gate's expected count is unchanged |
| `pytest -q tests/test_semantic_search_exact_db.py -rs` (Stage B) | 0 | **30 passed, 0 skipped** |
| `pytest -q tests/test_embedding_reindex_db.py -rs` | 0 | **10 passed, 0 skipped** |
| `pytest -q tests/test_security_p0_db.py -rs` | 0 | **26 passed, 0 skipped** |
| `pytest -q tests/test_alert_workflow_db.py tests/test_alert_workflow_concurrency.py -rs` | 0 | **39 passed, 0 skipped** |
| `pytest -q tests/test_worker_db_config.py tests/test_worker_db_session_lifecycle.py -rs` | 0 | **22 passed, 0 skipped** |
| `pytest -q tests/test_tenant_search_isolation.py -rs` | 0 | **7 passed, 0 skipped** |
| `pytest -q tests/test_enrichment_recovery.py tests/test_enrichment_migration.py tests/test_model_migration_parity.py -rs` — with `ENRICHMENT_MIGRATION_TEST_SERVER_URL` **unset** | 0 | **54 passed, 5 skipped, 0 failed** |
| the same command with `ENRICHMENT_MIGRATION_TEST_SERVER_URL` **set** (the configuration of the CI step) | 0 | **59 passed, 0 skipped, 0 failed** |

The enrichment suite has **two** configurations, and the numbers must not be
mixed: the five migration-parity tests are *skipped* when
`ENRICHMENT_MIGRATION_TEST_SERVER_URL` is unset, so the same suite is
"54 passed, 5 skipped" there and "59 passed" when the URL is set. The CI
step sets the URL. An earlier version of this section reported "59 passed"
together with "5 skipped" — two different environments in one line.

### 15.3 The general backend suite (no database URL)

| Command | Exit | Result |
|---|---:|---|
| `cd backend && pytest -q` with `DATABASE_URL`, `TEST_DATABASE_URL` and `TEST_DATABASE_URL_ASYNC` **unset** | 0 | **377 passed, 304 skipped, 0 failed** |

This is the configuration the CI "Backend tests" step uses
(`cd backend && pytest -q`, `APP_ENV=test`, no database URL). Every
database-backed suite of this repository is **skipped** in it — a skip is
reported as a skip, never as a pass — which is exactly why the database
suites have their own fail-closed CI gates.

### 15.4 The 283-versus-285 discrepancy, resolved

Two documents of the first Stage C pass disagreed about the general
suite's skip count: the implementation report said `377 passed, 285
skipped`, and §15 of the runbook said `377 passed, 283 skipped`.

The original test log was not preserved, so the discrepancy was resolved by
**reproducing both numbers** instead of choosing one by intuition. Both
were reproduced exactly, and the difference is fully explained:

| Stage C module | General suite (no database URL) | Where the number appears |
|---|---|---|
| 34 collected tests | `377 passed, 283 skipped` | the runbook's §15 |
| 36 collected tests | `377 passed, 285 skipped` | the implementation report |

The reproduction (each row is the general suite run against a tree with
that Stage C module):

```
$ git archive 7098ccb | tar -x -C /tmp/discrepancy     # the committed Stage C tree
$ pytest -q tests/test_typed_vector_backfill_runner_db.py --collect-only
36 tests collected
$ cd backend && pytest -q            # no DATABASE_URL / TEST_DATABASE_URL
377 passed, 285 skipped, 3 warnings in 8.01s

$ # the same tree with the two tests that were added last removed
$ pytest -q tests/test_typed_vector_backfill_runner_db.py --collect-only
34 tests collected
$ cd backend && pytest -q            # no DATABASE_URL / TEST_DATABASE_URL
377 passed, 283 skipped, 3 warnings in 6.84s
```

**Why the two numbers existed.** The runbook's `283` was measured while the
Stage C module still collected **34** tests; the implementation report's
`285` was measured after the last two Stage C tests had been added, when
the module collected **36**. The `passed` count was `377` in both cases —
the Stage C module is entirely *skipped* without a database URL, so it can
only move the *skipped* count. The runbook was simply not updated after
those two tests were added; **neither number was wrong**, they described
two different states of the tree.

The correction pass added 19 further Stage C tests (36 → 55), so the
general suite's skip count is now **304** — the same mechanism, the same
configuration, the same command, and the `passed` count is still exactly
**377**.

### 15.5 The CI gate of this tool

The Stage C gate is fail-closed and requires an **exact** count, derived
from the actual collection (`55`), not a lower bound:

```
collected=55, passed=55, skipped=0, failed=0, xfailed=0, xpassed=0, deselected=0
```

The gate was exercised against every failure mode and rejected each one:
a missing test, a deleted test, an unexpected skip, a failure, an error,
an xfail, an xpass, a deselection, a wrong expected count and a collection
error. The Stage A gate (exactly 46) and the Stage B gate are unchanged.

### 15.6 The OpenAPI contract

```
$ python scripts/export_openapi.py --check
OK: /home/user/socopilot/openapi.json matches the generated OpenAPI document.
$ python scripts/export_openapi.py --output /tmp/openapi-first.json
Generated /tmp/openapi-first.json (74360 bytes, UTF-8).
$ python scripts/export_openapi.py --output /tmp/openapi-second.json
Generated /tmp/openapi-second.json (74360 bytes, UTF-8).
$ cmp /tmp/openapi-first.json /tmp/openapi-second.json
(the two exports are identical)
```

### 15.7 The command itself, by hand

Against the disposable database, with one tenant holding three convertible
rows and one malformed row:

| Step | Command | Exit | Observed |
|---|---|---:|---|
| dry run | `--tenant <uuid>` | 0 | `readiness (Stage B): legacy_jsonb (total rows 4, active-profile rows 4, active-profile typed-NULL 4)`; nothing written |
| bounded apply | `--apply --confirm-tenant <uuid> --batch-size 2 --report …` | 1 | 3 converted, 1 rejected, 1 typed-NULL row left; `readiness: legacy_jsonb` |
| valid resume | `--apply … --resume-from <report> --report …` | 1 | 0 rows examined — the rejected row is excluded |
| truncated resume | `--apply … --resume-from <truncated report> --report …` | **2** | refused; nothing written; **no report written** |
| full retry | `--apply … --full-retry --report …` | 1 | 1 row examined again — the rejected row is not excluded |
| apply without a report | `--apply --confirm-tenant <uuid>` | **2** | refused before a database session is opened |

**Not** executed: the tool has **not** been run against production, staging
or any persistent user database, and no real tenant has been converted. The
procedure in [§4](#4-dry-run-writes-nothing) – [§8](#8-full-retry-re-examine-prior-rejections)
has been exercised only against the disposable database of the test suite.

### 15.8 The remaining operational limitations

* **The conversion has not been run against production data.** Everything
  above was executed against a disposable PostgreSQL 16.2 with pgvector
  0.6.2 on one tenant per test.
* **No measurement at production row counts.** The lock pressure a
  whole-tenant run puts on the live writers, and the runtime of such a
  run, are unknown; the [canary](#5-canary-bounded-apply) is the
  instrument for that.
* **The `sql_exact` path has not been validated against production data
  through this tool.**
* **The report grows with the number of rejected rows.** The excluded-row
  inventory is never truncated, so a tenant with *n* rejected rows produces
  a report of roughly 37 · *n* bytes. The human-readable details stay
  capped at `--max-report-entries`.
* **The resume inventory is only as good as the report on disk.** A
  checkpoint whose file was edited, truncated or produced by a different
  tool is refused rather than used — the refusal is the intended
  behaviour, not a defect, but it means the operator has to fall back to
  `--full-retry`.
* **No ANN index.** The typed column carries no index; the conversion
  changes the *storage* of the vectors, not the *plan* of the search.
