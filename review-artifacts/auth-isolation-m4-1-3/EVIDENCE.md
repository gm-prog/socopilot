# M4.1.3 -- Cross-tab token isolation and refresh-flight isolation: verification evidence

Every number below was produced by a command that was actually executed in
this workspace.  Nothing was taken from a hosted CI run: **no GitHub
Actions run exists for this change** (see "What was *not* run").

---

## 1. Refs

| Item | Value |
| --- | --- |
| Branch | `arena/53ef0fb6-socopilot` |
| Parent commit (the exact base of this change) | `d824a864d73e0589c4ff5fb7b28b57b0bec6e06e` |
| Integration ref | `86a372041929fff224534a5cff4f48be91ea6eec` (`fix/enrichment-outbox-recovery-20261108`) |
| `main` | `000ae7b8ebd96d2f187d85fe5150b5864aceb5b7` (untouched) |
| Excluded commit `c354bb325edf6e367b43fd8744d09f8736a91c5d` | not part of this branch and not part of the change |
| Change | one normal commit, parent = `d824a86` |
| Push | fast-forward to `origin/arena/53ef0fb6-socopilot`, no force-push |
| Pull request | none (none created, none merged) |

```
$ git log --oneline -3
<new commit> fix(auth): isolate the cross-tab credential and the refresh flight per principal
d824a86 fix(auth): sequence the authentication lifecycle so stale operations cannot publish
47e0798 fix(alerts): isolate tenant sessions in the UI and serialise workflow mutations
```

## 2. What changed, and why

M4.1.2 made the *order* of the authentication operations deterministic.  It
did not make the *credential* safe: the access token still lived in a single
`localStorage` entry that every tab of the origin read and wrote, and a tab
sent whatever it found there.  The defect and the full analysis are in
`INVESTIGATION.md`; the short version:

* **The exposure.**  Tab A logs in as user B.  The token of user B is written
  to the shared `localStorage` entry.  Tab C reads it and sends it on its
  next request -- *before* it has verified whose identity it belongs to.  In
  that window tab C acts as user B: it reads user B's alerts, and it writes
  user B's audit trail.  M4.1.2's generation checks stop the *stale
  publication*, but they do not bind a credential to an identity.
* **The refresh flight.**  The refresh cookie is shared by the whole origin,
  so `POST /auth/refresh` answers with the token of whoever the cookie
  belongs to *now*.  A refresh that was in flight when another principal took
  over therefore hands the wrong token to the wrong caller, and its
  "unauthorized" verdict expires the session of somebody else.
* **The ordering.**  The cross-tab counter is shared but not atomic: two
  tabs that allocate at the same time get the same number, and the parent
  resolved the tie by *arrival order*, which differs per tab.

The change therefore separates three things that the parent conflated:

| Concept | Parent | M4.1.3 |
| --- | --- | --- |
| The canonical token in `localStorage` | *the* credential -- sent as-is | a **candidate**: it may only be used after `GET /auth/me` verified it |
| The credential a request carries | whatever is in `localStorage` | the **tab-local** credential, bound to the principal this tab verified |
| A refresh in flight | one shared promise for the whole origin | a **flight per principal**, whose outcome carries its scope |
| Two messages with the same counter | ordered by arrival | ordered by the **total order** `(sequence, origin)` |

New modules:

* `frontend/src/api/authCredential.ts` -- the tab-local credential vault.
  One credential, bound to the principal it was verified for; a request may
  only use it while the tab still acts as that principal.
* `frontend/src/api/authOrder.ts` -- the total order of the authentication
  events of one origin: `(sequence, origin)`, compared lexicographically,
  with a monotonic high-water mark that survives the wipe of the shared
  counter.

Changed modules:

* `frontend/src/api/auth.ts` -- the canonical token becomes a candidate, the
  request path reads the tab-local credential, the refresh flight is keyed
  by the principal and its outcome carries the scope of the principal it
  was started for, the expiry cleanup removes only the SOCoPilot-owned keys.
* `frontend/src/api/authOperation.ts` -- the observed sequences advance a
  monotonic high-water mark, and a cross-tab identity change is compared
  against the local intent in the total order.
* `frontend/src/context/AuthContext.tsx` -- the lifecycle adopts a credential
  only after a verified profile, and a stale refresh can neither consume an
  outcome nor expire the session of the new principal.

## 3. Changed files

```
 frontend/src/api/authCredential.ts     | new   -- the tab-local credential vault
 frontend/src/api/authOrder.ts          | new   -- the total order (sequence, origin)
 frontend/src/api/auth.ts                | 390 +- -- candidate vs. credential, scoped refresh flights
 frontend/src/api/authOperation.ts       | 161 +- -- the high-water mark, the identity supersede
 frontend/src/context/AuthContext.tsx    | 151 +- -- verified adoption, principal-scoped refresh
 frontend/src/api/auth.test.ts           | 265 +- -- the low-level isolation tests
 frontend/src/auth-isolation.test.tsx    | new   -- the provider-level scenarios A-H/B2
 frontend/src/tests/authTestUtils.ts     | 104 +- -- principal-aware JWT/deferred helpers
 frontend/src/auth-sequencing.test.tsx   |  31 +- -- principal-aware fixtures (M4.1.2 suite)
 frontend/src/store/alertPrincipalIsolation.test.tsx | 40 +- -- principal-bound refresh fixtures
 frontend/src/auth-context.websocket.test.tsx | 28 +- -- module resets, sequenced foreign events
 review-artifacts/auth-isolation-m4-1-3/ | new   -- this bundle
```

No backend file, no migration, no dependency, no API schema and no
`openapi.json` change.

## 4. Red first: the defects on the unchanged `d824a86`

The scenarios were written against the **unchanged** parent commit and were
executed in a detached worktree at `d824a86` (the branch was never moved):

```
$ git worktree add --detach /tmp/m413-red d824a864d73e0589c4ff5fb7b28b57b0bec6e06e
$ cp frontend/src/auth-isolation.test.tsx /tmp/m413-red/frontend/src/
$ cd /tmp/m413-red/frontend && npx vitest run src/auth-isolation.test.tsx
```

Result: **8 failed | 1 passed (9)** -- the full log is in
`red-run-d824a86.txt`.  The exact failures:

| Scenario | Guarantee | Failure on `d824a86` |
| --- | --- | --- |
| A | a receiving tab does not use another tab's shared token before it verified the identity | `expected 'Bearer eyJhbGciOi...' to be 'Bearer eyJhbGciOi...'` |
| B | a refresh that is in flight when another principal takes over is not consumed by the new principal | `expected 'eyJhbGciOi...' to be 'eyJhbGciOi...'` |
| B2 | the unauthorized verdict of a stale refresh does not expire the session of the new principal | `expected 'unauthenticated' to be 'authenticated'` |
| C | a request is not replayed with the token of another principal | `expected [ ...(2) ] to have a length of 1 but got 2` |
| D | two cross-tab messages with the same counter resolve deterministically | `expected 'unauthenticated' to be 'authenticated'` |
| E | a duplicate delivery of a cross-tab message is applied once | `expected [ ...(3) ] to have a length of 2 but got 3` |
| G | a local intent and a foreign intent that overlap resolve to one deterministic identity | `expected 'analyst-a@tenant-a.example' to be 'analyst-b@tenant-b.example'` |
| H | an expired session removes the SOCoPilot-owned state only | `expected null to be 'keep-me'` |

**F passed on the parent** ("a delayed cross-tab message that is older than
the newest one is dropped").  It is a regression guard, not a defect
reproduction: the parent already dropped a message with a *lower* counter.
What the parent could not do is decide between two messages with the *same*
counter -- that is scenario D.

Two properties of the parent were established by direct debugging (the
two orderings of each scenario were executed separately on `d824a86`), and
they are what makes D and G real defects rather than arbitrary
expectations:

| Scenario | parent, order 1 | parent, order 2 | fixed, order 1 | fixed, order 2 |
| --- | --- | --- | --- | --- |
| D -- `login` then `logout` vs. `logout` then `login` | `unauthenticated` | `authenticated` | `unauthenticated` | `unauthenticated` |
| G -- local login response first vs. foreign verification first | `analyst-a@tenant-a.example` | `analyst-b@tenant-b.example` | `analyst-a@tenant-a.example` | `analyst-a@tenant-a.example` |

The parent therefore lets the **delivery order decide the outcome**: two
tabs that receive the same two messages in a different order end in
different states, and a tab that acts as `analyst-a` can end up acting as
`analyst-b` purely because its own response happened to arrive first.  The
fixed implementation resolves both to the same outcome in both orders -- the
newer event in the total order wins (the `logout` of `tab-omega` for D, the
newer foreign message for G).

## 5. Green: the same tests on the change

```
$ cd frontend && npx vitest run
 Test Files  12 passed (12)
      Tests  92 passed (92)
```

```
 ✓ src/auth-sequencing.test.tsx  (13 tests)     <- M4.1.2
 ✓ src/store/alertPrincipalIsolation.test.tsx  (8 tests)   <- M4.1.1
 ✓ src/auth-isolation.test.tsx  (9 tests)       <- M4.1.3
 ✓ src/auth-context.websocket.test.tsx  (12 tests)
 ✓ src/components/AlertDetailDrawer.test.tsx  (12 tests)
 ✓ src/api/auth.test.ts  (14 tests)
 ✓ src/pages/Alerts.test.tsx  (7 tests)
 ✓ src/components/Layout.copilot.test.tsx  (7 tests)
 ✓ src/hooks/useAlertsStream.pageSize.test.tsx  (3 tests)
 ✓ src/components/dashboard/IncidentConsole.test.tsx  (2 tests)
 ✓ src/lib/validation/parseWebSocketAlert.test.ts  (4 tests)
 ✓ src/components/ThreatGrid.test.tsx  (1 test)
```

The full transcript is in `green-run.txt`.

## 6. Negative controls

`review-artifacts/auth-isolation-m4-1-3/negative-controls.py` removes one
guard at a time, runs the targeted test and restores the files.  A control
passes when the targeted test **fails** -- that is the proof that the test
detects the guard.

```
$ python3 review-artifacts/auth-isolation-m4-1-3/negative-controls.py
10/10 controls behaved as expected
```

| Control | Guard removed | Targeted test | Observed failure |
| --- | --- | --- | --- |
| NC-1 | the principal binding of the credential vault | `api/auth.test.ts` -- "does not send the credential of a previous identity" | `expected 'Bearer eyJhbGciOi...' to be undefined` |
| NC-2 | the request path uses the tab-local credential, not the shared candidate | A | `expected 'Bearer eyJhbGciOi...' to be 'Bearer eyJhbGciOi...'` |
| NC-3 | the principal key of the refresh flight | `api/auth.test.ts` -- "does not share a refresh flight between two principals" | `expected "spy" to be called 2 times, but got 1 times` |
| NC-4 | the principal scope of the refresh outcome | `api/auth.test.ts` -- "does not let another principal consume the outcome of a refresh" | `expected true to be false` |
| NC-5 | the whole chain that forbids a stale refresh to expire the session of the new principal | B2 | `expected null to be 'eyJhbGciOi...'` |
| NC-6 | the principal check of a refreshed token before the replay | C | `expected [ ...(2) ] to have a length of 1 but got 2` |
| NC-7 | the origin tie-break of the total order | D | `expected 'authenticated' to be 'unauthenticated'` |
| NC-8 | the drop of a message that is not newer than the newest observed one | E | `expected [ ...(3) ] to have a length of 2 but got 3` |
| NC-9 | the supersession of the local work by a cross-tab identity change | G | `expected 'analyst-a@tenant-a.example' to be 'analyst-b@tenant-b.example'` |
| NC-10 | the narrow scope of the expiry cleanup | H | `expected null to be 'keep-me'` |

NC-5 removes a *chain* of three guards (the early return in
`refreshSession()`, the currency check inside `isRefreshOutcomeConsumable()`
and the currency check inside `handleSessionExpired()`), because the
guarantee "a stale refresh may not expire the session of the new principal"
is enforced by all three together.  The point of the control is to show that
the guarantee is detected, not which layer happens to fire first.

The full transcript is in `negative-controls-output.txt`.

## 7. Gates that were run

Frontend (from `frontend/`, the commands of the CI frontend job):

| Gate | Command | Result |
| --- | --- | --- |
| tests | `npm run test` | 92 passed / 12 files |
| type check | `npx tsc --noEmit -p tsconfig.json` | clean |
| lint | `npm run lint` | 0 errors, 17 warnings (the parent had 18) |
| build | `npm run build` | built in 2.30 s |
| whitespace | `git diff --check` | clean |

The 17 lint warnings are the pre-existing ones of the repository: the
unchanged parent `d824a86` reports the same 17 warnings, so the change adds
none and removes none.  `frontend/src/auth-context.websocket.test.tsx` keeps its
CRLF line endings; `core.whitespace=cr-at-eol` is set **locally** so that
`git diff --check` does not report the CR of the added lines of that file
as trailing whitespace.  That setting is not part of the commit.

Backend (from `backend/`, using the repository virtualenv `.venv/bin/python`):

| Gate | Command | Result |
| --- | --- | --- |
| auth/security suites | `pytest -q tests/test_auth_api.py tests/test_security.py tests/test_security_p0_roles.py` | 65 passed |
| full suite (no database configured, as CI runs it) | `pytest -q` | 315 passed, 163 skipped, 0 failed |
| `guard_tests` | `pytest -q guard_tests` | 68 passed |
| P0 security tenant isolation | `pytest -q tests/test_security_p0_db.py -rs` | 26 passed, 0 skipped |
| analyst alert workflow + concurrency | `pytest -q tests/test_alert_workflow_db.py tests/test_alert_workflow_concurrency.py -rs` | 39 passed, 0 skipped |
| worker DB session | `pytest -q tests/test_worker_db_config.py tests/test_worker_db_session_lifecycle.py` | 22 passed |
| enrichment recovery / migration / parity | `alembic upgrade head` + `pytest -q tests/test_enrichment_recovery.py tests/test_enrichment_migration.py tests/test_model_migration_parity.py` | 56 passed |
| tenant semantic-search isolation | `pytest -q tests/test_tenant_search_isolation.py -rs` | 7 passed, 0 skipped |
| OpenAPI freshness | `python scripts/export_openapi.py --check` | `OK: /home/user/socopilot/openapi.json matches the generated OpenAPI document` |

The database-backed steps ran against a **disposable** PostgreSQL
(`127.0.0.1:55432`, database `m413_*`, dropped again afterwards), with
`APP_ENV=test` and a throwaway `SECRET_KEY`.  They were run as the CI
workflow runs them: one step per suite group, with the schema migrated to
head before the enrichment and tenant-search steps.  `openapi.json` is
unchanged (`git diff --stat -- openapi.json` is empty): no API schema
changed, so the OpenAPI check was a sanity check only.

M4.1 / M4.1.1 regression suites:

* the M4.1.1 frontend suite `src/store/alertPrincipalIsolation.test.tsx`
  (8 tests) is part of the frontend run above and passes;
* the M4.1.1 backend concurrency suite
  (`backend/tests/test_alert_workflow_concurrency.py`) ran against the
  disposable PostgreSQL above: 39 passed.

## 8. What is guaranteed, and what is not

**Guaranteed by this change (client side).**

* **The credential is tab-local.**  A request carries the token this tab
  verified for the principal this tab acts as.  The shared `localStorage`
  entry is a *candidate*: it is read only by the paths that verify it
  against `GET /auth/me`, and it is never sent before that verification
  succeeded.  A tab therefore cannot send another tab's token.
* **The credential is bound to the identity.**  A principal transition
  revokes the credential synchronously, and the vault refuses a credential
  whose principal is not the one the tab acts as.
* **A refresh belongs to a principal.**  The flight is keyed by the
  principal, the outcome carries the scope it was started for, and a
  consumer rejects an outcome of another principal.  The "unauthorized"
  verdict of a stale refresh cannot expire the session of the new
  principal.
* **A refreshed token is checked before it is used.**  A token that comes
  from the shared refresh cookie may belong to a principal that took over
  in another tab; such a token is not adopted, not published and not
  replayed on behalf of the caller.
* **The cross-tab messages carry no credential.**  They carry the action,
  the position in the total order `(sequence, origin)`, the origin and the
  timestamp.
* **The order is total and deterministic.**  Two messages that carry the
  same counter are ordered by their origin, so every tab that observes
  both reaches the same conclusion regardless of the delivery order; a
  duplicate delivery is applied once.
* **The expiry cleanup is narrow.**  It removes only
  `socopilot_access_token`, `socopilot_auth_broadcast` and
  `socopilot_auth_sequence` from `localStorage` and `sessionStorage`.

**Not guaranteed (and not claimed).**

* **No server-side revocation.**  `backend/app/api/v1/auth.py` keeps no
  denylist and does not rotate refresh tokens; a refresh cookie that was
  already issued stays valid until it expires.  The client-side isolation
  says nothing about that.
* **No isolation of the refresh cookie itself.**  All tabs of an origin
  share one `soc_refresh_token` cookie, so a login in one tab replaces the
  refresh credential of the other tabs.  This change makes the *client*
  refuse to mix the consequences up; it cannot make the cookie per-tab.
* **No ordering of concurrent cookie responses.**  The browser applies
  `Set-Cookie` and `delete_cookie` when a response arrives.  Two tabs that
  log in and log out at the same time can still have the cookie re-created
  by a late response.  A client-side total order cannot order responses
  the browser has already applied.
* **The JWT signature is not verified in the browser.**  The claims of a
  token are used to *bind* it to an identity, never to *establish* one; the
  identity is established by the backend through `GET /auth/me`.  A token
  whose claims cannot be read is bound to nobody.
* **No real-browser evidence.**  The repository has no Playwright, Cypress
  or other browser harness, so the cross-tab behaviour was exercised with
  jsdom simulations of the `storage` event and of the shared `localStorage`
  state.  This is **simulated** evidence, not real-browser evidence.
* **The Web Locks API was not used.**  It orders requests, not responses;
  it is not available in every browser the console runs in; and it cannot
  be executed by any gate in this repository (no browser harness, and jsdom
  does not implement `navigator.locks`).  The reasoning is recorded in
  `INVESTIGATION.md` of M4.1.2, section 8.

## 9. Backend / session gaps (documented, not silently expanded)

These need a separate proposal with a migration; they were deliberately not
implemented here:

1. **Refresh token rotation with a token family.**  `POST /auth/refresh`
   mints a new access token from the shared cookie but does not rotate the
   cookie, so a captured refresh cookie can be replayed until it expires.
2. **A server-side revocation list.**  `POST /auth/logout` deletes the
   cookie but does not invalidate it on the server, so a cookie captured
   before the logout still works.
3. **Per-tab sessions.**  All tabs of an origin share one
   `soc_refresh_token` cookie.  A client-side lock can narrow the window
   but not close it.
4. **The refresh endpoint is not tenant- or session-bound.**  It answers
   from the cookie alone.

## 10. What was *not* run

* **No GitHub Actions run.**  The change was not pushed to a branch that
  triggers the workflow before the evidence was collected, and no hosted
  run was started.  All numbers above are **local** results from this
  workspace.
* **No real-broker (Redis) step.**  `tests/test_enrichment_real_broker.py`
  needs a Redis service; nothing was listening on `127.0.0.1:6379` in this
  sandbox.  The step is `continue-on-error: true` in CI (informational),
  and it was **skipped**, not passed.
* **No real-browser run.**  No browser harness exists in the repository.
* **No production runtime verification.**  No Compose stack, no live
  ingestion, no external provider was exercised.
