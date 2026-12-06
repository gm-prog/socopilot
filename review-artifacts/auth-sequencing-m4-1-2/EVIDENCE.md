# M4.1.2 -- Authentication operation sequencing: verification evidence

Every number below was produced by a command that was actually executed in
this workspace.  Nothing was taken from a hosted CI run: **no GitHub
Actions run exists for this change** (see "What was *not* run").

---

## 1. Refs

| Item | Value |
| --- | --- |
| Branch | `arena/53ef0fb6-socopilot` |
| Parent commit (the exact base of this change) | `47e079817089600e91d5bb173a59904e8ed4574c` |
| Change | one normal commit, parent = `47e0798` (see `git log` below) |
| Push | fast-forward to `origin/arena/53ef0fb6-socopilot`, no force-push |
| Pull request | none (none created, none merged) |
| `main` / integration ref | untouched (`000ae7b` / `86a3720` at the start of the task) |
| Excluded commit `c354bb3` | not part of this branch and not part of the change |

```
$ git log --oneline -3
<new commit> fix(auth): sequence the authentication lifecycle so that stale operations cannot publish
47e0798 fix(alerts): isolate tenant sessions in the UI and serialise workflow mutations
30a8688 feat(alerts): replace the mock analyst queue with a real tenant-secured workflow
```

## 2. Changed files

```
 frontend/src/api/authOperation.ts        | new   -- the authentication-operation generation and the cross-tab epoch
 frontend/src/api/auth.ts                 | 334 +- -- one controlled owner of the token, message format, guarded fetchWithAuth
 frontend/src/context/AuthContext.tsx     | 326 +- -- operation-scoped login/logout/refresh/restore/cross-tab lifecycle
 frontend/src/api/auth.test.ts            | 220 +- -- existing token/event tests adapted to the new owner + new guard tests
 frontend/src/tests/authTestUtils.ts      |  33 +- -- the deferred-promise barrier used by the tests
 frontend/src/auth-sequencing.test.tsx    | new   -- the scenarios A-K
 review-artifacts/auth-sequencing-m4-1-2/ | new   -- this bundle
```

No backend file, no migration, no dependency, no API schema and no
`openapi.json` change.

## 3. Red first: the defects on the unchanged `47e0798`

The scenarios were written against the **unchanged** parent commit and were
executed in a detached worktree at `47e0798` (the branch was never moved):

```
$ git worktree add --detach /tmp/m412-red 47e079817089600e91d5bb173a59904e8ed4574c
$ cd /tmp/m412-red/frontend && npx vitest run src/auth-sequencing.test.tsx
```

Result: **11 failed | 2 passed (13)** -- the full log is in
`red-run-47e0798.txt`.  The exact failures:

| Scenario | Defect | Failure on `47e0798` |
| --- | --- | --- |
| A | a restoration that resolves after a logout resurrects the session | `AssertionError: expected 'authenticated' to be 'unauthenticated'` |
| B | a refresh that resolves after a logout publishes a token and re-authenticates | `AssertionError: expected 'authenticated' to be 'unauthenticated'` |
| C | the older of two overlapping logins wins | `AssertionError: expected 'analyst-a@tenant-a.example' to be 'analyst-b@tenant-b.example'` |
| D | a failed older login logs the newer session out | `AssertionError: expected '' to be 'analyst-b@tenant-b.example'` |
| E | the local logout waits for the server request | `AssertionError: expected 'authenticated' to be 'unauthenticated'` |
| F | a request of a superseded identity is replayed with the new identity's token | `AssertionError: expected [ ...(2) ] to have a length of 1 but got 2` |
| G | a superseded cross-tab profile response publishes the wrong identity | `AssertionError: expected 'analyst-a@tenant-a.example' to be 'analyst-b@tenant-b.example'` |
| G2 | a superseded cross-tab message publishes an outdated token | `AssertionError: expected 'eyJhbGciOi...' to be 'eyJhbGciOi...'` |
| G3 | a cross-tab identity change does not supersede the in-flight work of the tab | `AssertionError: expected 'analyst-a@tenant-a.example' to be 'analyst-b@tenant-b.example'` |
| J | a same-tab message makes the tab verify its own identity again | `AssertionError: expected 2 to be 1` |
| K | the access token is published before the profile is verified | `AssertionError: expected 'eyJhbGciOi...' to be null` |

Two scenarios passed on `47e0798` and are regression guards rather than
defect reproductions:

* **H** -- a refresh of the same principal keeps the tenant-scoped state
  (the M4.1.1 guarantee that must not regress);
* **I** -- concurrent refresh callers share a single refresh request.

## 4. Green: the same tests on the change

```
$ cd frontend && npx vitest run
 Test Files  11 passed (11)
      Tests  77 passed (77)
```

```
 ✓ src/auth-sequencing.test.tsx  (13 tests)
 ✓ src/store/alertPrincipalIsolation.test.tsx  (8 tests)     <- M4.1.1
 ✓ src/components/AlertDetailDrawer.test.tsx  (12 tests)
 ✓ src/auth-context.websocket.test.tsx  (12 tests)
 ✓ src/pages/Alerts.test.tsx  (7 tests)
 ✓ src/components/Layout.copilot.test.tsx  (7 tests)
 ✓ src/api/auth.test.ts  (8 tests)
 ✓ src/hooks/useAlertsStream.pageSize.test.tsx  (3 tests)
 ✓ src/components/dashboard/IncidentConsole.test.tsx  (2 tests)
 ✓ src/lib/validation/parseWebSocketAlert.test.ts  (4 tests)
 ✓ src/components/ThreatGrid.test.tsx  (1 test)
```

## 5. Negative controls

`review-artifacts/auth-sequencing-m4-1-2/negative-controls.py` removes one
guard at a time, runs the targeted test and restores the file.  A control
passes when the targeted test **fails** -- that is the proof that the test
detects the guard.

```
$ python3 review-artifacts/auth-sequencing-m4-1-2/negative-controls.py
11/11 controls behaved as expected
```

| Control | Guard removed | Targeted test | Observed failure |
| --- | --- | --- | --- |
| NC-1 | the operation guard of the session restoration | A | `expected 'authenticated' to be 'unauthenticated'` |
| NC-2 | the operation guard of the login | C | `expected 'analyst-a@tenant-a.example' to be 'analyst-b@tenant-b.example'` |
| NC-3 | the "profile before publish" order of the login | K | `expected 'eyJhbGciOi...' to be null` |
| NC-4 | the identity guard of the 401 retry | F | `expected [ ...(2) ] to have a length of 1 but got 2` |
| NC-5 | the cross-tab epoch check | G2 | `expected 'eyJhbGciOi...' to be 'eyJhbGciOi...'` |
| NC-6 | the immediate local logout | E | `expected 'authenticated' to be 'unauthenticated'` |
| NC-7 | the side-effect-free `refreshAccessToken()` | B | `expected 'eyJhbGciOi...' to be null` |
| NC-8 | the same-tab handler that adopts the token without re-verifying it | J | `expected 2 to be 1` |
| NC-9 | the "no credential in a message" property | `api/auth.test.ts` | `expected '{"action":"login",...' not to contain 'super-secret-token'` |
| NC-10 | the drop of a stale cross-tab message | `api/auth.test.ts` | `expected "spy" to be called 1 times, but got 2 times` |
| NC-11 | the invalidation of the local work by a cross-tab identity change | G3 | `expected '' to be 'analyst-b@tenant-b.example'` |

The full transcript is in `negative-controls-output.txt`.

## 6. Gates that were run

Frontend (from `frontend/`, the commands of the CI frontend job):

| Gate | Command | Result |
| --- | --- | --- |
| tests | `npm run test` | 77 passed / 11 files |
| type check | `npx tsc --noEmit -p tsconfig.json` | clean |
| lint | `npm run lint` | 0 errors, 17 warnings (the parent had 18; the removed warning is the stale `refreshAccessToken` dependency of `AuthContext`) |
| build | `npm run build` | built in 2.52 s |
| whitespace | `git diff --check` | clean |

Backend (from `backend/`, using the repository virtualenv
`.venv/bin/python`):

| Gate | Command | Result |
| --- | --- | --- |
| auth/security suites | `pytest -q tests/test_auth_api.py tests/test_security.py tests/test_security_p0_roles.py` | 65 passed |
| full suite | `pytest -q` | 315 passed, 163 skipped, 0 failed (the skips are the PostgreSQL/Redis backed suites: **no database server is available in this sandbox**, see below) |
| OpenAPI freshness | `python scripts/export_openapi.py --check` | `OK: openapi.json matches the generated OpenAPI document` |
| OpenAPI determinism | two exports + `cmp` | identical (73579 bytes) |

`openapi.json` is unchanged (`git diff --stat -- openapi.json` is empty): no
API schema changed, so the OpenAPI check was a sanity check only.

M4.1 / M4.1.1 regression suites:

* the M4.1.1 frontend suite `src/store/alertPrincipalIsolation.test.tsx`
  (8 tests) is part of the frontend run above and passes unchanged;
* the M4.1.1 backend concurrency suite
  (`backend/tests/test_alert_workflow_concurrency.py`) requires a real
  PostgreSQL and **could not be executed in this sandbox** (no server on
  127.0.0.1:5432).  It was not modified by this change: no backend file is
  touched.

## 7. Cookie ordering: what is guaranteed and what is not

**Guaranteed by this change (client side).**

* The access token of a tab is published by exactly one function
  (`publishAccessToken`), and a superseded operation cannot write it,
  cannot delete it and cannot broadcast it.
* The cross-tab messages carry no credential.  A receiving tab always
  reconciles with the canonical state in `localStorage` and re-verifies the
  identity against the backend, so a message can never introduce a token.
* A cross-tab message that is older than the newest message the tab already
  handled is dropped, and a superseded message cannot publish the token it
  was sent with.
* The local logout is synchronous: the token is revoked, the tenant-scoped
  state is dropped and the session is closed before the server request is
  sent.

**Not guaranteed (and not claimed).**

* **No server-side revocation.**  `backend/app/api/v1/auth.py` keeps no
  denylist and does not rotate refresh tokens; a refresh cookie that was
  already issued stays valid until it expires.  The client-side ordering
  says nothing about that.
* **No ordering of concurrent cookie responses.**  The browser applies
  `Set-Cookie` and `delete_cookie` when a response arrives.  Two tabs that
  log in and log out at the same time can still have the cookie re-created
  by a late response.  A client-side generation cannot order responses the
  browser has already applied.
* **The Web Locks API was examined and deliberately not used.**  It orders
  requests, not responses; it is not available in every browser the console
  runs in; and it cannot be executed by any gate in this repository (no
  browser harness, and jsdom does not implement `navigator.locks`).  The
  reasoning is recorded in `INVESTIGATION.md`, section 8.
* **No real-browser evidence.**  The repository has no Playwright, Cypress
  or other browser harness, so the cross-tab behaviour was exercised with
  jsdom simulations of the `storage` event and of the shared `localStorage`
  state.  This is **simulated** evidence, not real-browser evidence.

## 8. Backend / session gaps (documented, not silently expanded)

These need a separate proposal with a migration; they were deliberately not
implemented here:

1. **Refresh token rotation with a token family.**  `POST /auth/refresh`
   mints a new access token from the shared cookie but does not rotate the
   cookie, so a captured refresh cookie can be replayed until it expires.
2. **A server-side revocation list.**  `POST /auth/logout` deletes the
   cookie but does not invalidate it on the server, so a cookie captured
   before the logout still works.
3. **Per-tab sessions.**  All tabs of an origin share one `soc_refresh_token`
   cookie, so a login in one tab replaces the refresh credential of the
   other tabs.  A client-side lock can narrow the window but not close it.
4. **The refresh endpoint is not tenant- or session-bound.**  It answers
   from the cookie alone.
5. **`handleSessionExpired()` clears the whole origin storage.**  That is
   pre-existing behaviour with a pre-existing test
   (`api/auth.test.ts`, "clears storage and redirects on a 401 from the
   refresh route").  Narrowing it to the keys of this application would
   weaken that assertion, so it was left untouched; only its *trigger* was
   guarded (a superseded refresh can no longer clear the storage or
   redirect).

## 9. What was *not* run

* **No GitHub Actions run.**  The change was not pushed to a branch that
  triggers the workflow before the evidence was collected, and no hosted
  run was started.  All numbers above are **local** results from this
  workspace.
* **No PostgreSQL-backed backend suite.**  No database server is reachable
  in this sandbox (`127.0.0.1:5432` refused, `pg_isready` is not
  installed), so `tests/test_security_p0_db.py`,
  `tests/test_alert_workflow_db.py` and
  `tests/test_alert_workflow_concurrency.py` were **skipped**, not passed.
  They were not modified.
* **No real-browser run.**  No browser harness exists in the repository.
* **No production runtime verification.**  No Compose stack, no live
  ingestion, no external provider was exercised.
