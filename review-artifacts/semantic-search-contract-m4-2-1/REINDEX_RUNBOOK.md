# Re-index runbook — M4.2.1, existing alerts under a new embedding profile

**Status of this document.** This is the staged procedure for an
operational rollout. **No production data was re-indexed by this
change.** The only runs that were executed are the disposable ones in
the Arena sandbox against a throwaway PostgreSQL with an injected
embedding function (see `EVIDENCE.md`, §6).

---

## 1. Why a re-index is needed

The identity of a vector space is part of the vector: provider, exact
model tag, dimensions, preprocessing policy. When any of them changes,
the stored vectors of every tenant belong to a *different* space and
cannot be compared with a query of the new space.

The application refuses to do the wrong thing: the search endpoint
scores only the vectors whose stored profile identity equals the active
one. A tenant whose vectors were written by another profile therefore
receives **`409 index_not_ready`** — an explicit, visible state — instead
of an arbitrary ranking over incomparable vectors.

At the parent, the stored `alert_embeddings.model_name` held the bare
tag (`nomic-embed-text`); the active profile identity is

```
ollama:nomic-embed-text:v1.5:768:nomic-task-prefix-v1:8000
```

Every pre-existing row is therefore classified as *legacy* by the strict
comparison, and every tenant needs a re-index before its semantic
search works again. The rows are **not** deleted and **not** migrated:
they stay readable until they are replaced.

---

## 2. Properties of the procedure

| Requirement | How it is met |
|---|---|
| idempotent | the target is the existing `alert_embeddings` row (one row per alert, unique on `alert_id`); a run overwrites the same row, it never inserts a second row for an alert |
| resumable | the plan selects the alerts whose stored profile is **not** the active one; an interrupted run continues with the remaining alerts |
| tenant-scoped | every read and every write carries the tenant of the alert; `--tenant` limits a run to one tenant |
| bounded | the work is processed in batches (`--batch-size`, default 100) |
| no duplicate logical rows | the upsert targets the unique `(alert_id)` row |
| per-alert failure visibility | a provider failure fails exactly one alert; the alert keeps its previous vector and is retried by the next run; the command reports `planned/embedded/failed` per batch and exits `1` when something failed |
| previous vectors preserved until the replacement is committed | the replacement is written and committed per alert; a failed embedding writes nothing at all |
| dry run / estimate | `--dry-run` prints the number of alerts that would be re-embedded and writes nothing |
| progress reporting | per-batch `planned/embedded/failed` lines |
| not inside an API request | the re-index is a command, never a request handler |
| not inside a migration | no Alembic revision touches the vectors |
| no destructive cleanup | nothing is deleted; legacy rows are replaced only when their replacement is committed |

Implementation: `backend/app/services/reindex.py` (the plan and the
batch), `backend/scripts/reindex_embeddings.py` (the command),
`backend/tests/test_embedding_reindex_db.py` (the database-backed tests:
plan, tenant scoping, idempotence, preserved previous vector on
failure, estimate).

---

## 3. Preconditions

1. the deployment runs the new code (the profile identity and the
   comparison are part of it);
2. the embedding model is present in the local Ollama store — the exact
   tag of the active profile:

   ```
   docker compose -f docker/docker-compose.yml exec ollama ollama list
   ```

   The Compose stack pulls it (`ollama-pull`), so a fresh deployment has
   it. If the tag is missing, the pull must be run before the re-index;
3. `EMBEDDING_DIMENSIONS` matches the model (768 for
   `nomic-embed-text:v1.5`);
4. the database is reachable and the schema is at head
   (`python -m alembic current`).

**Check the active profile first.** The command prints it:

```
$ cd backend && python scripts/reindex_embeddings.py --dry-run
active embedding profile : ollama:nomic-embed-text:v1.5:768:nomic-task-prefix-v1:8000
provider / model          : ollama / nomic-embed-text:v1.5
dimensions / preprocessing: 768 / nomic-task-prefix-v1
alerts to re-embed        : 1234
dry run: nothing was written
```

---

## 4. Staged rollout

### Stage 0 — deploy the contract

Deploy the new code with the new profile. Semantic search answers
`409 index_not_ready` for the tenants whose vectors are still legacy.
That is the intended, visible behaviour: an explicit failure instead of
a wrong ranking. No alert is lost, no vector is deleted.

### Stage 1 — canary

Re-embed one tenant first:

```
cd backend
python scripts/reindex_embeddings.py --tenant <tenant-uuid> --batch-size 50
```

Verify:

* the command reports `failed=0`;
* a semantic search for that tenant now returns `200` with `status=ok`
  instead of `409 index_not_ready`;
* the ranking of a few known alerts is sane (the alert titles and the
  order, not a model-quality claim).

### Stage 2 — the remaining tenants

```
cd backend
python scripts/reindex_embeddings.py --batch-size 100
```

The command is resumable: run it again until the estimate is zero.

```
python scripts/reindex_embeddings.py --dry-run     # -> alerts to re-embed: 0
```

Repeat the command until it reports nothing to do. A run that fails
because the provider was unavailable can simply be repeated: the failed
alerts were not modified.

### Stage 3 — verification

```
python scripts/reindex_embeddings.py --dry-run
curl -s -X POST "$API/api/v1/search/semantic" \
     -H "Authorization: Bearer $TOKEN" \
     -H "Content-Type: application/json" \
     -d '{"query":"encoded powershell","limit":5}'
```

Expected: `200` with `"status":"ok"` (or `"no_matches"` for a tenant
without a comparable vector) — and never `409 index_not_ready` for a
tenant whose re-index has finished.

---

## 5. Rollback

| Situation | Action |
|---|---|
| the re-index was not started or was aborted | nothing to undo: the legacy rows are untouched, the search answers `409 index_not_ready` |
| the re-index was partially executed | the rows that were replaced hold vectors of the *new* profile, the others still hold the legacy ones. The search only scores the new ones — the mixed state is safe, but the tenant is partially indexed. Finish the run (it is resumable) or roll the configuration back and re-index again with the previous profile |
| the new profile is wrong | set `OLLAMA_EMBED_MODEL` back to the previous tag **and** re-index again with it. The re-index replaces the vectors of the new profile with vectors of the old one. The previous model must still be present in the local Ollama store (`ollama pull <previous-tag>`) |
| the provider misbehaves (wrong dimensions, malformed answers) | the adapter rejects the answer; the re-index fails that alert, keeps the previous vector and exits `1`. No vector of an unknown space can enter the index |

**Limitation, stated explicitly.** `alert_embeddings` holds **one** vector
per alert (unique constraint on `alert_id`), so a vector is replaced in
place: the previous vector of that alert is gone once the replacement is
committed. Keeping both would require a schema change (a second vector
column or a versioned row), which is out of scope for M4.2.1. The
rollback therefore means *re-embedding again with the previous profile*,
which requires the previous model to still be available locally.

---

## 6. What was **not** done

* No production database was touched and no production vector was
  rewritten. The sandbox has no production data and no Ollama instance.
* No legacy vector was deleted.
* No bulk re-embedding runs inside a migration or an API request.
* No automatic cleanup of the legacy rows is part of this change. If a
  retention step is wanted later, it needs its own explicit plan (and
  the rows are the fallback for the rollback above).
