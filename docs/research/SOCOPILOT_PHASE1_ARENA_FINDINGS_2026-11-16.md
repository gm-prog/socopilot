# Arena Phase 1 findings — saved working snapshot

> **Status:** Working research snapshot, not the final Phase 1 closure artifact.
>
> **Repository evidence pin:** `gm-prog/socopilot@ebbe25b1eb8f8b2648921cb6d5c19f4630ac89fd`.
>
> **Purpose:** Preserve the full preceding Arena findings for the next Arena session. Read this artifact before acting on the companion final bounded correction prompt supplied by the maintainer.
>
> **Important:** This snapshot contains known document-level defects that the companion prompt explicitly instructs Arena to fix: the incomplete NFR register (only NFR-001–010 currently appear), the D.5 withdrawn numeral, and the FR-040 table interruption/duplicate. Do not treat the snapshot's self-audit as proof those defects have already been corrected. The companion prompt takes precedence and is intended to close only those bounded issues.
>
> The original Arena output below is preserved as received; this wrapper adds handoff context but does not silently rewrite its findings.

---

## Original Arena output

Verifying each newly cited source range before writing, then applying the bounded corrections.The `/tmp` extraction evaporated again, and those two commands fell back to the local checkout — **not the pin**. Re-extracting and re-running every read against the pinned archive.All cited ranges verified at the pin. One process disclosure before the package: two reads in this turn initially executed against the **local checkout** because the `/tmp` extraction had been discarded; that extraction was rebuilt from `codeload` at the pinned SHA and **every** read was re-run against it. All values in this package come from the pin; the two transient reads returned identical content.

---

# SOCoPilot — Final Phase 1 Reconciliation Patch (complete corrected package)

**Evidence SHA:** `ebbe25b1eb8f8b2648921cb6d5c19f4630ac89fd` — re-extracted this pass from `codeload`; 369 files; **no `.git`** (source archive, not a clone).
**E3 = none. E5 = none.** No tests, migrations, startup, Compose, containers, database, Redis, Celery or provider operations. No repository writes, commits, branches, PRs or comments.

---

# A. Cumulative correction log

> **A.1–A.4 (stages 1–4) — retained from the prior package, statuses unchanged.**
> Stage 1 established the pin, archive-without-`.git`, CI run `437613435`¹ identity and first capability readings (**partly superseded**). Stage 2 made the taxonomy exclusive and separated `/ops` from fixture `/alerts` and mock `/console` (**partly superseded**). Stage 3 reconciled DEC arithmetic and FR statuses (**partly superseded**). Stage 4 restored capability identity and H completeness (**partly superseded by A.5**).
> ¹ *Correction of a transcription artefact:* the CI run is **`43737361435`**, as used in B.3.
>
> **A.5 Stage 5 — retained.** A-22 stable `CAP-###` identity restored; A-23 WebSocket module corrected to `api/ws/alerts.py` + `main.py`; A-24 detailed FR register restored; A-25 NFR register restored; A-26 cross-reference scheme changed to ID + top-level section; A-27 CAP-013/FR-015 narrowed; A-28 count units separated; A-29 backend count recomputed to 19.
>
> **A.6 Stage 6 — this patch. Prior statements withdrawn or corrected:**
>
> - **A-31 — CAP-012/CAP-013 boundary restored (corrects A.5).** Stage 5 left **correlation** without a home in the CAP evidence; the stable register assigns it to **CAP-013**, whose subject includes *correlation*. Correlation is **not** moved into CAP-012. CAP-012 remains normalisation, IOC extraction and persistence. Evidence added from `backend/app/correlation/engine.py:47-72` (tenant-scoped time-window evaluation and rule invocation) and `:86-133` (correlated-alert construction, fingerprint/time-bucket suppression, persistence) plus the three rule families at `:133-…`. Marked explicitly **rule-based and limited** — three hard-coded rule families, a fixed 5-minute window, a 500-row scan cap; **not** a general-purpose correlation platform. Primary status unchanged.
> - **A-32 — raw-event replay separated from CAP-016 (corrects A.5).** Stage 5 had recorded replay as a *sub-fact of CAP-016* and had placed "replay erases the prior attempt" inside CAP-016's caveat. **Withdrawn.** CAP-016 is enrichment dispatch, retry, durable outbox and recovery only. Replay is now a **cross-cutting implementation observation** with no stable CAP ID: `api/v1/replay.py:16-34` and `replay/service.py:15-41`. It resets a raw event's processing state (status `received`, `error_message` and `processed_at` cleared), commits, then dispatches through the **ingest pipeline** (`dispatch_ingest_pipeline`) — not enrichment dispatch.
> - **A-33 — CAP-016 evidence strengthened.** Stage 5 cited the dispatcher docstring and the enrichment model. Added the worker: `workers/tasks/enrichment.py:185-215` (backoff + durable retry intent inside the caller's fenced transaction), `:295-345` (claim-token-fenced outcome write), `:375-425` (retry path; database is source of truth, `task.retry` is a fast path only), `:485-515` (deliberate no-`reject_on_worker_lost` policy; database-backed recovery via the reconciliation sweep). **No claim of live broker delivery or executed recovery.**
> - **A-34 — route, component and integration-group counts separated (corrects A.5).** Stage 5 said "seven routes". Corrected: **8 URL route patterns**, **7 distinct page components** (`/alerts` and `/alerts-retro` share the `Alerts` page component), and **7 frontend integration groups** IG1–IG7. Stage 5's "seven mounted API paths" is **withdrawn**: a group may contain several HTTP endpoints or several authentication methods, so groups ≠ endpoints.
> - **A-35 — workflow-completion metric replaced (corrects A.5).** Stage 5's "4 capability-specific workflows complete" is **withdrawn** as too broad: a mounted interaction is not proof that a product capability is complete. Replaced by **"mounted user-facing interaction/subflow evidence"**, with per-row qualifications, and **no aggregate completeness claim**. The end-to-end queue→decision assessment stays **0 of 1**.
> - **A-36 — CAP-023 Dashboard evidence corrected (corrects A.5).** Stage 5 claimed the Dashboard fetches system information but does not render it. **That was wrong.** `Dashboard.tsx` renders health status and version in *Platform Status* and renders the fetched system information as JSON in the *Configuration* panel (`JSON.stringify(info, null, 2)`). The four KPI cards remain static `"—"` placeholders and are **not** live metrics. CAP-023 evidence and caveat corrected; primary status unchanged.
> - **A-37 — CAP-017 embedding claim made precise.** Stage 5 said the embedding "model mismatch … ranks without a consistent model". Sharpened to what the sources show: query path uses SentenceTransformer `all-MiniLM-L6-v2`; writer path uses the configured Ollama embed model; the stored row records `model_name`; **the search path demonstrates no model-space compatibility check** between writer and query vectors; `_cosine_similarity` returns `0.0` for unequal vector lengths. **No claim of observed dimensions, all-zero scores or reproduced runtime failure.**
> - **A-38 — FR-to-DEC traceability repaired.** Every FR→DEC association is now labelled **reconstructed/proposed**, never historical. Three known mismatches corrected: **FR-015** no longer maps to DEC-013 (no recovered direct linkage); **FR-003** no longer maps to DEC-010/DEC-024 (no recovered direct linkage; DEC-005 appears only as a proposed association for the raw-payload sub-question); **FR-037** no longer maps to DEC-005 (DEC-030 shown only as a tentative candidate). Remaining links reviewed and re-graded.
> - **A-39 — citations added** for CAP-014 (`severity.py:133-180`, `v2_persist.py:86-101`), CAP-020 (`cases/repository.py:19-49`), CAP-022 (`realtime/alerts.py:72-110`, `:131-166`, `:177-265`, `workers/tasks/ingest.py:52-110`), CAP-022 wiring (`useAlertsStream.ts:174-190`, `api/ws/alerts.py:66` + `:66-90`, `main.py:180-181`).
> - **A-40 — CAP-026 claim narrowed.** The absence of a committed `docker/.env` in the snapshot **does not establish that the stack cannot run**. CAP-026 now states only what the manifests and env references show.
> - **A-41 — process disclosure.** During this pass two reads initially executed against the local checkout because the `/tmp` extraction had been discarded; the extraction was rebuilt from `codeload` at the pinned SHA and all reads re-run against it. Content matched; **all values here come from the pin**.
>
> **A.7 Unchanged.** No primary status was altered: **7 / 0 / 11 / 1 / 6 / 1 = 26**. No capability renumbered, merged, split or deleted.

---

# B. Baseline and evidence snapshot

> **B.1 Baseline.** Pin `ebbe25b1eb8f8b2648921cb6d5c19f4630ac89fd`, merge commit "Merge pull request #12 … openapi-ci-20261115", 2026-11-15T16:46:31Z. Archive: **369 files, no `.git`** — it evidences file content only, never commit history. `main` @ `000ae7b8` and the local checkout are **never** used as evidence.
>
> **B.2 Evidence levels.** **E1** static read · **E2** test file exists · **E3** executed (**none**) · **E4** CI run/job/step · **E5** runtime (**none**). No statement in this package is E3 or E5. Static inspection never establishes runtime behaviour.
>
> **B.3 CI — run `43737361435` at the pin.** Arena observed **step conclusions and durations**; per-test counts are **reviewer-supplied**.
>
> | Job / step | Conclusion | Duration | Count source |
> |---|---|---|---|
> | backend `pytest -q` | success | 16 s | reviewer: 207 passed / 93 skipped / 4 warnings |
> | OpenAPI freshness + determinism | success | 21 s | n/a |
> | Worker DB session tests | success | 8 s | reviewer: 22 / 2 |
> | Enrichment recovery + migration + parity | success | 35 s | reviewer: 51 / 3 |
> | REAL broker integration (`continue-on-error: true`) | success | 47 s | reviewer: 8 / 1 — **informational, not a gate** |
> | frontend `npm run test` | success | 10 s | reviewer-supplied |
>
> **B.4 Tests that did not run.** `test_e2e_ingest_pipeline.py` is guarded on `RUN_E2E=1` plus a database URL; the general step's env supplies only `APP_ENV: test` (`ci.yml:86-88`). `test_core_ingest_status.py` is guarded (`:21-26`) and is not evidenced in that step's conclusion. Neither is claimed as exercised. Per-step job logs were unreachable (blob host blocked, two attempts) — **not retried further**.

---

# C. Executive findings

> **C.1 What the code is, narrowly.** A FastAPI backend plus a Vite/React frontend. The backend accepts SOC events over HTTP, normalises them in a worker, applies rule-based correlation over recent raw events, persists normalised alerts with a deduplication fingerprint and severity score, extracts and stores indicators, dispatches enrichment through a transactional-outbox dispatcher with claim-token fencing, and serves alert list/detail, a websocket alert stream, case records, semantic search, a Copilot endpoint, replay, and health/readiness/system probes.
>
> **C.2 The workflow actually reachable.** On `/ops`, an authenticated user receives an API-backed summary list — an initial page from `GET /api/v1/alerts` (`useAlertsStream.ts:141`) then frames from the **root** `/ws/alerts` (`:178`) — capped at 100 items (`OperationalDashboard.tsx:99-105`), filtered client-side (`filterFeed:72-90`), rendered with type, origin, message, severity-derived status, duplicate count and time (`:400-428`, `:480`). Selecting a row renders summary fields in `IncidentConsole`. **Ends at feed view, filter, selection.** No mounted surface calls detail, enrichment retrieval, IOC lookup, replay, cases or any mutation route.
>
> **C.3 Target workflow implied by the recovered subjects.** Queue → filter → select → detail with safely-scoped raw-event data → disposition under a stated policy → assignment → appended comment → attributable audit → per-alert history. **No step after selection is reachable.**
>
> **C.4 Authentication, tenant scoping and role authorization — three separate facts.**
> **Role is stored, accepted, assigned and minted**: stored with default `"analyst"` (`db/models/user.py:19`); accepted at registration from a pattern with default `"admin"` (`schemas/auth.py:22`); assigned (`api/v1/auth.py:36-41`); minted into the token (`core/security.py:41-53`; calls at `auth.py:45, 61, 96`).
> **No authorization decision consults it.** A bounded search of `backend/app` for `require_role`, `RoleChecker`, `has_permission`, `role ==`, `user.role` returned **only those three token-construction call sites**. No role-based authorization/default-deny check was found in the bounded application-code search.
> **Authentication exists** — `core/dependencies.py:60-97`, 401 for missing subject or unknown user, **403 for inactive user** (`:82-86`); `CurrentUserDep` gates the alert, IOC, case, copilot, search, replay, ingest and enrichment routers.
> **Tenant-scoped predicates exist** — 29 `tenant_id ==` occurrences in `backend/app` (e.g. `alerts.py:68`, `v2_persist.py:125`, `cases/repository.py:31-33`). **These are per-call-site filters, not a tenant-safety guarantee**; the related raw-event read at `alerts.py:58-63` carries none.
> This is a claim about one missing control pattern — **not** that authentication or tenant filtering is absent.
>
> **C.5 Principal gaps.** No documented canonical intake contract. No operation-status or processing-attempt domain. IOC persistence can discard an alert while marking processing finished. Batch intake has no per-item error channel. Enrichment results unreachable from the UI. No append-only comments. No audit writer. No bootstrap, invitation or integration identity. Registration can mint a privileged account. No decision history. No reporting/export. Investigation timeline unregistered. Replay overwrites prior attempt state rather than recording a new attempt.

---

# D. Stable 26-capability matrix

## D.1 Column definitions (binding)

> **Stable ID** — `CAP-001`…`CAP-026`, permanent. Row position is not identity.
> **Primary status** — one of `IMPLEMENTED-BE`, `IMPLEMENTED-FE`, `PARTIAL`, `STUB`, `ABSENT`, `UNWIRED`. *Implemented* describes only the narrow capability named; never production readiness, end-to-end delivery or runtime verification.
> **Backend API/surface** — `yes` only where a reachable HTTP route, websocket route, dispatched worker/queue path, or a computation performed inside one of those serves the capability. A module nothing invokes is `no`. `n/a` where the capability is a product property.
> **Frontend wired** — `yes` only where a **mounted** route or mounted layout component calls the supporting surface **and renders at least part of the capability's output**. A partial render counts here only.
> **Mounted user-facing interaction/subflow** — records that a mounted surface exposes *some* interaction for the capability. **It is not evidence that the capability is complete.**
> **End-to-end analyst journey** — one measure only: queue → detail → decision. Currently **0 of 1**.
> **Runtime verified** — `no` for all rows, because **E5 = none**.

## D.2 Matrix

| Stable ID | Capability group (original name) | Primary status | Backend | Frontend wired | Mounted interaction/subflow | Runtime |
|---|---|---|---|---|---|---|
| CAP-001 | Auth, user and tenant lifecycle | PARTIAL | yes | **yes** | **yes** — login/session only | no |
| CAP-002 | Role-based authorization / default-deny | ABSENT | no | no | no | no |
| CAP-003 | Alert queue/list, filtering and sorting | PARTIAL | yes | **yes** | **yes** — list/filter/select only | no |
| CAP-004 | Alert detail and raw-event privacy | PARTIAL | yes | no | no | no |
| CAP-005 | Lifecycle / disposition transitions | PARTIAL | yes | no | no | no |
| CAP-006 | Assignment and collaboration | PARTIAL | yes | no | no | no |
| CAP-007 | Comments versus mutable notes | ABSENT | no | no | no | no |
| CAP-008 | Per-alert audit history and tenant-wide audit | ABSENT | no | no | no | no |
| CAP-009 | Canonical single-event ingestion | IMPLEMENTED-BE | yes | no | no | no |
| CAP-010 | Batch / legacy ingestion | PARTIAL | yes | no | no | no |
| CAP-011 | Durable acceptance, operation status and retry | ABSENT | no | no | no | no |
| CAP-012 | Normalization, IOC extraction and persistence | PARTIAL | yes | no | no | no |
| CAP-013 | Deduplication, occurrence-count computation and persistence, correlation | IMPLEMENTED-BE | yes | **yes** — count output only | partial (count only) | no |
| CAP-014 | Base severity and escalation provenance | PARTIAL | yes | no | no | no |
| CAP-015 | Threat-intelligence providers | PARTIAL | yes | no | no | no |
| CAP-016 | Enrichment dispatch, retry, outbox and recovery | IMPLEMENTED-BE | yes | no | no | no |
| CAP-017 | Semantic/vector search and embedding consistency | PARTIAL | yes | **yes** | **yes** — query + render only | no |
| CAP-018 | AI Copilot | IMPLEMENTED-BE | yes | **yes** | **yes** — request/response only | no |
| CAP-019 | MITRE ATT&CK mapping | STUB | yes | no | no | no |
| CAP-020 | Case management and alert-case association | IMPLEMENTED-BE | yes | no | no | no |
| CAP-021 | Investigation timeline and UI | UNWIRED | no | no | no | no |
| CAP-022 | WebSocket feed, auth, tenant isolation and source | IMPLEMENTED-BE | yes | **yes** | **yes** — connection state + frames | no |
| CAP-023 | Operational health / status | IMPLEMENTED-BE | yes | **yes** | **yes** — viewing only | no |
| CAP-024 | Reporting / export | ABSENT | no | no | no | no |
| CAP-025 | Integration/service identities and credential admin | ABSENT | no | no | no | no |
| CAP-026 | Deployment prerequisites and observability | PARTIAL | yes | no | n/a | no |

## D.3 Evidence, caveats and sub-capability facts

| Stable ID | Evidence (path at pin, line/range) | Caveat and sub-capability facts |
|---|---|---|
| CAP-001 | `api/v1/auth.py:25-47,50,77-98,100,106`; `schemas/auth.py:18-22`; `db/models/user.py:13-22`; `core/security.py:41-53`; `core/dependencies.py:60-97`; `frontend/src/api/auth.ts:149,186,210,221` | Registration creates tenant **and** user in one public call and accepts `role` from `^(analyst\|lead\|admin\|readonly)$` with default `admin` — the FR-030 defect. Refresh (`:77-98`) resolves the user and mints an access token **without** an `is_active` check, though the access dependency rejects inactive users. **Mounted interaction = login/session only; this does not establish user and tenant lifecycle management** — no password reset, MFA, tenant switch or user administration surface was found. |
| CAP-002 | Bounded search of `backend/app`: `require_role`/`RoleChecker`/`has_permission`/`role ==`/`user.role` → only `auth.py:45,61,96` | Role is minted but never consulted. No default-deny layer. Distinct from authentication (CAP-001) and from tenant predicates (CAP-003/004/020). |
| CAP-003 | `api/v1/alerts.py:20-44`; `db/repositories/ingest.py`; `useAlertsStream.ts:141`; `OperationalDashboard.tsx:66-90,99-105,110,400-428` | Server accepts `severity`/`status`/`lifecycle_state`; the mounted view filters **client-side** and exposes no sort control; 100-item client cap; no saved views. |
| CAP-004 | `api/v1/alerts.py:47-77` (related raw read `:58-63`, payload attached `:74`); `schemas/alert.ts:32-45`; unmounted `components/AlertDetailDrawer.tsx:15` | The related `RawEvent` read carries **no tenant predicate**; the payload is attached. The only consumer of the detail fetch is a component imported nowhere. |
| CAP-005 | `api/v1/alerts.py:79-104`; `schemas/phase2.py` | Submitted state assigned directly; **no transition graph, no conflict response, no reopen semantics, no audit row**; `closed_at` set for `resolved`/`false_positive` only. |
| CAP-006 | `api/v1/alerts.py:94-96`; `db/models/normalized_alert.py:141-146` | `assigned_to`/`assigned_at` written from the request; no membership, active-user or role constraint; no assignment history. |
| CAP-007 | Absence bounded by search of `backend/app/db/models` for comment entities and `backend/app/api` for comment routes (none) | A single mutable `analyst_notes` field stands in; each update overwrites the previous text. |
| CAP-008 | `db/models/audit.py:14-26`; no writer, reader or route found | Model imported into `db/models/__init__.py` and referenced nowhere else. No per-alert history, no tenant-wide audit query. |
| CAP-009 | `api/v1/ingest.py:29-38`; `schemas/ingest.py:56-68`; `openapi.json:2136-2175`; `ci.yml:89-98`; `backend/scripts/export_openapi.py` | Route, typed request, 202 response, auth dependency; operation present in the committed OpenAPI document, byte-compared in CI. **The documented contract is absent** (FR-010). |
| CAP-010 | `api/v1/ingest.py:99-181` (loop `:128-176`); `/document` `:181` | Accepts `{"alert"}`, `{"alerts"}`, raw list. **Bare loop, no per-item error channel.** `/document` self-described in `docs/README.md:56` as not matching the aspirational rules document. |
| CAP-011 | Absence bounded by search of `backend/app/api` for operation/status routes and `db/models` for operation/attempt tables (none) | 202 without a persisted operation record; no processing-attempt domain. Failures land in `ingest_dlq`/`ingest_failure` models, which are not exposed as an operation state. |
| CAP-012 | `services/v2_persist.py:103-108,148-157`; `workers/tasks/ingest.py:223`; `schemas/alerts.py:51-64`; `services/__init__.py:5-7` | Normalisation and IOC extraction/persistence. **IOC `IntegrityError` → `rollback()` → raw event set `completed` and committed**: the alert can be discarded while processing is recorded as finished. **Correlation is not part of this capability** — it belongs to CAP-013. |
| CAP-013 | Dedup: `dedup/engine.py:20-47`; `normalized_alert.py:121`. Correlation: `correlation/engine.py:47-72` (tenant-scoped `received_at >= now - 5 min`, `order_by desc`, `limit 500`, then `_brute_force` / `_port_scan` / `_credential_stuffing`), `:86-133` (canonical construction with `source="correlation"`, `rule_id`, MITRE metadata; `compute_fingerprint` + `compute_time_bucket`; existing-row suppression returns `None`; `repo.persist_alert` with `DedupResult(action="create")`; `tags=["correlated", rule]`). Count rendering: `schemas/alert.ts:18` → `feedUtils.ts:17` → `OperationalDashboard.tsx:423,480` | **Correlation is rule-based and limited:** three hard-coded rule families, a fixed 5-minute window, a 500-row scan cap, `raw_event_id=None` on correlated alerts, and a suppression check by fingerprint+time-bucket rather than by rule semantics. **Not a general-purpose correlation platform.** The **count** is persisted and rendered; **observation-window behaviour is not established as implemented** — no window field is exposed in any payload and nothing renders one. The count and its intended time-window policy are **not** both complete. |
| CAP-014 | `services/severity.py:133-180` (additive rules: failed login, repeated failure, IOC ip/domain/url/hash, IP threat context, suspicious keywords, unknown source; each appended as an ordered reason; clamped to `[MIN,MAX]`); `services/v2_persist.py:86-101` (**escalation**: a `critical` detection forces `final_severity = max(score, 9)`, `high` forces `>= 7`) | A score and ordered reasons are computed, and post-score escalation exists. **The reasons are not in the alert-summary payload and are not rendered**; no scorer version, rule-set version or recomputation check found. |
| CAP-015 | `enrichment/providers/abuseipdb.py:33-56`; `virustotal.py`/`greynoise.py`/`shodan.py` (16 lines each); `dispatcher.py:39` | One provider performs a real keyed HTTP call; three return `status="skipped"`, `summary={"stub": True}`. Default set is AbuseIPDB only. Permitted enrichment statuses `pending/running/success/skipped/error` — **`failed` is not valid**. |
| CAP-016 | `enrichment/dispatcher.py:1-20` (idempotent job creation; logical identity `(tenant, alert, provider, ioc_type, ioc_value)`; partial unique indexes; savepoint races resolved by retry against the committed winner); `db/models/enrichment.py:130-180` (`EnrichmentDispatchOutbox`: same-transaction commit of job + pending outbox row, `uq_enrichment_outbox_open_job` partial unique index on `state='pending'`, `attempts`, `publishing_until` lease, `publish_claim_token`, `available_at` due time); `workers/tasks/enrichment.py:185-215` (`_provider_backoff_seconds` = `min(60, 2**max(1,retry_count))`; `_ensure_retry_dispatch` creates/takes over the durable retry **inside the caller's fenced transaction**, transfers ownership from an in-flight publisher by clearing its claim token so its late completion is refused); `:295-345` (`_fenced_finalize`: one transaction, refused with `fence_lost` unless `job.claim_token` matches and `status == "running"`; `back_to_pending` bumps `retry_count` and re-arms dispatch); `:375-425` (`retry_enrichment_claim`: database is the durable source of truth, `task.retry` only a fast path, duplicates absorbed by claim fencing); `:485-515` (deliberate **no** `reject_on_worker_lost`; a dead worker's 60 s lease is released by the reconciliation sweep, which re-arms a new outbox delivery and counts `worker_loss_count`, stopping at a ceiling for operator redrive) | **Evidence-supported mechanisms:** durable retry intent written in the database transaction; backoff persisted as `available_at`; claim-token fencing prevents a stale worker overwriting a newer outcome; worker-loss recovery is database-backed and reconciled through the outbox. **No live broker delivery and no executed recovery are claimed** — E3/E5 are none. Replay is **not** part of this capability. |
| CAP-017 | `services/embedding.py:1-13` (`SentenceTransformer('all-MiniLM-L6-v2')`, singleton); `api/v1/search.py:20-85` (tenant-scoped embedding scan, `_cosine_similarity`, tenant-checked alert fetch); `workers/tasks/phase2.py:750-800` (writer uses `settings.ollama_embed_model`, records `model_name` per row, skips on unavailable model); `vector/store.py:1-60` (tenant-safe upsert refusing cross-tenant overwrite, `model_name` stored); `vector/store.py:55-90` (`_cosine_similarity` returns **`0.0` for unequal lengths** or zero norms) | **Query path** embeds with SentenceTransformer `all-MiniLM-L6-v2`; **writer path** embeds with the configured Ollama model; the row records its model name; **the search path performs no model-space compatibility check** between the two, and the similarity helper silently returns `0.0` on dimension mismatch. **No live dimensions were observed, no all-zero result set was observed, and no runtime search failure was reproduced.** The interaction is present; relevance and reliable semantic ranking are not established. |
| CAP-018 | `api/v1/copilot.py:166-215`; `components/Layout.tsx:5,72` | Bounded prompt construction, distinct 503/504 reporting, tenant-scoped alert context, MITRE techniques derived in application code. Requires an external model host **that this pass did not contact**; runtime model availability and successful operation are **not verified**. |
| CAP-019 | `mitre/mapping.py:1-45`; used at `copilot.py:126` and `correlation/engine.py:99` | 45-line keyword heuristic mapping a handful of technique IDs; no tactic/technique coverage model, no confidence, no stored mapping on the alert record. Reached only inside the Copilot request and the correlation worker — **no dedicated route**. |
| CAP-020 | `api/v1/cases.py:28,49,66,91`; `cases/repository.py:19-49` (deduplicates `alert_ids`, then `select NormalizedAlert.id where tenant_id == tenant_id and id in (...)`, raising `ValueError` when any requested alert is not found for the tenant, before creating the case and `case_alerts` links); `db/models/case.py`, `case_alert.py` | Create/list/get/patch with tenant-scoped repository calls and tenant-validated alert association. **No mounted consumer**: `cases` appears **0** times in `frontend/src`. No case timeline, SLA or reporting. |
| CAP-021 | `db/models/investigation_event.py:13-28`; `api/v1/investigation.py:10`; `api/investigation.py:12`; `routes/investigation.py:13`; `api/v1/router.py:18-29` | Three route modules define `/{alert_id}/timeline` and **none is included** in `api_router`, so no path is registered. The model has **no tenant column** and its FK targets the legacy `alerts` table. |
| CAP-022 | Route/wiring: `api/ws/alerts.py:25,66` (`@router.websocket("/ws/alerts")`), `:66-90` (accept with `access_token` subprotocol echo only, origin allow-list check closing with `WS_1008`, token from subprotocol or Authorization header, `validate_access_token`); `main.py:15` (import as `alerts_ws_router`), `main.py:180-181` (`api_router` under `/api/v1`; `alerts_ws_router` with **no prefix**); separate v1 route `api/v1/websocket.py:103` via `router.py:13,28`. Publisher/relay: `realtime/alerts.py:72-110` (`publish_new_alert` serialises a summary, publishes `{tenant_id, type:"NEW_ALERT", data}` on `ALERTS_CHANNEL`, logs subscriber count, returns `False` when Redis is absent), `:131-166` (per-`tenant_id` connection sets, connect/disconnect, `broadcast` only to that tenant's set with per-send timeout and stale-socket eviction), `:177-265` (broker task subscribes, `_ensure_connected` returns `False` when Redis is unavailable and the loop idles). Producer: `workers/tasks/ingest.py:52-110` (`_run_post_commit_side_effects` publishes after the core commit, per-effect status dict, failures recorded to `ingest_dlq` and **never regress the raw event's core status**). Client: `useAlertsStream.ts:174-190` (`websocketUrl("/ws/alerts")`, token only as subprotocol, frame parsing/validation) | **Root `/ws/alerts` is the path the frontend uses**, mounted without prefix. **`/api/v1/ws/alerts` is a separate versioned route and is not the one the hook uses.** Tenant partitioning is by `tenant_id` key in the in-process manager and in the published payload. **These sources establish static wiring only — not a live WebSocket delivery test.** |
| CAP-023 | `api/v1/health.py:53,84`; `api/v1/system.py:14,32,38,44`; `pages/Dashboard.tsx:11-18,27-36,38-67`; `pages/Status.tsx:2,23,41-49` | **Corrected:** the Dashboard renders `health.status` and `health.version` in *Platform Status*, and renders the fetched system information as **JSON in the Configuration panel** (`JSON.stringify(info, null, 2)`). Its four KPI cards (`Alerts Ingested`, `Open Incidents`, `FP Rate`, `MTTT`) remain **static `"—"` placeholders — not live metrics**. `/status` renders readiness plus a per-service status table. **A mounted viewing surface is not runtime verification of the platform.** |
| CAP-024 | Absence bounded by search of `backend/app/api` for export/report routes and `frontend/src` for export actions (none) | No CSV/PDF/JSON export, no scheduled report, no download surface. |
| CAP-025 | Absence bounded by search of `backend/app` for service-account/machine-identity/invitation entities (none) | Every principal is a human `User` row. No invitation model, no credential administration, no rotation surface. |
| CAP-026 | `docker/docker-compose.yml`, `docker-compose.dev.yml`, `docker-compose-fixed.yml`, `docker-compose-api-fixed.yml`, `docker-compose.yml.bak`; `main.py:174-178` (`/metrics` exposed with `include_in_schema=False`); `docs/README.md:68-78` | **What the checked manifests and env references establish:** four divergent Compose variants plus a `.bak`, and **no committed `docker/.env` in this snapshot**, while `docs/README.md:78` records `docker/.env` as *required by the Compose stack, currently missing* with provisioning pending. **This does not by itself prove the stack cannot run** — an operator can supply the file out-of-band; what is established is that the snapshot does not contain it and that the repository's own documentation lists it as missing. `/metrics` is exposed. `n/a` for the interaction column: this is a property, not a user action. |

## D.4 Primary-status totals — computed from the rows above

| Status | Stable IDs | Count |
|---|---|---|
| IMPLEMENTED-BE | CAP-009, CAP-013, CAP-016, CAP-018, CAP-020, CAP-022, CAP-023 | **7** |
| IMPLEMENTED-FE | — | **0** |
| PARTIAL | CAP-001, CAP-003, CAP-004, CAP-005, CAP-006, CAP-010, CAP-012, CAP-014, CAP-015, CAP-017, CAP-026 | **11** |
| STUB | CAP-019 | **1** |
| ABSENT | CAP-002, CAP-007, CAP-008, CAP-011, CAP-024, CAP-025 | **6** |
| UNWIRED | CAP-021 | **1** |
| **Total** | | **26** |

## D.5 The counts, kept separate

| Measure | Value | Enumerated |
|---|---|---|
| **Capability rows** | **26** | CAP-001 … CAP-026 |
| **Backend API/surface `yes`** | **19** | CAP-001, 003, 004, 005, 006, 009, 010, 012, 013, 014, 015, 016, 017, 018, 019, 020, 022, 023, 026. `no`: 002, 007, 008, 011, 021, 024, 025 (7). 19 + 7 = 26 |
| **Frontend-wired rows** | **7** | CAP-001, 003, 013, 017, 018, 022, 023. Not wired: the other 19 |
| **Frontend integration groups** | **7** | IG1–IG7 (E.3) — **counted separately; groups ≠ endpoints** |
| **URL route patterns** | **8** | `/`, `/login`, `/alerts`, `/alerts-retro`, `/search`, `/status`, `/ops`, `/console` |
| **Distinct page components** | **7** | `Dashboard`, `LoginPage`, `AlertsPage`, `Search`, `Status`, `OperationalDashboard`, `NeptuneConsole` |
| **Rows with mounted interaction/subflow evidence** | **5** | CAP-001 (login/session), CAP-003 (list/filter/select), CAP-013 (count render), CAP-017 (query/render), CAP-018 (request/response), CAP-022 (connection/frames), CAP-023 (viewing) — **seven rows, qualifications in D.3; this is evidence of mounted interaction, not of completeness** |
| **End-to-end queue→decision journeys** | **0 of 1** | `/ops` ends at feed view, filter, selection |

**On the interaction measure.** Seven rows expose a mounted interaction. **No aggregate "complete workflow" count is asserted**, because a mounted interaction is not proof that a product capability is complete: CAP-001's login does not establish user/tenant lifecycle management; CAP-017's query/render does not establish relevance or reliable ranking; CAP-018's wiring does not establish model availability or success; CAP-023's viewing surface is not platform runtime verification; CAP-003's list/filter/select is a capped, summary-only slice; CAP-013's render is the count without its window; CAP-022's client is static wiring, not delivery. The separate end-to-end measure — queue through detail to decision, on real APIs, with loading/empty/error/conflict/terminal states — is **0 of 1**, because no mounted surface reaches detail or decision.

## D.6 CAP-013 versus FR-015 (unchanged in substance, restated)

> **CAP-013** is *deduplication, occurrence-count computation and persistence, and correlation* — a narrow backend capability that genuinely exists. Its frontend column is `yes` **for the count output only** (`schemas/alert.ts:18` → `feedUtils.ts:17` → `OperationalDashboard.tsx:423,480`).
> **FR-015** requires the occurrence **count and window** to be visible, with the window matching the bucket actually used. The count half is satisfied and rendered; **the window half is absent**. **FR-015 remains PARTIAL. CAP-013 does not deliver FR-015.**

## D.7 Crosswalk — later 26-row convenience inventory → stable IDs

> A crosswalk, **not** the inventory. Its primary statuses belong to its own differently-scoped rows and are **not** carried into D.4.
>
> | Old row | Old label | Stable ID(s) | Note |
> |---|---|---|---|
> | 1 | Tenant-scoped alert queue/list read | CAP-003 | split of the queue group |
> | 2 | Role-based authorization / default-deny | CAP-002 | 1:1 |
> | 3 | Queue filtering and sorting | CAP-003 | same group as old row 1 |
> | 4 | Tenant-safe alert detail incl. raw-event handling | CAP-004 | 1:1 |
> | 5 | Disposition under lifecycle transition policy | CAP-005 | 1:1 |
> | 6 | Assignment policy | CAP-006 | narrower (CAP-006 also covers collaboration) |
> | 7 | Append-only comments | CAP-007 | 1:1 |
> | 8 | Durable intake acceptance + operation state | CAP-011 | 1:1 |
> | 9 | Canonical single-event intake route/service | CAP-009 | 1:1 |
> | 10 | Severity provenance | CAP-014 | 1:1 |
> | 11 | Per-alert decision history | CAP-008 | narrower (CAP-008 also covers tenant-wide audit) |
> | 12 | IOC persistence integrity | CAP-012 | narrower (CAP-012 also covers normalisation and extraction) |
> | 13 | Occurrence count exposed | CAP-013 | 1:1; correlation is also CAP-013 |
> | 14 | Idempotent intake retries | CAP-009, CAP-011 | duplicate of old row 8's group across two stable IDs |
> | 15 | Enrichment result retrieval | CAP-015 | retrieval is a sub-fact of providers |
> | 16 | Batch / parse alert intake | CAP-010 | 1:1 |
> | 17 | Copilot question answering | CAP-018 | 1:1 |
> | 18 | Alert stream over websocket | CAP-022 | 1:1 |
> | 19 | Semantic search over alert embeddings | CAP-017 | 1:1 |
> | 20 | Raw-event replay | **— none —** | **no stable capability**; documented as a cross-cutting observation at D.8 |
> | 21 | Decision workflow reachable from queue/detail UI | CAP-003, 004, 005, 006, 007, 008 | composite; an FR-025 concern |
> | 22 | Health and readiness probing | CAP-023 | narrower (CAP-023 also covers system info) |
> | 23 | System / build info exposure | CAP-023, CAP-026 | sub-facts of two stable groups |
> | 24 | Secure first-tenant bootstrap | CAP-001, CAP-025 | 1:n |
> | 25 | Invitation lifecycle and integration identity | CAP-025 | narrower (CAP-025 also covers credential admin) |
> | 26 | Queue is data-driven, not fixture/mock-backed | CAP-003 | 1:1 |
>
> **Groups the convenience inventory dropped and that are restored here:** CAP-001, CAP-008 (tenant-wide audit), CAP-010, CAP-016, CAP-019, CAP-020, CAP-021, CAP-024, CAP-026 — nine groups; no silent deletions, merges or renumbering.
>
> **Replay is not mapped to any stable ID** and specifically **not to CAP-016** (A-32).

## D.8 Cross-cutting implementation observation — raw-event replay (no CAP ID)

> **Not a stable capability.** Recorded separately because it exists in the code and appears in no capability group; **inventing a CAP ID for it would change the stable register**, and mapping it to CAP-016 would misdescribe it as enrichment dispatch.
> `POST /replay/{raw_event_id}` (`api/v1/replay.py:16-34`, 202 response, auth required, correlation ID from header or generated, `ValueError` → 404) → `ReplayService.replay_raw_event` (`replay/service.py:15-41`): fetches the raw event and **rejects it unless `raw.tenant_id == tenant_id`**; sets `status = "received"`, clears `error_message` and `processed_at`; flushes and commits; then calls `dispatch_ingest_pipeline(...)` — the **ingest** pipeline (`normalize → dedup → persist → post-ingest`), not enrichment — records `celery_task_id`, sets `status = "queued"`, and returns `status: "replaying"`.
> **Accurate description:** the service resets a raw event's processing state and dispatches it through the ingest pipeline. Because it clears `processed_at`/`error_message` in place rather than recording a new attempt, **prior attempt state is overwritten rather than preserved**. No mounted frontend surface calls it (`replay` appears 0 times in `frontend/src`).

---

# E. Routes, integration groups and the analyst journey

## E.1 Routes — three different counts

> `frontend/src/App.tsx:24-56`.
> **8 URL route patterns:** `/`, `/login`, `/alerts`, `/alerts-retro`, `/search`, `/status`, `/ops`, `/console`. (A `*` route navigates to `/` in both branches and is not counted as a page.)
> **7 distinct page components:** `Dashboard` (`/`), `LoginPage` (`/login`), `AlertsPage` (`/alerts` **and** `/alerts-retro`), `Search` (`/search`), `Status` (`/status`), `OperationalDashboard` (`/ops`), `NeptuneConsole` (`/console`). **`/alerts` and `/alerts-retro` share the same `Alerts` page component.**
>
> | URL pattern | Page component | Protected | Data source |
> |---|---|---|---|
> | `/` | `Dashboard` | no | API — health + system info (both rendered) |
> | `/login` | `LoginPage` | n/a | API |
> | `/alerts` | `AlertsPage` | yes | **page-local fixture array** (`Alerts.tsx:48`) |
> | `/alerts-retro` | `AlertsPage` (**same component**) | yes | **same fixture array** |
> | `/search` | `Search` | **no** | API |
> | `/status` | `Status` | no | API |
> | `/ops` | `OperationalDashboard` | yes | **API + root websocket** |
> | `/console` | `NeptuneConsole` | **no** | **mock module** (`MOCK_ALERTS`, `:6,9`) |
>
> **Exported and mounted nowhere:** `components/AlertDetailDrawer.tsx` (single repo-wide hit is its own definition at `:15`), `pages/AlertQueue.tsx`, and the three unregistered investigation route modules. `IncidentConsole` **is** mounted (`OperationalDashboard.tsx:492`).

## E.2 Seven frontend integration groups

> **A group is not an endpoint.** Several groups carry multiple HTTP endpoints or several authentication methods.
>
> | Group | Mount point | Members | Serves |
> |---|---|---|---|
> | **IG1** — alert list | `/ops` → `useAlertsStream.ts:141` | `GET /api/v1/alerts` | CAP-003, CAP-013 (count field) |
> | **IG2** — alert stream | `/ops` → `useAlertsStream.ts:174-190` | `ws /ws/alerts` (**root**, token as subprotocol) | CAP-022, CAP-003 |
> | **IG3** — semantic search | `/search` → `Search.tsx:21` | `POST /api/v1/search/semantic` | CAP-017 |
> | **IG4** — readiness/status | `/status` → `Status.tsx:23` | `GET /api/v1/ready`; `GET /api/v1/system/ollama/status` | CAP-023 |
> | **IG5** — health/system info | `/` → `Dashboard.tsx:11-18` | `GET /api/v1/health`; `GET /api/v1/system/info` | CAP-023 |
> | **IG6** — Copilot | `Layout.tsx:5,72` (all non-retro routes) | `POST /api/v1/copilot/ask` | CAP-018 |
> | **IG7** — authentication | `AuthProvider` (`App.tsx:29`) → `api/auth.ts` | `POST /auth/login`; `POST /auth/refresh`; `POST /auth/logout`; `GET /auth/me`; bearer + cookie-refresh methods | CAP-001 |
>
> **Not called from any mounted surface:** `GET /alerts/{id}`, `GET /enrichment/alerts/{id}`, `GET /enrichment/results/{id}`, `GET /iocs`, `GET /iocs/{id}`, `PATCH /alerts/{id}`, `POST /replay/{raw_event_id}`, all `/cases` routes, all `/ingest` routes, and the unregistered investigation timeline.

## E.3 WebSocket — two distinct paths

> **Root `/ws/alerts` — the one the frontend uses.** `backend/app/api/ws/alerts.py:25` declares the router with tag `alerts-ws`; `:66` declares `@router.websocket("/ws/alerts")`; `:66-90` accepts with only the non-secret `access_token` marker echoed as subprotocol, enforces an origin allow-list (closing `WS_1008` on rejection), reads the token from subprotocol or Authorization header, and validates it. Imported as `alerts_ws_router` at `main.py:15`; mounted at **`main.py:181`** with `app.include_router(alerts_ws_router)` — **no prefix**, so the path is `/ws/alerts`.
> **`/api/v1/ws/alerts` — a separate versioned route, not used by the hook.** `api/v1/websocket.py:103` also declares `@router.websocket("/ws/alerts")`, but that router is included into `api_router` (`api/v1/router.py:13,28`) and `main.py:180` mounts `api_router` under `/api/v1`.
> Both are registered. The frontend targets only the first. **Static wiring only — no claim of live delivery.**

## E.4 The analyst journey

> **Current:** `/ops` → API-backed summary list → websocket updates → client-side filter → select row → summary fields in the console. **Ends at feed view, filter, selection.**
> **Product-wide:** at least one mounted surface is API-backed and rendered. `/alerts` and `/alerts-retro` are fixture-backed; `/console` is mock-backed and unauthenticated.
> **Not real data:** `IncidentConsole`'s "RAW PACKET STRINGS" block is composed in the UI from `Date.now()` and `"0x89FA" + id` (`:123-135`); its action button calls `window.alert` (`:139-148`); its enrichment panel reads a prop the summary payload cannot supply, so the reachable branch is the empty one (`:119`).
> **End-to-end queue→decision: 0 of 1.**

---

# F. Lifecycle maps — six separate state domains

> **F.1 Request acceptance.** `POST /api/v1/ingest/event` (`ingest.py:29-38`) → service → 202 queued; `ValueError`→400, queue failure→503, other→500. **No operation record distinct from the raw event.**
> **F.2 Broker dispatch.** Celery task dispatch from the queueing service; **no durable dispatch record** for ingest. (Enrichment dispatch is a different mechanism with its own durable outbox — F.5.)
> **F.3 Raw-event persistence.** `received/persisted/queued/processing/normalized/completed/failed`, **no database CHECK**.
> **F.4 Processing attempt.** Normalise → severity → dedup → persist → IOC extract → post-ingest dispatch. **No attempt entity.** Batch path `ingest.py:128-176` is a bare loop with no per-item outcome. **Defect:** IOC `IntegrityError` → `rollback()` → raw event set `completed`, committed (`v2_persist.py:148-157`, `tasks/ingest.py:223`). Post-commit effects are dispatched with per-effect status and DLQ recording (`tasks/ingest.py:52-110`) and **never regress the core status**.
> **F.5 Enrichment.** Transactional outbox: job row and pending outbox row commit together before any publish; pending rows are republished by the next dispatch or by the reconciliation sweep; retries persist backoff in `available_at`; claim-token fencing refuses stale outcome writes; worker loss releases a 60 s lease and re-arms a new delivery up to a ceiling (`enrichment/dispatcher.py:1-20`, `db/models/enrichment.py:130-180`, `workers/tasks/enrichment.py:185-215,295-345,375-425,485-515`). Permitted statuses `pending/running/success/skipped/error` — **`failed` is not valid**.
> **F.6 Analyst lifecycle.** `new/triaged/investigating/contained/resolved/false_positive`, constrained by a Pydantic pattern only; `PATCH /alerts/{id}` assigns the submitted state with **no transition rules, no conflict response, no audit row**; `closed_at` set for `resolved`/`false_positive`.
> **F.7 Replay (cross-cutting, not a domain).** Resets a raw event to `received`, clears `error_message`/`processed_at`, commits, dispatches the ingest pipeline, sets `queued` (`replay/service.py:15-41`). Prior attempt state is **overwritten**, not recorded as a new attempt.
> **F.8 Why separate.** Six vocabularies, different owners; three have no persisted domain at all. A single status column would misrepresent what exists.

---

# G. FR and DEC identities and conflicts

> **G.1 FR identities.** **43 slots.** **23 recovered subjects:** FR-001, 002, 003, 004, 005, 006, 009, 010, 011, 014, 015, 025, 026, 028, 029, 030, 034, 036, 037, 038, 039, 040, 042. **20 unknown:** FR-007, 008, 012, 013, 016, 017, 018, 019, 020, 021, 022, 023, 024, 027, 031, 032, 033, 035, 041, 043. **23 + 20 = 43.** Unknown IDs are **not** assigned to capabilities.
>
> **G.2 FR→DEC traceability — all associations reconstructed.** The historical FR-to-DEC crosswalk is **not recoverable**. Every association in H §7 is therefore labelled, and the register distinguishes *supported by DEC subject wording* from *no recovered direct linkage* (with any proposal flagged as such). Three previously misleading links are corrected:
> - **FR-015 → DEC-013: removed.** No recovered direct DEC linkage for the occurrence-count/window requirement. DEC-013 concerns committed enrichment providers and is unrelated.
> - **FR-003 → DEC-010, DEC-024: removed.** Those concern Copilot egress and severity provenance; neither is evidenced as bearing on raw-event privacy. **No recovered direct linkage.** DEC-005 is shown only as a **proposed** association for the raw-payload permissioning sub-question, since DEC-005's subject covers the role model and integration identity — and even that is a proposal, not a recovered mapping.
> - **FR-037 → DEC-005: removed.** DEC-030 appears only as a **tentative candidate** for refresh-token policy, explicitly not historically approved; otherwise **no recovered direct DEC linkage**.
>
> **G.3 DEC register.** **30 slots: 21 confirmed + 8 unknown + 1 tentative.** Confirmed: DEC-001, 002, 003, 004, 005, 006, 008, 010, 013, 014, 015, 016, 017, 018, 023, 024, 025, 026, 027, 028, 029. Unknown: DEC-007, 009, 011, 012, 019, 020, 021, 022. Tentative: DEC-030. **DEC-031 is a stray reference** — not a slot, not an unknown, excluded from all arithmetic. Full register in H §9.
> **"Confirmed" means the subject wording is present in the surviving restoration source — not that the historical original register was verified.**
>
> **G.4 Conflict table — preserved, unresolved.**
>
> | Conflict | Claim A | Claim B | Treatment |
> |---|---|---|---|
> | R1 requirement count | **19** (`Arena_Fourth-Pass_Correction_Prompt.md:320`) | **23** IDs (sixth-pass §3.3, `:213-236`) | Reported. The 19-claim supplies **no membership list**; the 23 IDs are a **provisional working set**. No timeline invented. |
> | DEC register size | **29** (10 Open + 19 Proposed) | **30** enumerated slots | Reported. No row added, dropped or reclassified. |
> | FR-034 | in scope | conditional on DEC-016 | Carried conditional; R1 = **22** if deferred. |
> | FR-014 vs FR-042 | IOC relationship persistence integrity | broader core-processing completion invariant | **Kept distinct.** Not merged or renumbered. |

---

# H. PRD-01 v0.3 Reconstruction Base — standalone, complete

> # PRD-01 v0.3 Reconstruction Base
>
> > **Reconstructed predecessor — not the historical v0.3 document.**
> >
> > Every statement is **Reconstructed** or **Proposed**. Nothing is recovered v0.3 wording. No status, option, priority, owner or approval is asserted as historical. Unrecovered identities are carried as gaps. **This document is self-contained.**
> >
> > **Reconstruction basis.** No historical PRD of any version was accessible. Assembled from (a) static reading of the repository at `ebbe25b1eb8f8b2648921cb6d5c19f4630ac89fd`, and (b) a maintainer-supplied reconstruction basis: the stable 26-capability register, the FR starting table and the NFR starting table. Fields that could not be reconstructed responsibly are labelled **unknown** or **proposed**, with the limit explained.
> >
> > **Evidence basis.** Source archive, 369 files, no `.git`. **E3 = none. E5 = none.** CI figures attributed to an independent reviewer.
>
> ## H §1 Evidence definitions
>
> **E1** static · **E2** test exists · **E3** executed (**none**) · **E4** CI run/job/step · **E5** runtime (**none**). "Exists", "is defined", "is mounted", "is registered" are E1 claims and never mean tested, passing or in use. **Static inspection does not establish runtime behaviour.** Per-test counts are reviewer-supplied; step conclusions were observed separately.
>
> ## H §2 Purpose, problem and product principles
>
> **2.1 Purpose.** Record what is known and unknown about the predecessor document and fix a narrow, evidence-bound baseline against one commit. "Complete" means completely recording what is known **and unknown**.
> **2.2 Problem (reconstructed).** Analysts receive alert traffic from multiple sources and must triage consistently, explain severity, retain evidence of decisions and avoid duplicate work. The predecessor appears to have organised requirements around a tenant-scoped queue feeding a decision workflow.
> **2.3 Product principles — all Proposed.**
> **P1** every read and write is tenant-scoped at the data layer, not only in the UI; **P2** a decision is attributable; **P3** nothing presented to an analyst is generated client-side; **P4** acceptance and processing are separately observable; **P5** severity is reproducible from stored inputs and an identified scorer version; **P6** the product does not act autonomously — model output is input to a human decision, never a verdict; **P7** missing data is shown as missing.
>
> ## H §3 Users, roles and authorization
>
> **3.1 Users (reconstructed).** Human analysts; a lead or reviewer; an administrator; and a non-human integration principal. **No source establishes exact role names, cardinality or permissions** — `analyst`, `lead`, `admin`, `readonly` appear only as a validation pattern (`schemas/auth.py:22`), which is code, not a specification. Role semantics are **unknown** and belong to DEC-005.
> **3.2 Authentication.** Exists: bearer token → `User`; 401 for missing subject or unknown user; **403 for inactive user** (`core/dependencies.py:60-97`). Register/login/refresh/logout/me routes exist (`api/v1/auth.py:25-47,50,77-98,100,106`). Refresh mints a new access token **without** an active check.
> **3.3 Tenant filtering.** Per-call-site predicates — 29 `tenant_id ==` occurrences (e.g. `alerts.py:68`, `v2_persist.py:125`, `cases/repository.py:31-33`). **Filters, not a guarantee**: the related raw-event read omits the predicate (`alerts.py:58-63`), and the investigation model has no tenant column (`investigation_event.py:13-28`).
> **3.4 Role authorization.** **Absent.** Role is stored (`user.py:19`), accepted at registration (`auth.py:22`), assigned (`api/v1/auth.py:36-41`) and minted (`security.py:41-53`); **no authorization decision consults it**. Bounded search returned only the three token-construction call sites. No default-deny layer.
> **3.5 Three distinct facts.** Authentication ≠ tenant filtering ≠ role authorization. Two exist; the third does not. No claim here treats one as evidence of another.
>
> ## H §4 Scope
>
> **4.1 R1 working set (reconstructed).** **23 provisional requirement identities** — H §7. Not recovered v0.4 membership.
> **4.2 Non-goals of this document.** No customers, segments, pricing, revenue, certifications, regulatory duties, threat coverage, service levels, availability, latency/throughput, retention periods or delivery dates. **All numeric targets TBD** (DEC-017). No implementation mechanism or schema design fixed here (H §12). The product is not described as autonomous.
> **4.3 Unresolved scope decisions (maintainer-owned).**
> **U1** R1 membership 19 vs 23. **U2** Whether DEC-016 retains per-alert history, hence FR-034. **U3** **Which route is the canonical queue** — not established by any available material; FR-026 is conditional on it. **U4** Whether every legacy/mock queue-like page must become a product queue — a **proposed scope choice requiring maintainer approval**, not recovered scope. **U5** DEC register 29 vs 30. **U6** DEC-030's subject.
>
> ## H §5 Capability inventory — 26 stable rows
>
> Identity is `CAP-###`, permanent; row position is not identity. Column definitions are exactly those in the package's D.1 and are restated here: *Backend* — reachable HTTP/websocket/worker surface or a computation inside one; *Frontend* — mounted consumer that renders part of the output; *Mounted interaction* — some mounted interaction exists, **not** evidence of completeness; *Runtime* — `no` for all.
>
> | Stable ID | Capability group | Primary | Backend | Frontend | Mounted interaction | Runtime | Evidence |
> |---|---|---|---|---|---|---|---|
> | CAP-001 | Auth, user and tenant lifecycle | PARTIAL | yes | **yes** | login/session | no | `api/v1/auth.py:25-47,50,77-98,100,106`; `schemas/auth.py:18-22`; `db/models/user.py:13-22`; `core/security.py:41-53`; `core/dependencies.py:60-97` |
> | CAP-002 | Role-based authorization / default-deny | ABSENT | no | no | no | no | bounded search — only `auth.py:45,61,96` |
> | CAP-003 | Alert queue/list, filtering and sorting | PARTIAL | yes | **yes** | list/filter/select | no | `api/v1/alerts.py:20-44`; `useAlertsStream.ts:141`; `OperationalDashboard.tsx:66-90,99-105,400-428` |
> | CAP-004 | Alert detail and raw-event privacy | PARTIAL | yes | no | no | no | `api/v1/alerts.py:47-77` (raw read `:58-63`, payload `:74`) |
> | CAP-005 | Lifecycle / disposition transitions | PARTIAL | yes | no | no | no | `api/v1/alerts.py:79-104`; `schemas/phase2.py` |
> | CAP-006 | Assignment and collaboration | PARTIAL | yes | no | no | no | `api/v1/alerts.py:94-96`; `normalized_alert.py:141-146` |
> | CAP-007 | Comments versus mutable notes | ABSENT | no | no | no | no | no comment entity or route |
> | CAP-008 | Per-alert audit history and tenant-wide audit | ABSENT | no | no | no | no | `db/models/audit.py:14-26`; no writer/reader/route |
> | CAP-009 | Canonical single-event ingestion | IMPLEMENTED-BE | yes | no | no | no | `api/v1/ingest.py:29-38`; `schemas/ingest.py:56-68`; `openapi.json:2136-2175` |
> | CAP-010 | Batch / legacy ingestion | PARTIAL | yes | no | no | no | `api/v1/ingest.py:99-181` (loop `:128-176`) |
> | CAP-011 | Durable acceptance, operation status and retry | ABSENT | no | no | no | no | no operation/attempt entity |
> | CAP-012 | Normalization, IOC extraction and persistence | PARTIAL | yes | no | no | no | `services/v2_persist.py:103-108,148-157`; `tasks/ingest.py:223` |
> | CAP-013 | Deduplication, occurrence-count computation and persistence, correlation | IMPLEMENTED-BE | yes | **yes** (count) | count render only | no | `dedup/engine.py:20-47`; `normalized_alert.py:121`; `correlation/engine.py:47-72,86-133`; `schemas/alert.ts:18`; `feedUtils.ts:17`; `OperationalDashboard.tsx:423,480` |
> | CAP-014 | Base severity and escalation provenance | PARTIAL | yes | no | no | no | `services/severity.py:133-180`; `services/v2_persist.py:86-101` |
> | CAP-015 | Threat-intelligence providers | PARTIAL | yes | no | no | no | `abuseipdb.py:33-56`; three 16-line stubs; `dispatcher.py:39` |
> | CAP-016 | Enrichment dispatch, retry, outbox and recovery | IMPLEMENTED-BE | yes | no | no | no | `enrichment/dispatcher.py:1-20`; `db/models/enrichment.py:130-180`; `workers/tasks/enrichment.py:185-215,295-345,375-425,485-515` |
> | CAP-017 | Semantic/vector search and embedding consistency | PARTIAL | yes | **yes** | query/render | no | `services/embedding.py:1-13`; `api/v1/search.py:20-85`; `workers/tasks/phase2.py:750-800`; `vector/store.py:1-60,55-90` |
> | CAP-018 | AI Copilot | IMPLEMENTED-BE | yes | **yes** | request/response | no | `api/v1/copilot.py:166-215`; `components/Layout.tsx:5,72` |
> | CAP-019 | MITRE ATT&CK mapping | STUB | yes | no | no | no | `mitre/mapping.py:1-45`; used `copilot.py:126`, `correlation/engine.py:99` |
> | CAP-020 | Case management and alert-case association | IMPLEMENTED-BE | yes | no | no | no | `api/v1/cases.py:28,49,66,91`; `cases/repository.py:19-49` |
> | CAP-021 | Investigation timeline and UI | UNWIRED | no | no | no | no | `investigation_event.py:13-28`; three route modules, **none registered** |
> | CAP-022 | WebSocket feed, auth, tenant isolation and source | IMPLEMENTED-BE | yes | **yes** | connection/frames | no | `api/ws/alerts.py:25,66,66-90`; `main.py:15,180-181`; `api/v1/websocket.py:103`; `realtime/alerts.py:72-110,131-166,177-265`; `tasks/ingest.py:52-110`; `useAlertsStream.ts:174-190` |
> | CAP-023 | Operational health / status | IMPLEMENTED-BE | yes | **yes** | viewing | no | `api/v1/health.py:53,84`; `api/v1/system.py:14,32,38,44`; `pages/Dashboard.tsx:11-18,27-36,38-67`; `pages/Status.tsx:2,23,41-49` |
> | CAP-024 | Reporting / export | ABSENT | no | no | no | no | no export/report route or UI action |
> | CAP-025 | Integration/service identities and credential admin | ABSENT | no | no | no | no | no service-account, invitation or credential-admin entity |
> | CAP-026 | Deployment prerequisites and observability | PARTIAL | yes | no | n/a | no | four Compose variants + `.bak`; `docs/README.md:68-78`; `main.py:174-178` `/metrics` |
>
> **5.1 Totals.** IMPLEMENTED-BE **7** (CAP-009, 013, 016, 018, 020, 022, 023) · IMPLEMENTED-FE **0** · PARTIAL **11** (CAP-001, 003, 004, 005, 006, 010, 012, 014, 015, 017, 026) · STUB **1** (CAP-019) · ABSENT **6** (CAP-002, 007, 008, 011, 024, 025) · UNWIRED **1** (CAP-021) = **26**.
> **5.2 Columns.** Backend `yes` **19** / `no` **7**. Frontend wired **7** — CAP-001, 003, 013, 017, 018, 022, 023. Mounted interaction on **7** rows — CAP-001, 003, 013, 017, 018, 022, 023 — **evidence of mounted interaction, not of completeness** (see 5.3). Runtime verified **0**. Frontend integration groups **7**; URL route patterns **8**; page components **7**.
> **5.3 No completeness claim.** CAP-001's login does not establish user/tenant lifecycle management; CAP-013's render is the count without its window; CAP-017's query/render does not establish relevance or reliable ranking; CAP-018's wiring does not establish model availability or success; CAP-022's client is static wiring; CAP-023's viewing surface is not platform runtime verification. **End-to-end queue→decision: 0 of 1.**
> **5.4 CAP-013 versus FR-015.** CAP-013 is narrow — dedup, a persisted monotonic count, and **rule-based, limited** correlation (three hard-coded rule families, fixed 5-minute window, 500-row cap; not a correlation platform). The count is rendered; **the window is not exposed**. FR-015 requires count **and** window, so it is **PARTIAL**. CAP-013 does not deliver FR-015.
> **5.5 Nine previously dropped groups restored:** CAP-001, 008, 010, 016, 019, 020, 021, 024, 026. No group merged, split or deleted.
> **5.6 Raw-event replay is not a capability row.** It is a cross-cutting observation: `api/v1/replay.py:16-34` and `replay/service.py:15-41` reset a raw event and dispatch the **ingest** pipeline; prior attempt state is overwritten. **Not enrichment dispatch; not mapped to CAP-016.**
>
> ## H §6 Routes, integration groups and journey
>
> **6.1 Routes.** **8 URL route patterns** — `/`, `/login`, `/alerts`, `/alerts-retro`, `/search`, `/status`, `/ops`, `/console` — served by **7 distinct page components**, because `/alerts` and `/alerts-retro` share `AlertsPage`. `/` and `/login` and `/search` and `/status` and `/console` are unprotected or trivially so; `/alerts`, `/alerts-retro`, `/ops` are behind `ProtectedRoute`. `/alerts` and `/alerts-retro` render a **page-local fixture array**; `/console` renders a **mock module** and is **unprotected**.
> **6.2 Seven frontend integration groups.** IG1 alert list (`GET /api/v1/alerts`) · IG2 alert stream (**root** `ws /ws/alerts`) · IG3 semantic search · IG4 readiness + model status (two endpoints) · IG5 health + system info (two endpoints) · IG6 Copilot · IG7 authentication (four endpoints, bearer + cookie-refresh). **A group is not an endpoint**, and the group count is **not** the capability-row count.
> **6.3 WebSocket.** Root `/ws/alerts` — `api/ws/alerts.py:66`, mounted without prefix at `main.py:181`. `/api/v1/ws/alerts` — `api/v1/websocket.py:103`, included via `router.py:13,28`, mounted under prefix at `main.py:180`; **not** the path the hook uses. Static wiring only.
> **6.4 Current journey.** `/ops` → summary list → websocket updates → client-side filter → select → summary fields. **Ends at feed view, filter, selection.**
> **6.5 Target journey (reconstructed).** Queue → filter → select → detail with permitted raw-event data → disposition → assignment → appended comment → attributable audit → per-alert history. **Nothing past selection is reachable.**
> **6.6 Data honesty.** `/alerts` and `/alerts-retro` render an in-module array; `/console` renders a mock module without authentication; the console's raw-packet block is composed in the UI; its action button raises a browser alert and performs no request; the Dashboard's four KPI cards are static `"—"` placeholders, while its health, version and JSON configuration panels are real responses.
>
> ## H §7 FR register — 23 recovered subjects, 20 unknown IDs
>
> **All priority, phase, status and DEC-association values are Proposed/Reconstructed. No proposal is an approval. No FR→DEC association is historical** (see 7.2).
>
> | FR | Recovered subject | Statement (reconstructed) | Pri. | Phase | Baseline status | Testable reconstructed acceptance criteria | DEC linkage (all reconstructed) | CAP |
> |---|---|---|---|---|---|---|---|---|
> | FR-001 | Tenant-scoped alert queue data/list | The queue lists only the caller tenant's alerts, paginated and bounded. | P0 | S1 | PARTIAL | `GET /alerts` returns only caller-tenant rows; pagination bounded; `total` equals the filtered count. | **No recovered direct linkage.** Proposed at most as R1-membership context (DEC-023). | CAP-003 |
> | FR-002 | Alert filtering | Supported filters narrow results exactly. | P0 | S1 | PARTIAL | Each supported filter narrows exactly; unknown filter values rejected rather than silently ignored. | **No recovered direct linkage.** Proposed: DEC-014 if search strategy covers filtering. | CAP-003 |
> | FR-003 | Tenant-safe detail incl. safe related raw-event handling | Detail, including related raw-event data, is safe across tenants. | P0 | S0 | PARTIAL (gap) | Same-tenant detail returns permitted ordinary fields; the related raw event is fetched with a caller-tenant predicate; the raw payload is separately permissioned; a deliberately cross-linked alert/raw-event pair never exposes the foreign payload and does not produce an unhandled 500. | **No recovered direct linkage.** *Proposed only:* DEC-005 for the raw-payload permissioning sub-question. **Not** DEC-010 or DEC-024. | CAP-004 |
> | FR-004 | Disposition under explicit lifecycle transition policy | Dispositions follow an explicit transition policy. | P0 | S2 | PARTIAL | Only transitions permitted by the approved DEC-008 graph succeed; illegal or no-op transitions return conflict; reopening requires a reason and clears stale `closed_at`. | DEC-008 — **supported by subject wording** (lifecycle transition graph and reopen). | CAP-005 |
> | FR-005 | Assignment policy | Assignment follows a policy, not a free field write. | P0 | S2 | PARTIAL | Assignee must be active and in the caller's tenant; cross-tenant, unknown and inactive assignees rejected; who may assign whom follows the approved role model. | DEC-027 — **supported** (assignment policy). DEC-005 — proposed for the role-model half. | CAP-006 |
> | FR-006 | Append-only analyst comments | Analyst commentary is append-only. | P0 | S2 | ABSENT | Each comment immutable with author and timestamp; later comments do not overwrite earlier; existing history cannot be edited in place. | DEC-026 — **supported** (notes/comments model). | CAP-007 |
> | FR-009 | Reproducible severity provenance incl. post-score escalation | Severity is reproducible and escalation evidence distinguishable. | P0 | S2 | PARTIAL | Persist base score, origin, ordered reasons, scorer version, escalation evidence, rule-set version, policy reference, final score/band, `scored_at`; recomputation reproduces the stored band; escalation evidence distinct from base reasons. | DEC-024 — **supported** (severity provenance and explanation contract). | CAP-014 |
> | FR-010 | Documented canonical single-event intake contract | One canonical single-event intake contract is documented. | P0 | S0 | **PARTIAL** | Publish one contract covering headers, envelope, nested payload requirements, timestamp semantics, tenant derivation, correlation semantics; conflicting body-supplied tenant rejected, not silently ignored. | DEC-002 and DEC-006 — **supported** (canonical intake route/adapter; canonical event schema and vocabulary). | CAP-009 |
> | FR-011 | Durable intake acceptance and observable operation state | Acceptance is durable and its state observable. | P0 | S0 | ABSENT | Every response leaving a durable raw event returns a stable operation reference; operation state queryable; a rejected request creates no operation. | DEC-025 — **supported** (acceptance/status policy). | CAP-011 |
> | FR-014 | IOC relationship persistence integrity | IOC persistence never discards an alert or falsely completes processing. | P0 | S2 | PARTIAL | Under an injected IOC conflict, valid alert and IOC relationships are preserved; duplicate/conflicting IOC rows never silently discard the alert; failure reported and recoverable. | **No recovered direct linkage.** *Proposed at most:* DEC-025 for the persistence/status interaction. | CAP-012 |
> | FR-015 | Occurrence count and window visible to analyst | Both the occurrence count and its window are visible. | P1 | S2 | PARTIAL | Detail or feed displays the occurrence count **and** the observation window; the window matches the dedup bucket actually used; the count is monotonic across duplicates. | **No recovered direct DEC linkage.** (Not DEC-013.) | CAP-013 |
> | FR-025 | Decision workflow reachable from actual queue/detail UI | The permitted decision workflow is reachable through real UI and real APIs. | P0 | S3 | UNWIRED | From a live queue row an authorized analyst completes the permitted disposition, assignment and comment actions against real APIs; loading, empty, populated, error/retry, conflict and terminal states defined; no inert control. | **No recovered direct linkage.** *Proposed:* DEC-008, DEC-026, DEC-027 for the underlying policies. | CAP-003, 004, 005, 006, 007, 008 |
> | FR-026 | Queue is data-driven, not fixture-backed | The designated canonical queue renders backend data. | P0 | S3 | **PARTIAL — canonical route designation unresolved** | *Scope, narrowly:* after the maintainer designates the canonical queue route(s), those routes render backend queue data and never page-local fixtures or mock data. Conversion of every legacy or mock route is **not** required unless the maintainer chooses that scope. `/ops` already satisfies this; `/alerts` and `/alerts-retro` and `/console` do not. **Missing detail or decision workflow is not FR-026 evidence** — that is FR-025 and FR-003–006. | **No recovered direct linkage.** | CAP-003 |
> | FR-028 | Full RBAC / default-deny authorization | Every action has an explicit role decision with deny by default. | P0 | S0 | ABSENT | Every mutating route and sensitive read has an explicit role decision; unlisted actions deny; UI affordances match server authorization. | DEC-005 — **supported** (human RBAC/role model). | CAP-002 |
> | FR-029 | Attributable audit of decisions | Decisions are attributable. | P0 | S3 | ABSENT | Each decision writes an audit record with actor, tenant, action, resource, timestamp, correlation; no secrets or raw payload bodies in audit metadata. | DEC-016 — **supported** (audit scope and attribution durability). | CAP-008 |
> | FR-030 | Public registration cannot mint privileged accounts | Public registration cannot create privileged accounts. | P0 | S0 | ABSENT | No public path creates admin or lead; the first administrator arrives only through the approved bootstrap. | DEC-004 — **supported** (onboarding/bootstrap/invitations). DEC-005 proposed. | CAP-001, CAP-025 |
> | FR-034 | Per-alert read-only decision history (conditional on DEC-016) | One alert's decision history is readable, read-only. | P1 | S3 iff DEC-016 = A | ABSENT | Authorized analyst/lead/admin can read one alert's history; `readonly` denied; no tenant-wide search or export implied. | DEC-016 — **supported and explicitly conditional.** | CAP-008 |
> | FR-036 | Idempotent intake retries | Retries are idempotent. | P0 | S0 | PARTIAL | Same key + same payload replays the stored result; same key + different payload conflicts; concurrent duplicates resolve atomically; content hash is not default identity. | DEC-025 — **supported** (idempotency policy). | CAP-009, CAP-011 |
> | FR-037 | Session and refresh correctness incl. inactive-user rejection | Refresh is correct, including inactive users. | P0 | S0 | PARTIAL | Refresh rejects inactive/deleted users; public failures do not distinguish expired from invalid tokens. | **No recovered direct linkage.** DEC-030 appears only as a **tentative candidate** for refresh-token policy — not historically approved. | CAP-001 |
> | FR-038 | Secure first-tenant/administrator bootstrap | First tenant and administrator are bootstrapped securely. | P0 | S0 | ABSENT | Out-of-band, single-use, non-static credentials; audited and recoverable; never a public registration path. | DEC-004 — **supported** (bootstrap). | CAP-001 |
> | FR-039 | Tenant-scoped invitation lifecycle | Invitations have a full lifecycle. | P0 | S0 | ABSENT | Invite → accept → active; single use; expiry; revocation before acceptance; roles restricted to grantable set; each step audited. | DEC-004 — **supported** (invitations). | CAP-001 |
> | FR-040 | Distinct least-privilege integration identity | Integration identity is distinct and least-privilege. | P0 | S0 | ABSENT | Non-human principal with own credential, tenant binding, ingest-only scope, rotation, revocation, audit attribution

**Corrigendum (consistency check 6).** In the already-emitted **D.5** table, the value cell of *Rows with mounted interaction/subflow evidence* reads **5**, while its own enumeration lists seven rows and H §5.2 lists seven. **That numeral is withdrawn.** Corrected cell: **no aggregate asserted — seven rows enumerated, each qualified, none counted as a complete workflow.** The measure is named exactly **"Mounted user-facing interaction/subflow evidence"** and is never used as a workflow-completeness count. Logged below as **A-42**.

**A.6 (continued)**

| ID | Correction |
|---|---|
| **A-42** | D.5 aggregate cell corrected to *no aggregate asserted* (seven qualified rows). The withdrawn "4 complete workflows" number is not replaced by any other completeness count. H §5.2 retains seven as an **enumeration**, not a completeness measure. |

---

### H §7 (continued)

| FR | Recovered subject | Statement (reconstructed) | Pri. | Phase | Baseline status | Testable reconstructed acceptance criteria | DEC linkage (all reconstructed) | CAP |
|---|---|---|---|---|---|---|---|---|
| FR-040 | Distinct least-privilege integration identity | Integration identity is distinct and least-privilege. | P0 | S0 | ABSENT | Non-human principal with own credential, tenant binding, ingest-only scope, rotation, revocation and audit attribution; no human role doubles as an ingest principal; revocation takes effect on the next request. | DEC-005 — **supported by subject wording** (distinct integration identity); reconstructed association only. | CAP-025 |
| FR-042 | Processing completion invariant | A processing attempt is not recorded as finished when a required persistence stage failed, and no alert is silently discarded. | P0 | S0 | **ABSENT — invariant not enforced** | Under an injected IOC `IntegrityError`, the raw event does **not** end in `completed` and the alert is preserved (`services/v2_persist.py:148-157`, `workers/tasks/ingest.py:223`); a failed post-commit side effect is recorded without falsely signalling core failure (`workers/tasks/ingest.py:52-110`); every terminal state maps to a real outcome. | **No recovered direct DEC linkage.** DEC-025 is a *proposed* association for the status-policy surface only, not a recovered mapping. | CAP-009, CAP-011, CAP-012 |

> **H §7.1 — The remaining 20 FR slots are unknown, not defined requirements.** No subject, priority, phase, status, criterion, dependency or DEC linkage is recoverable for them. Reserving a slot is **not** defining a requirement, and none is counted in R1.

| Unknown FR IDs (20) | Subject | Criteria | DEC linkage | CAP mapping |
|---|---|---|---|---|
| FR-007, FR-008, FR-012, FR-013, FR-016, FR-017, FR-018, FR-019, FR-020, FR-021, FR-022, FR-023, FR-024, FR-027, FR-031, FR-032, FR-033, FR-035, FR-041, FR-043 | **Unknown — not recovered in this package/session** | none recorded | **No recovered direct linkage** | none assigned |

> **H §7.2 — Grading of every FR→DEC association (all proposed/reconstructed, none historical).** Because the historical crosswalk is **not recoverable**, no link below is an original mapping. Grade **S** = reconstructed association supported by surviving DEC subject wording; **P** = proposed only, no recovered direct linkage; **N** = no recovered direct linkage, no proposal asserted.

| Grade | Links |
|---|---|
| **S** (subject wording supports the *association*, not its historicity) | FR-004↔DEC-008 · FR-005↔DEC-027 · FR-006↔DEC-026 · FR-009↔DEC-024 · FR-010↔DEC-002/DEC-006 · FR-011↔DEC-025 · FR-028↔DEC-005 · FR-029↔DEC-016 · FR-030↔DEC-004 · FR-034↔DEC-016 (conditional) · FR-036↔DEC-025 · FR-038↔DEC-004 · FR-039↔DEC-004 · FR-040↔DEC-005 |
| **P** (proposed only) | FR-001↔DEC-023 · FR-002↔DEC-014 · FR-003↔DEC-005 (raw-payload permissioning sub-question only) · FR-005↔DEC-005 (role-model half) · FR-014↔DEC-025 · FR-025↔DEC-008/DEC-026/DEC-027 · FR-042↔DEC-025 |
| **N** (no recovered direct linkage) | FR-003 (as a whole) · FR-014 (as a whole) · FR-015 · FR-026 · FR-037 · FR-042 (as a whole) |
| **Tentative** | FR-037↔DEC-030 — a **tentative candidate** for refresh-token policy only; not a recovered linkage, not historically approved. |

> **Three known mismatches, corrected here and nowhere reinstated:**
> - **FR-015 ↔ DEC-013 — removed.** DEC-013 concerns committed enrichment providers; **no recovered direct DEC linkage** exists for the occurrence-count/window requirement.
> - **FR-003 ↔ DEC-010 and DEC-024 — removed.** Copilot egress and severity provenance do not evidence a bearing on raw-event privacy. **FR-003 ↔ DEC-005** is retained only as a **proposed** association for the raw-payload permissioning sub-question, which the surviving DEC-005 wording does raise as a sub-question; even that is not a recovered mapping.
> - **FR-037 ↔ DEC-005 — removed.** DEC-030 appears only as a **tentative** refresh-token candidate; otherwise **no recovered direct DEC linkage**.
>
> Review outcome for the remaining links: FR-001, FR-002, FR-014, FR-025 and FR-042 were downgraded from unqualified mappings to **P/N**; FR-026 was left at **N**; no new plausible-looking link was added. Where a subject match was absent, "no recovered direct DEC linkage" was preferred over invention.

> **H §7.3 — Register accounting and unresolved conflicts (standalone copy).**

| Item | Value |
|---|---|
| FR slots | **43** = **23 recovered subjects** + **20 unknown IDs** |
| Recovered subjects (23, provisional ID set) | FR-001, 002, 003, 004, 005, 006, 009, 010, 011, 014, 015, 025, 026, 028, 029, 030, 034, 036, 037, 038, 039, 040, 042 |
| Unknown IDs (20) | FR-007, 008, 012, 013, 016, 017, 018, 019, 020, 021, 022, 023, 024, 027, 031, 032, 033, 035, 041, 043 |
| R1 | **23 provisional IDs**; **22** if DEC-016 defers FR-034 |
| Conflict R1 | **19** (fourth-pass `:320`, "10 Open + 19 Proposed = 29; 0 Approved" is the DEC arithmetic, while `:320` carries the 19-item R1 claim) vs **23** (sixth-pass §3.3, `:213-236`). **Unresolved.** The 19-claim supplies **no membership list**; the 23 IDs are a **provisional set**, not recovered v0.4 membership. |
| FR-034 | Conditional on DEC-016; not settled here. |
| FR-014 / FR-042 | **Both retained, never merged or renumbered.** FR-014 is the narrower IOC-persistence integrity gap; FR-042 is the broader processing-completion invariant. |
| ID guardrail | v0.5 ID reassignments were **not inherited** for FR-005, 006, 015, 025, 026, 028, 030 or DEC-004, 005, 008, 010, 023, 024, 027, 029. Guardrail only; no reassignment applied. |
| Not recovered | Original FR wording, options, priorities, owners, approvals and the historical FR→DEC crosswalk. |

---

### H §8 NFR register (Reconstructed / Proposed)

> All NFR IDs below are **reconstructed working labels**, not recovered historical IDs. Every requirement, measurement method and gate classification is **Proposed**. **No numeric target, service level, availability figure, latency/throughput figure, retention period or date is asserted: all targets are `TBD` (DEC-017).** Owner and approver are `TBD — not assigned`. E3 and E5 are **none** in this package, so the "verification method" column states what evidence *would be required*, not evidence obtained.

| NFR | Quality attribute | Requirement (Proposed) | Measurement / verification method (Proposed) | Target | Phase | Gate |
|---|---|---|---|---|---|---|
| NFR-001 | Tenant isolation and access-control failure behaviour | Every read and write returns only the caller tenant's data; cross-tenant and unauthorized attempts fail closed and are indistinguishable from missing resources where the API policy requires it. | Adversarial DB-level test that deliberately cross-links an alert to a foreign raw event and proves the endpoint returns neither the foreign payload nor an unhandled 500; plus a default-deny route audit. | **TBD** | S0 | **Hard R1 gate** |
| NFR-002 | Worker/enrichment partial failure and recovery | A lost claim, failed publish or provider error leaves a durable, reconcilable state; no silent outcome loss and no stale outcome overwrite. | Worker/broker recovery test over the outbox, claim fencing and lease release; DB-backed reconciliation sweep exercised with an intentionally lost worker. | **TBD** | S1 | **Hard R1 gate** |
| NFR-003 | API and UI error-state behaviour | Loading, empty, populated, error/retry, conflict and terminal states are defined and truthful for the analyst flow; no fixture, mock or client-generated value is presented as backend data. | Frontend workflow test over the mounted queue-to-detail path plus API contract tests for every error class. | **TBD** | S1 | **Hard R1 gate** |
| NFR-004 | Intake durability, retry safety and idempotency | Acceptance is durable; the same identity with the same payload replays one logical result; the same identity with a different payload conflicts; concurrent duplicates resolve atomically. | Contract and API/database integration tests over acceptance, status and retry; boundary defined from HTTP acceptance through the terminal processing state. | **TBD** | S0 | **Hard R1 gate** |
| NFR-005 | Audit-event reliability, access control and data minimisation | Decision events are attributable, append-only, access-controlled and free of secrets and raw payload bodies. | Audit-writer integration test plus an access-control test over the audit read surface; minimisation check on stored metadata. | **TBD** | S2 | **Hard R1 gate** (if audit in R1 per DEC-016) |
| NFR-006 | Privacy, retention and deletion | Retention, deletion, export and offboarding policy applies uniformly; periods and scope are `TBD` pending DEC-015. | Policy-conformance test once DEC-015 is maintainer-decided; no period asserted here. | **TBD — DEC-015** | Later | Operational maturity |
| NFR-007 | Performance and capacity | Measurement boundaries are defined for intake, processing, enrichment and analyst reads; **all numeric targets TBD (DEC-017)**. | Load measurement at the defined boundaries; no value asserted here. | **TBD — DEC-017** | Later | Operational maturity |
| NFR-008 | Accessibility and usability of the MVP analyst flow | The queue-to-decision path is operable by keyboard and exposes truthful states. | Accessibility audit and frontend workflow test on mounted surfaces. | **TBD** | S3 | **Hard R1 gate** for the analyst flow |
| NFR-009 | Observability / correlation across intake, processing, enrichment and analyst actions | A correlation identifier is carried across stages and analyst actions; metrics and health surfaces report truthful states. | Trace-continuity test and inspection of the exposed metrics surface; no runtime execution here. | **TBD** | S2 | Operational maturity |
| NFR-010 | Supported deployment environments and operational prerequisites | Supported environments and prerequisites are enumerated and their provisioning state is stated truthfully. | Manifest/config conformance check; a missing committed env file is recorded as a prerequisite gap, **not** as proof the stack cannot run. | **TBD — DEC-018** | S0 | Operational maturity |

> **H §8.1 Gate classification rationale.** NFR-001 to NFR-005 plus NFR-008 are hard R1 gates because they bound tenant safety, truthful states, durability and the analyst path; NFR-006, 007, 009 and 010 are later operational maturity because they depend on unapproved decisions (DEC-015, DEC-017, DEC-018). No gate is claimed passed. E3 = none; E5 = none.

---

### H §9 DEC register (30 slots — full standalone copy)

> **All rows are Reconstructed / Proposed. No row is marked Approved.** Options considered, recommendations, rationale, owners, approvers and approval dates were **not recovered in this package/session** and are recorded as `Not recovered` / `TBD — not assigned` rather than invented. "Confirmed" means only that a **subject phrase** survives in the maintainer-supplied restoration basis (`Sixth-Pass_Scope-Restoration_Prompt.md:249-270`); it does **not** mean the historical register was recovered or verified. Every FR association in the last column is **reconstructed** using the H §7.2 grades (S / P / N / Tentative).

| DEC | Recovered subject | Class | Status | Options / recommendation / owner | Reconstructed FR associations |
|---|---|---|---|---|---|
| DEC-001 | Product line / product direction | Confirmed (subject) | **Open — not approved** | Options `Not recovered`; recommendation `Not recovered`; owner `TBD — not assigned` | **N** |
| DEC-002 | Canonical intake route and compatibility adapter | Confirmed | **Open — not approved** | same | FR-010 (**S**) |
| DEC-003 | False-positive-reduction positioning / evidence | Confirmed | **Open — not approved** | same | **N** |
| DEC-004 | Tenant onboarding, bootstrap and invitations | Confirmed | **Open — not approved** | same | FR-030, FR-038, FR-039 (**S**) |
| DEC-005 | Human RBAC / role model and distinct integration identity; raw-payload access as a sub-question | Confirmed | **Open — not approved** | same | FR-028 (**S**), FR-040 (**S**); FR-005 (**P**, role-model half); FR-003 (**P**, raw-payload sub-question only). **FR-037 explicitly not linked.** |
| DEC-006 | Canonical event schema and vocabulary | Confirmed | **Open — not approved** | same | FR-010 (**S**) |
| DEC-007 | **Unknown — subject not recovered** | Unknown | **Open — not approved** | same | **N** |
| DEC-008 | Lifecycle transition graph and reopen semantics | Confirmed | **Open — not approved** | same | FR-004 (**S**); FR-025 (**P**) |
| DEC-009 | **Unknown — subject not recovered** | Unknown | **Open — not approved** | same | **N** |
| DEC-010 | Copilot scope, data egress and document upload | Confirmed | **Open — not approved** | same | **N** — **FR-003 explicitly not linked** |
| DEC-011 | **Unknown — subject not recovered** | Unknown | **Open — not approved** | same | **N** |
| DEC-012 | **Unknown — subject not recovered** | Unknown | **Open — not approved** | same | **N** |
| DEC-013 | Committed enrichment providers | Confirmed | **Open — not approved** | same | **N** — **FR-015 explicitly not linked** |
| DEC-014 | Search strategy | Confirmed | **Open — not approved** | same | FR-002 (**P**) |
| DEC-015 | Retention / deletion / export / offboarding | Confirmed | **Open — not approved** | same | **N** (NFR-006 depends on it) |
| DEC-016 | Audit scope and attribution durability | Confirmed | **Open — not approved** | Option A / Option B wording **not recovered**; owner `TBD` | FR-029 (**S**); FR-034 (**S**, **conditional**) |
| DEC-017 | Numeric NFR targets | Confirmed | **Open — not approved** | same | NFR-001…010 (**P**, targets `TBD`) |
| DEC-018 | Supported deployment / security assurance | Confirmed | **Open — not approved** | same | **N** (NFR-010 depends on it) |
| DEC-019 | **Unknown — subject not recovered** | Unknown | **Open — not approved** | same | **N** |
| DEC-020 | **Unknown — subject not recovered** | Unknown | **Open — not approved** | same | **N** |
| DEC-021 | **Unknown — subject not recovered** | Unknown | **Open — not approved** | same | **N** |
| DEC-022 | **Unknown — subject not recovered** | Unknown | **Open — not approved** | same | **N** |
| DEC-023 | R1 scope boundary | Confirmed | **Open — not approved** | same | FR-001 (**P**) |
| DEC-024 | Severity provenance and explanation contract | Confirmed | **Open — not approved** | same | FR-009 (**S**); **FR-003 explicitly not linked** |
| DEC-025 | Acceptance / status / idempotency / batch policy | Confirmed | **Open — not approved** | same | FR-011, FR-036 (**S**); FR-014, FR-042 (**P**) |
| DEC-026 | Notes / comments model | Confirmed | **Open — not approved** | same | FR-006 (**S**); FR-025 (**P**) |
| DEC-027 | Assignment policy | Confirmed | **Open — not approved** | same | FR-005 (**S**); FR-025 (**P**) |
| DEC-028 | Concurrency / conflict semantics | Confirmed | **Open — not approved** | same | **N** |
| DEC-029 | Product measures / false-positive positioning | Confirmed | **Open — not approved** | same | **N** |
| DEC-030 | Refresh-token revocation / rotation policy — **subject tentative** ("if this is the v0.4 meaning; verify it from the original register") | **Tentative** | **Open — not approved** | Options / recommendation `Not recovered`; owner `TBD` | FR-037 — **tentative candidate only**, not historically approved |

> **H §9.1 Accounting, copied in full (no pointer).**

| Class | Count | IDs |
|---|---|---|
| Subject confirmed by surviving wording | **21** | DEC-001, 002, 003, 004, 005, 006, 008, 010, 013, 014, 015, 016, 017, 018, 023, 024, 025, 026, 027, 028, 029 |
| Unknown slots | **8** | DEC-007, 009, 011, 012, 019, 020, 021, 022 |
| Tentative slot | **1** | DEC-030 |
| **Total** | **30** | 21 + 8 + 1 |
| Stray reference (excluded from all arithmetic) | **1** | **DEC-031** — appears in the fifth-pass consistency prompt as a reference to raw-event visibility; the register ends at DEC-030. **Remains stray** unless new surviving evidence establishes otherwise. |

> **H §9.2 Unresolved 29-vs-30 conflict.** The fourth-pass prompt (`:320`) records **10 Open + 19 Proposed = 29 total; 0 Approved**; the sixth-pass prompt requires a **30-row** register. **Both are reported; neither is reconciled by inference or arithmetic.** No row was added, deleted or reclassified to make a total come out. **Zero decisions are Approved** in this reconstruction, and no approval is asserted on anyone's behalf.

---

### H §10 Technical Design Questions / TRD Inputs (Proposed — not product requirements)

> Implementation mechanisms, schema details, class/function design and infrastructure choices are kept **out of the PRD body** and recorded here. Each item is an **open technical question**, not a user-visible capability, not an approved design, and not a claim about runtime behaviour. T-IDs are reconstructed labels.

| T-ID | Topic | Open technical question | Why it is TRD, not PRD | Evidence at pin |
|---|---|---|---|---|
| T-01 | Canonical intake envelope | Which fields, timestamp semantics and tenant derivation rule form the single contract? | Schema/contract mechanism; product outcome is FR-010 | `schemas/ingest.py:56-68`; `openapi.json:2136-2175` |
| T-02 | Dedup identity and occurrence window | How are fingerprint, time bucket and the observation window reconciled so FR-015's window is truthful? | Schema/policy mechanism; product outcome is FR-015 | `dedup/engine.py:20-47`; `normalized_alert.py:121` |
| T-03 | Correlation design | Are the three hard-coded rule families, the fixed 5-minute window and the 500-row scan cap the intended design, and how is `raw_event_id=None` handled downstream? | Rule-engine internals; product outcome is CAP-013 | `correlation/engine.py:47-72,86-133` |
| T-04 | Idempotency identity and key policy | Is a content hash a default identity, and how are concurrent same-identity submissions serialized? | Mechanism; product outcome is FR-036 / NFR-004 | `api/v1/ingest.py:29-38` |
| T-05 | Processing-state storage | Which state machine, attempt entity and DLQ shape support FR-011 and FR-042? | Schema; product outcome is durable observable state | `workers/tasks/ingest.py:52-110,223` |
| T-06 | IOC uniqueness scope and failure handling | Which uniqueness constraint applies, and how is `IntegrityError` handled so an alert is not discarded while processing reports finished? | Schema/transaction handling; product outcome is FR-014 / FR-042 | `services/v2_persist.py:103-108,148-157` |
| T-07 | Severity provenance storage | Where are ordered reasons, scorer version, rule-set version and post-score escalation evidence persisted? | Storage design; product outcome is FR-009 | `services/severity.py:133-180`; `services/v2_persist.py:86-101` |
| T-08 | Lifecycle transition graph and conflict semantics | Which transition table, conflict response and reopen rule implement DEC-008 / DEC-028? | Mechanism; product outcome is FR-004 | `api/v1/alerts.py:79-104` |
| T-09 | Enrichment outbox, fencing and recovery | Are the lease length, claim-token fencing, backoff ceiling and reconciliation sweep the intended design? | Worker infrastructure; product outcome is NFR-002 | `db/models/enrichment.py:130-180`; `workers/tasks/enrichment.py:185-215,295-345,375-425,485-515` |
| T-10 | Embedding model-space compatibility | Which single model/dimension contract applies to writer and query, and how is a dimension mismatch surfaced instead of silently scored `0.0`? | Model/vector infrastructure; product outcome is CAP-017 reliability | `services/embedding.py:1-13`; `workers/tasks/phase2.py:750-800`; `vector/store.py:1-60,55-90`; `api/v1/search.py:20-85` |
| T-11 | WebSocket auth, origin and tenant partitioning | Which subprotocol contract, origin policy and partitioning key are intended, and how do the root and versioned socket routes relate? | Transport design; product outcome is CAP-022 | `api/ws/alerts.py:25,66-90`; `api/v1/websocket.py:103`; `main.py:180-181`; `realtime/alerts.py:72-110,131-166,177-265` |
| T-12 | Acceptance/status operation identity | Is there a distinct operation record, or is the raw event the only state holder? | Schema; product outcome is FR-011 | `api/v1/ingest.py:29-38` |
| T-13 | Replay attempt history | Should replay append a new attempt or keep overwriting `status`, `error_message` and `processed_at`? | Schema; product outcome is attributable history | `api/v1/replay.py:16-34`; `replay/service.py:15-41` |
| T-14 | Tenant predicate placement | Where should the missing related-raw-event predicate and the unscoped investigation model be corrected? | Query/schema design; product outcome is NFR-001 | `api/v1/alerts.py:58-63`; `db/models/investigation_event.py:13-28` |
| T-15 | Deployment prerequisites | Which Compose variant is authoritative, and how is the uncommitted `docker/.env` provisioned? | Infrastructure; product outcome is NFR-010 | `docker/docker-compose*.yml`; `docs/README.md:68-78` |
| T-16 | Audit storage and append-only semantics | Which table, writer and read ACL implement DEC-016 if it is retained in R1? | Storage design; product outcome is FR-029 | `db/models/audit.py:14-26` |

---

### H §11 Proposed releases, gates and MVP criterion (Proposed — none approved, no dates)

| Phase | Proposed content | Dependency | Gate status |
|---|---|---|---|
| **S0** | NFR-001 tenant safety; documented canonical intake (FR-010); durable acceptance (FR-011); idempotency (FR-036) and completion invariant (FR-042); default-deny authorization (FR-028); registration hardening (FR-030), bootstrap (FR-038), invitations (FR-039), integration identity (FR-040); refresh correctness (FR-037). | DEC-002, 004, 005, 006, 016, 023, 025, 030 | **Open — not approved** |
| **S1** | Queue/list/filter (FR-001, 002); detail and raw-event safety (FR-003); severity provenance (FR-009); count and window (FR-015); worker recovery (NFR-002); error states (NFR-003). | DEC-014, 024, 025 | **Open — not approved** |
| **S2** | Disposition (FR-004), assignment (FR-005), append-only comments (FR-006), IOC integrity (FR-014), audit (FR-029), observability (NFR-009). | DEC-008, 016, 026, 027, 028 | **Open — not approved** |
| **S3** | Reachable decision workflow (FR-025), data-driven canonical queue (FR-026), decision history (FR-034 **iff DEC-016 retains it**), accessibility (NFR-008). | DEC-016, DEC-023, maintainer route designation | **Open — not approved** |

> **H §11.1 Conditional FR-034 carried consistently.** FR-034 appears in FR §7, DEC-016 in §9, the S3 phase above, this gate, the target journey in §6.5 and the MVP criterion below as **conditional**. Under either DEC-016 option it is **not** asserted as approved scope. R1 is **23** provisional IDs, or **22** if FR-034 is deferred; both counts are reported, neither chosen.
>
> **H §11.2 MVP criterion (Proposed only).** The MVP could be considered only when every R1 requirement has test evidence at E2/E3/E4 with multi-tenant adversarial, worker/broker recovery and frontend workflow coverage, and each hard gate in H §8 is evidenced. **No such evidence is claimed here: E3 = none, E5 = none.** No milestone is passed, no gate is cleared, and no dates or numeric targets are set.

---

### H §12 Evidence ledger, assumptions, risks, constraints, open questions and traceability (end of standalone H)

> **H §12.1 Evidence ledger (E1–E5).**

| Level | Meaning | What this package records |
|---|---|---|
| **E1** | Static source read at the pinned SHA | All path/line citations in this document. |
| **E2** | Test file exists | `test_e2e_ingest_pipeline.py`, `test_core_ingest_status.py`, worker DB, enrichment recovery/migration/parity and real-broker test files exist. **Existence only.** |
| **E3** | Executed locally | **none** |
| **E4** | CI run/job/step | Run **`43737361435`** at the pin. |
| **E5** | Runtime behaviour | **none** |

> **H §12.2 CI step conclusions at the pin (copied in full).** Arena observed step conclusions and durations; per-test counts are **reviewer-supplied**, not independently observed.

| Step | Conclusion | Duration | Count source |
|---|---|---|---|
| backend `pytest -q` | success | 16 s | reviewer: 207 passed / 93 skipped / 4 warnings |
| OpenAPI freshness + determinism | success | 21 s | n/a |
| Worker DB session tests | success | 8 s | reviewer: 22 / 2 |
| Enrichment recovery + migration + parity | success | 35 s | reviewer: 51 / 3 |
| REAL broker integration (`continue-on-error: true`) | success | 47 s | reviewer: 8 / 1 — **informational, not a gate** |
| frontend `npm run test` | success | 10 s | reviewer-supplied |

> `test_e2e_ingest_pipeline.py` is guarded on `RUN_E2E=1` plus a database URL, and `test_core_ingest_status.py` is guarded (`:21-26`); the general step's env supplies only `APP_ENV: test` (`ci.yml:86-88`). Neither is claimed as exercised. Per-step job logs were unreachable (blob host blocked); no further retry was made. Static inspection never establishes runtime behaviour, and no E1/E2/E4 claim here is described as tested, passing or in use.

> **H §12.3 Assumptions and provenance (copied in full).**
> - Provenance banner: **"Reconstructed predecessor; not the historical v0.3 document. Original v0.3 body was not accessible during this pass."** No historical PRD of v0.2, v0.3, v0.4 or v0.5 was recovered **in this package/session**; their absence is **not** asserted as permanent or irrevocable.
> - The evidence snapshot is a **codeload source archive (369 files, no `.git`)**. It evidences **file content only**, never commit history, Git history or review history.
> - Reconstruction basis: static reads at the pinned SHA plus maintainer-supplied prompt files (reproduction Phase-1, third-, fourth-, fifth-, sixth-pass, read-only research, Karpathy-inspired skill). Prompt files are **reconstruction basis**, not repository evidence and not the historical PRD.
> - Per-test counts are **reviewer-attributed**; step conclusions were observed separately.
> - **All FR→DEC associations are proposed/reconstructed**; the historical crosswalk is not recoverable here.
> - No product decision is Approved; no owner, approver, priority, option set or approval date is asserted as historical; no sign-off is claimed on the agent's own behalf.

> **H §12.4 Risks and confirmed code-level defects at the pin.**
> 1. IOC `IntegrityError` → `rollback()` → raw event set `completed` and committed (`services/v2_persist.py:148-157`, `workers/tasks/ingest.py:223`) — can discard an alert while reporting finishing.
> 2. Batch loop has no per-item error channel (`api/v1/ingest.py:128-176`).
> 3. Related `RawEvent` read carries no tenant predicate (`api/v1/alerts.py:58-63`); the investigation model has no tenant column (`investigation_event.py:13-28`). **Static predicate gap only** — no exploitability is claimed.
> 4. Role is stored, accepted, assigned and minted but **never consulted** by an authorization decision; registration can mint a privileged account (`schemas/auth.py:22`, `api/v1/auth.py:36-41`); refresh ignores `is_active` (`api/v1/auth.py:77-98`).
> 5. **Embedding compatibility unresolved:** query uses SentenceTransformer `all-MiniLM-L6-v2`, writer uses the configured Ollama model, the row records `model_name`, the search path demonstrates **no model-space compatibility check**, and the cosine helper returns `0.0` for unequal lengths. No live dimensions, all-zero result set or reproduced failure is claimed.
> 6. No audit writer, no comments model, no rate-limiter registration, no transition validation, no mounted detail/decision consumer.
> 7. Replay **overwrites** prior attempt state (`replay/service.py:25-33`) rather than appending history.
> 8. Dashboard KPI cards are static `"—"` placeholders while health, version and system-info JSON are real rendered responses.
> 9. CAP-026: no committed `docker/.env` in the snapshot; **does not prove the stack cannot run**.
> 10. Documentation contradictions: `docs/README.md:30` calls `openapi.json` stale/not-UTF-8 while `ci.yml:89-98` byte-enforces it; `docs/README.md:68` lists API-01 as planned though `backend/scripts/export_openapi.py` exists; `INGEST_RULES.md` is aspirational; `INGEST_GUARDRAILS.md` is 0 bytes.

> **H §12.5 Constraints, terminology and exclusion list (copied in full).**
> - Read-only at one pinned SHA; no writes, commits, branches, PRs, issues, releases, workflow runs, settings or secret changes; no tests, migrations, startup, Compose, containers, DB, Redis, Celery workers or external providers; **E3 = none, E5 = none**.
> - Evidence vocabulary E1–E5 only; absence statements are tied to bounded searches; every material claim carries a path/line at the pin; static inspection never establishes runtime behaviour.
> - **Kept out of the PRD:** invented customers, segments, pricing, revenue, certifications, regulatory duties, threat coverage, service levels, availability, latency/throughput, retention periods and dates. Numeric targets are `TBD`. Mechanisms and schema live in H §10, not in product requirements. The product is **not** described as autonomous; model output is input to a human decision.
> - Terminology: the method is **Karpathy-inspired**; the skills repository is **community-maintained and not endorsed**; nothing is "Karpathy-approved"; no skill files were installed or copied.
> - Banned capability wording is not used: "working", "production-ready", "fully tenant-safe", unqualified "real-time", "AI classification", "analyst-ready", "complete" (as a capability claim), "automated response", "enterprise-grade". "Complete" is used only in the reconstruction sense of recording what is known **and unknown**.
> - No model, schema, UI label, component, helper, test or generated file is presented as a user-visible capability without tracing its active call path and consumer.
> - Version boundary: no v0.4/v0.5/v0.6 document is generated, and this reconstruction is never presented as recovered v0.3/v0.4. No PR. No fourth pass. No approval asserted.

> **H §12.6 Open questions (standalone list).** U1 R1 19 vs 23 · U2 DEC-016 retains per-alert history (hence FR-034) · U3 canonical queue route designation (FR-026) · U4 whether every legacy/mock queue-like page must become a product queue · U5 DEC register 29 vs 30 · U6 DEC-030 subject · U7 DEC-031 disposition · U8 raw-payload permission policy · U9 embedding model-space and dimension policy · U10 occurrence-count observation-window policy · U11 correlation scope (rule-based vs broader) · U12 replay attempt-history policy · U13 CAP-026 env provisioning. **All remain maintainer-owned and unresolved.**

> **H §12.7 Traceability tables (copied in full — no cross-document pointers).**

| FR | CAP | DEC grade |
|---|---|---|
| FR-001 | CAP-003 | P (DEC-023) |
| FR-002 | CAP-003 | P (DEC-014) |
| FR-003 | CAP-004 | **N**; P sub-question DEC-005 only |
| FR-004 | CAP-005 | S (DEC-008) |
| FR-005 | CAP-006 | S (DEC-027); P (DEC-005 half) |
| FR-006 | CAP-007 | S (DEC-026) |
| FR-009 | CAP-014 | S (DEC-024) |
| FR-010 | CAP-009 | S (DEC-002, 006) |
| FR-011 | CAP-011 | S (DEC-025) |
| FR-014 | CAP-012 | **N**; P (DEC-025) |
| FR-015 | CAP-013 | **N — no recovered direct DEC linkage** |
| FR-025 | CAP-003/004/005/006/007/008 | **N**; P (DEC-008, 026, 027) |
| FR-026 | CAP-003 | **N** |
| FR-028 | CAP-002 | S (DEC-005) |
| FR-029 | CAP-008 | S (DEC-016) |
| FR-030 | CAP-001, CAP-025 | S (DEC-004) |
| FR-034 | CAP-008 | S (DEC-016), **conditional** |
| FR-036 | CAP-009, CAP-011 | S (DEC-025) |
| FR-037 | CAP-001 | **N**; DEC-030 tentative candidate only |
| FR-038 | CAP-001 | S (DEC-004) |
| FR-039 | CAP-001 | S (DEC-004) |
| FR-040 | CAP-025 | S (DEC-005) |
| FR-042 | CAP-009, CAP-011, CAP-012 | **N**; P (DEC-025) |

| CAP | Mounted consumer / integration group | Frontend wired |
|---|---|---|
| CAP-001 | IG7 auth | yes (login/session only) |
| CAP-003 | IG1 + IG2 `/ops` | yes |
| CAP-013 | `duplicate_count` → `feedUtils.ts:17` → `OperationalDashboard.tsx:423,480` | yes (count only) |
| CAP-017 | IG3 `/search` | yes (query/render only) |
| CAP-018 | IG6 `Layout.tsx:5,72` | yes (request/response only) |
| CAP-022 | IG2 root `/ws/alerts` | yes (static wiring) |
| CAP-023 | IG4 + IG5 `/status`, `/` | yes (viewing only) |
| CAP-026 | `/metrics` only, no UI consumer | no |

**End of standalone H.**

---

## I. Maintainer decision register — open, none Approved

| ID | Decision required | Why it cannot be settled here | Status | Owner / approver |
|---|---|---|---|---|
| D-01 | R1 membership: 19 or 23 | The 19-claim has no membership list; the 23 IDs are a provisional set | **Open — not approved** | `TBD — not assigned` |
| D-02 | DEC register size: 29 or 30 | Conflicting surviving statements; no recovered register | **Open — not approved** | `TBD` |
| D-03 | DEC-016 Option A / B (per-alert history in R1) | Option wording not recovered | **Open — not approved** | `TBD` |
| D-04 | Canonical queue route designation (FR-026) | Not established by surviving evidence | **Open — not approved** | `TBD` |
| D-05 | Whether all legacy/mock queue-like pages must become product queues | Proposed scope choice, not recovered scope | **Open — not approved** | `TBD` |
| D-06 | DEC-030 subject and refresh-token policy | Tentative wording only | **Open — not approved** | `TBD` |
| D-07 | DEC-031 disposition | Stray reference; no recovered slot | **Open — not approved** | `TBD` |
| D-08 | Raw-payload access permission | DEC-005 sub-question; no recovered answer | **Open — not approved** | `TBD` |
| D-09 | Embedding model-space / dimension policy | No compatibility check in the search path; no runtime evidence | **Open — not approved** | `TBD` |
| D-10 | Occurrence-count observation-window policy | Count is rendered; window behaviour not established as implemented | **Open — not approved** | `TBD` |
| D-11 | Correlation scope (rule-based and limited vs broader) | Three hard-coded families at a fixed window exist; no product decision recovered | **Open — not approved** | `TBD` |
| D-12 | Replay attempt-history policy | Implementation overwrites prior attempt state | **Open — not approved** | `TBD` |
| D-13 | CAP-026 env provisioning and authoritative Compose variant | Four variants plus a `.bak`; no committed `docker/.env` | **Open — not approved** | `TBD` |

> **No product decision is marked Approved. No sign-off is claimed on the agent's own behalf.** Options, recommendations, owners, approval dates and historical statuses were **not recovered in this package/session** and are not invented.

---

## J. Self-audit, reconciliation tables and final consistency checks

> **J.1 The ten final consistency checks.**

| # | Check | Result |
|---|---|---|
| 1 | Stable CAP IDs and original meanings undrifted | **Checked.** CAP-001…026 unchanged; no merge, split, deletion or renumbering (A-7 / D.4 / H §5). |
| 2 | CAP-012 and CAP-013 correctly separated | **Checked.** CAP-012 = normalization, IOC extraction/persistence; CAP-013 = dedup + occurrence count/persistence + **correlation**. Correlation evidence added at `correlation/engine.py:47-72,86-133` and marked **rule-based and limited** (three families, fixed 5-minute window, 500-row cap, `raw_event_id=None`), **not** a general-purpose correlation platform. Count rendered; **window behaviour not established as implemented**. |
| 3 | Replay not mapped to CAP-016 | **Checked.** Removed from CAP-016 evidence, description, sub-facts and D.7 crosswalk. Recorded as a **cross-cutting observation with no CAP ID** (D.8 / H §5.6): resets raw-event state at `replay/service.py:25-33`, dispatches `dispatch_ingest_pipeline` — the **ingest** pipeline, not enrichment. |
| 4 | CAP-016 evidence includes worker retry/recovery | **Checked.** `enrichment/dispatcher.py:1-20`; `db/models/enrichment.py:130-180`; `workers/tasks/enrichment.py:185-215,295-345,375-425,485-515`. Durable retry intent **in the DB transaction**; backoff persisted in `available_at`; **claim-token fencing** blocks stale outcome writes; worker-loss recovery is **database-backed via the outbox sweep**. **No live broker delivery or executed recovery claimed.** |
| 5 | Route-pattern / page-component / integration-group counts not conflated | **Checked.** **8 URL route patterns**; **7 distinct page components** (`/alerts` + `/alerts-retro` share `AlertsPage`); **7 frontend integration groups** IG1–IG7, each possibly several endpoints or auth methods. "Seven URL routes" and "seven API paths" withdrawn. |
| 6 | No mounted interaction described as a complete workflow | **Checked.** "4 complete workflows" withdrawn; D.5 aggregate corrected (A-42) to **no aggregate asserted**. Qualifications retained for CAP-001 (not full lifecycle), CAP-017 (not relevance/ranking), CAP-018 (model availability unverified), CAP-023 (not platform runtime verification), plus CAP-003/013/022. **End-to-end queue→decision = 0 of 1.** |
| 7 | FR→DEC associations reconstructed; three mismatches fixed | **Checked.** All links graded S/P/N/Tentative and labelled non-historical (H §7.2). FR-015↔DEC-013, FR-003↔DEC-010/024, FR-037↔DEC-005 removed; FR-003↔DEC-005 proposed-only for the raw-payload sub-question; FR-037↔DEC-030 tentative only. Remaining links reviewed and downgraded where plausible-only. |
| 8 | Primary status totals still 26 | **Checked.** 7 + 0 + 11 + 1 + 6 + 1 = **26** (D.4). Backend 19 yes / 7 no; frontend wired 7; runtime verified **0/26**. |
| 9 | No unsupported runtime/test/migration/production claims | **Checked.** E3 = none, E5 = none; CI conclusions are E4 with reviewer-supplied counts; no "tested/passed/works" on E1/E2/E4; CAP-026 absence narrowed; CAP-017 risk stated without live dimensions, all-zero scores or reproduced failure. |
| 10 | Evidence SHA exact | **Checked.** `ebbe25b1eb8f8b2648921cb6d5c19f4630ac89fd` throughout; no `main`, no other branch, no later checkout, no cached copy as evidence. |

> **J.2 Reconciliation tables.**

| Table | Reconciled result |
|---|---|
| CAP-012 / CAP-013 | Correlation moved **out of** any CAP-012 attribution and **into** CAP-013 with explicit evidence. CAP-012 unchanged. No status change to either row. |
| Replay / CAP-016 | CAP-016 = enrichment dispatch, retry, durable outbox, recovery only. Replay = D.8 cross-cutting observation, **no CAP ID**, not a crosswalk row target. |
| Route counts | 8 patterns (`/`, `/login`, `/alerts`, `/alerts-retro`, `/search`, `/status`, `/ops`, `/console`; `*` is a redirect) · 7 components · 7 IG groups. |
| WebSocket routes | Root `/ws/alerts` (`api/ws/alerts.py:66`, `main.py:181` no prefix) = frontend hook target; `/api/v1/ws/alerts` (`api/v1/websocket.py:103` via `router.py:13,28`, `main.py:180` prefix) = separate versioned route. Static wiring only. |
| Dashboard | Health `status` + `version` rendered in Platform Status; fetched system info rendered as `JSON.stringify(info, null, 2)` in Configuration; four KPI cards are static `"—"` placeholders. Prior "fetches but does not render" withdrawn. |
| CAP-017 | Query `all-MiniLM-L6-v2`; writer `settings.ollama_embed_model`; `model_name` stored; **no demonstrated model-space compatibility**; cosine returns `0.0` on unequal lengths. No observed dimensions / all-zero / reproduced failure. |
| CAP-014 / 020 / 022 / 026 | Citations added: `severity.py:133-180`, `v2_persist.py:86-101`; `cases/repository.py:19-49`; `realtime/alerts.py:72-110,131-166,177-265`, `tasks/ingest.py:52-110`, `useAlertsStream.ts:174-190`, `api/ws/alerts.py:66-90`, `main.py:180-181`. CAP-026 limited to manifests + env references; missing `.env` ≠ cannot run. |
| DEC accounting | 21 confirmed + 8 unknown + 1 tentative = **30**; DEC-031 stray; 29-vs-30 unresolved; **0 Approved**. |
| FR accounting | 43 slots = 23 recovered + 20 unknown; R1 23 provisional / 22 if FR-034 deferred; 19-vs-23 unresolved; FR-014 ≠ FR-042. |
| Correction history | A.1–A.5 retained; A.6 (A-31…A-42) appended; A.7 confirms no primary status change; two transient off-pin reads disclosed in A-41 and re-run at the pin. |

> **J.3 Banned-wording and honesty scan.** No capability is described as working, production-ready, fully tenant-safe, unqualified real-time, AI classification, analyst-ready, complete, automated response or enterprise-grade. "Working" appears only in the fixed phrase *provisional working set* for ID accounting (not a runtime claim). No component, helper, model or schema is presented as user-visible capability without an active call path and consumer. No sign-off is claimed. No historical v0.3/v0.4/v0.5/v0.6 document is presented as recovered.

---

## 2. Corrections applied (concise list)

1. **CAP-012 / CAP-013 boundary restored** — correlation returned to CAP-013 with `correlation/engine.py:47-72,86-133` evidence; explicitly **rule-based and limited**; count rendered, window behaviour **not established**. Primary statuses unchanged.
2. **Raw-event replay separated from CAP-016** — removed from evidence, description, sub-facts and crosswalk; documented as a cross-cutting observation with **no new CAP ID** (`api/v1/replay.py:16-34`, `replay/service.py:15-41`), described as ingest-pipeline re-dispatch, not enrichment dispatch.
3. **CAP-016 worker evidence added** — dispatcher, outbox model and four worker ranges; durable in-transaction retry, persisted backoff, claim-token fencing, database-backed outbox recovery; **no live broker or executed recovery claim**.
4. **Route/integration counts corrected** — **8 URL route patterns**, **7 page components** (`/alerts` + `/alerts-retro` share `AlertsPage`), **7 frontend integration groups** IG1–IG7; groups ≠ endpoints.
5. **Workflow-completion metric replaced** — "4 complete workflows" withdrawn; exact measure **"Mounted user-facing interaction/subflow evidence"** with per-row qualifications; **no aggregate asserted** (D.5 cell corrigendum A-42); **0 of 1** queue→decision retained.
6. **CAP-023 Dashboard corrected** — health/version and fetched system-info JSON **are rendered**; only the four KPI cards are static placeholders; prior "fetches but does not render" withdrawn.
7. **CAP-017 embedding risk sharpened** — query/writer model distinction, stored `model_name`, no demonstrated model-space compatibility, cosine `0.0` on unequal lengths; no dimension/all-zero/runtime-failure claim.
8. **FR→DEC traceability repaired** — every association labelled **proposed/reconstructed**; FR-015↔DEC-013, FR-003↔DEC-010/024, FR-037↔DEC-005 removed; FR-003↔DEC-005 proposed-only for the raw-payload sub-question; FR-037↔DEC-030 tentative only; remaining links graded and downgraded where plausible-only; 29-vs-30, 21/8/1 and DEC-031 preserved.
9. **Missing citations added** — CAP-014, CAP-020, CAP-022 (publisher, tenant partitioning, relay, producer, frontend hook, ws route, main.py), with root vs versioned socket paths kept distinct; CAP-026 narrowed to manifest/env evidence.
10. **Final consistency checks applied** — CAP IDs undrifted; totals still **26**; E3/E5 = none; no unsupported runtime/test/migration/production claims; SHA exact; process disclosure of the two transient off-pin reads and their re-run at the pin.
11. **Structure preserved** — A–J, stable IDs, evidence baseline, provenance disclosures and cumulative correction history retained; no new research phase, no v0.4/v0.5/v0.6, no clarification round, no PR, no approval asserted.

---

## 3. Remaining uncertainties unresolvable from surviving evidence

- **Historical documents.** PRD v0.2/v0.3/v0.4/v0.5 bodies were **not recovered in this package/session**; the archive is a single-commit source snapshot, **not Git history**. Original wording, options, priorities, owners, approvals and the FR→DEC crosswalk remain unrecovered.
- **R1 19 vs 23.** The 19-claim has **no membership list**; 23 IDs are a provisional set. Unresolved. FR-034 makes it 22 if DEC-016 defers it.
- **DEC 29 vs 30.** Unresolved; DEC-031 remains a **stray reference**; DEC-030's subject is **tentative**.
- **DEC-016 Option A/B.** Option wording not recovered; FR-034 stays conditional across scope, matrix, milestones, gates, journeys and MVP criterion.
- **Missing identities.** 20 FR slots and 8 DEC subjects are unknown; no membership list exists for the 19-claim.
- **Canonical queue route (FR-026)** and whether every legacy/mock queue-like page must become a product queue — maintainer-owned, unresolved.
- **Raw-payload access permission** (DEC-005 sub-question); **embedding model-space/dimension policy**; **occurrence-count observation-window policy**; **correlation scope**; **replay attempt-history policy**; **CAP-026 env provisioning / authoritative Compose variant**.
- **Runtime behaviour.** E3 = none, E5 = none. No live broker delivery, executed worker recovery, WebSocket delivery, semantic-search behaviour, model availability, migration or startup was observed. Static wiring and static implementation only.
- **CI detail.** Job logs were unreachable (blocked blob host); per-test counts are **reviewer-supplied**; `test_e2e_ingest_pipeline.py` and `test_core_ingest_status.py` were guarded and are not claimed as exercised.
- **Authz gap.** The absence of a role-based authorization decision rests on a **bounded** application-code search; no exploitability, no unscoped-read completeness, and no tenant-safety guarantee is claimed.
- **Documentation contradictions** (`docs/README.md:30` vs `ci.yml:89-98`; `:68` API-01 planned vs `export_openapi.py`; aspirational `INGEST_RULES.md`; 0-byte `INGEST_GUARDRAILS.md`) remain unreconciled.
- **CI/step identity.** Run `43737361435` conclusions are E4 with reviewer-attributed counts; no independent log verification was possible.

---

## 4. Evidence SHA and read-only confirmation

**Evidence commit:** `gm-prog/socopilot` @ `ebbe25b1eb8f8b2648921cb6d5c19f4630ac89fd` — the exact and only SHA used for all repository claims. The snapshot was re-extracted from `codeload` at that SHA (369 files, **no `.git`**); `main` @ `000ae7b8` and the local checkout were **not** used as evidence. Two transient reads in this pass initially ran against the local checkout because a prior `/tmp` extraction had been discarded; the extraction was rebuilt at the pin and **every cited range was re-run against it** (content matched). This is recorded as A-41.

**No repository writes, no tests, no runtime operations.** I made no changes to `/home/user/socopilot` or any maintainer file (`git status` clean), no commits, no branches, no PRs, no issues, no releases, no workflow runs, no comments, no settings or secret changes, and no code, test, migration, CI, config or lockfile edits. I did **not** execute tests, migrations, application startup, Docker Compose, containers, databases, Redis, Celery workers, external providers or any runtime smoke check. **E3 = none; E5 = none.** No PRD v0.4/v0.5/v0.6 was generated, no broad research pass was started, no clarification round was opened, and no sign-off or approval is claimed.
