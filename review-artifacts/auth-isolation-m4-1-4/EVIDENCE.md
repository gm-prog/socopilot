# M4.1.4 — Closing the remaining auth isolation gaps: verification evidence

Every number below was produced by a command that was actually executed in
this workspace.  Nothing was taken from a hosted CI run: **no GitHub
Actions run exists for this change** (see "What was *not* run").

---

## 1. Refs

| Item | Value |
| --- | --- |
| Branch | `arena/53ef0fb6-socopilot` |
| Parent commit (the exact base of this change) | `8be647aa3ed33df7ead959faa98ef0fa7e18d3ba` |
| Integration ref | `86a372041929fff224534a5cff4f48be91ea6eec` (`fix/enrichment-outbox-recovery-20261108`) — unchanged |
| `main` | `000ae7b8ebd96d2f187d85fe5150b5864aceb5b7` — unchanged |
| Excluded commit `c354bb325edf6e367b43fd8744d09f8736a91c5d` | not an ancestor of HEAD and contained in no ref; not part of this change |
| Change | one normal commit, parent = `8be647a` |
| Push | fast-forward to `origin/arena/53ef0fb6-socopilot`, no force-push |
| Pull request | none (none created, none merged) |

The provenance gate was executed **before** any edit:

```
$ git rev-parse --abbrev-ref HEAD      -> arena/53ef0fb6-socopilot
$ git rev-parse HEAD                    -> 8be647aa3ed33df7ead959faa98ef0fa7e18d3ba
$ git ls-remote origin refs/heads/main refs/heads/fix/enrichment-outbox-recovery-20261108
  000ae7b8ebd96d2f187d85fe5150b5864aceb5b7  refs/heads/main
  86a372041929fff224534a5cff4f48be91ea6eec  refs/heads/fix/enrichment-outbox-recovery-20261108
$ git merge-base --is-ancestor 86a3720 HEAD   -> ok
$ git merge-base --is-ancestor c354bb3 HEAD   -> not an ancestor
$ git branch -a --contains c354bb3            -> (empty)
$ git status --porcelain ; git stash list ; git worktree list
  (clean) ; (no stash) ; one worktree
$ gh pr list --head arena/53ef0fb6-socopilot --state all   -> (no PR)
```

The excluded commit exists as the tip of the *unrelated* remote branch
`origin/arena/a5fd42a4-socopilot`.  It was not touched, not merged and not
referenced.

## 2. What changed, and why

Three review findings of M4.1.3, each reproduced first and then corrected.
The full analysis is in `INVESTIGATION.md`.

### A (P1) — an anonymous request replayed a protected endpoint with an unverified token

`fetchWithAuth()` skipped the principal check when the tab acted as
*nobody*, and replayed the request with the token that the **origin-wide
refresh cookie** returned — a token whose identity the tab had never
verified.  "Not stored" is not "not used": the request itself is the
security boundary.

*Correction*: an anonymous caller now **fails closed** — the original 401
is returned, nothing is published and nothing is sent.  The legitimate
path is untouched: `restoreSession()` still refreshes and then verifies
`GET /auth/me` before it adopts the resulting identity.

### B (P2) — the session expiry reset the shared ordering counter

`handleSessionExpired()` deleted `socopilot_auth_sequence` together with
the credential.  The counter is ordering metadata, not a credential, so
removing it let a tab that was loaded afterwards allocate a sequence that
was *older* than the high-water mark of the tabs that were already
running; their messages were then dropped as stale and the tabs never
converged again.

*Correction*: the expiry removes only the credential and the broadcast
state.  The sequence counter survives; it is now listed explicitly in
`SOCOPILOT_AUTH_ORDERING_KEYS`.

### C (P2) — a stale asynchronous `intent` verification could overwrite a newer event

The `intent` handler used `isAuthOperationCurrent()` (the local
generation) where the `login` / `token_update` handler used
`isCrossTabOperationCurrent()` (the cross-tab epoch).  A newer cross-tab
event advances the epoch without advancing the local generation, so the
stale intent passed the guard and published its own candidate.  Neither
handler checked that the candidate was still the canonical one.

*Correction*: the `intent` handler uses the cross-tab epoch guard, and
both handlers verify the freshness of the candidate before they publish a
verified profile.  When the intent's candidate is stale, the *current*
canonical candidate is verified instead, so that the tab does not stay in
the "loading" state.

### Incidental correction — a NUL byte in the M4.1.3 commit

`frontend/src/api/auth.ts` in `8be647a` contained a literal NUL byte
inside the string literal `ANONYMOUS_FLIGHT_KEY` (an artefact of an
earlier scripted edit).  It made the file binary to `grep` and to `git`,
and it is not the value the source was written with.  The byte was
removed; the constant is now the plain string `"anonymous"`.  This is the
only change outside the three findings.

## 3. Changed files

```
 frontend/src/auth-boundaries.test.tsx   | new   -- the focused scenarios A, A2, A3, B1, B2, C, C2, C3, C4
 frontend/src/api/auth.ts                |  41 +- -- the anonymous fail-closed guard, the ordering-metadata retention
 frontend/src/context/AuthContext.tsx    |  34 +- -- the intent epoch guard, the candidate-freshness checks
 frontend/src/api/auth.test.ts           |   6 +- -- the expiry test now expects the ordering metadata to survive
 frontend/src/auth-isolation.test.tsx    |   6 +- -- the M4.1.3 expiry test, same expectation
 frontend/src/auth-sequencing.test.tsx   |   8 +- -- the M4.1.2 concurrent-refresh test, see below
 review-artifacts/auth-isolation-m4-1-4/ | new   -- this bundle
```

**No backend file, no migration, no dependency, no API schema and no
`openapi.json` change** (`git diff --stat -- backend/` is empty).

### The two changed assertions in the existing suites

Both are deliberate, documented behaviour changes; neither removes a
security-relevant assertion.

* **`auth-isolation.test.tsx` H** and **`api/auth.test.ts` "removes only
  the SOCoPilot-owned state when the session expires"**: the sequence
  counter is now expected to **survive** the expiry.  The assertions that
  the access token and the broadcast state are removed, that the state of
  the *other* applications on the origin survives, and that the redirect
  to `/login` happens are unchanged.
* **`auth-sequencing.test.tsx` I** ("concurrent refresh callers share a
  single refresh request"): the guarantee of the test — *one* refresh
  request for the two callers — is unchanged and still asserted
  (`expect(refreshCalls).toBe(1)`).  The incidental assertion that each
  caller *replayed* its request with the refreshed token was removed: that
  replay is exactly the behaviour finding A closes.  The legitimate retry
  is now pinned by the new test **A3** (a request of an authenticated
  principal *is* retried with the refreshed token of that principal).

## 4. Red first: the defects on the unchanged `8be647a`

The focused tests were written first and executed in a detached worktree
at the untouched parent (the branch was never moved):

```
$ git worktree add --detach /tmp/m414-red 8be647aa3ed33df7ead959faa98ef0fa7e18d3ba
$ cp frontend/src/auth-boundaries.test.tsx /tmp/m414-red/frontend/src/
$ cd /tmp/m414-red/frontend && npx vitest run src/auth-boundaries.test.tsx
```

Result: **7 failed | 2 passed (9)** — the full log is in
`red-run-8be647a.txt`.  The exact failures:

| Test | Guarantee | Failure on `8be647a` |
| --- | --- | --- |
| A | an anonymous request does not replay a protected endpoint with an unverified refreshed token | `expected [ ...(2) ] to have a length of 1 but got 2` |
| B1 | the session expiry keeps the ordering metadata | `expected null to be '500'` |
| B2 | a tab loaded after a session expiry still converges with the running tabs | `expected 'analyst-a@tenant-a.example' to be 'analyst-b@tenant-b.example'` |
| C | a stale intent verification does not overwrite a newer cross-tab event | `expected 'eyJhbGciOi...' not to be 'eyJhbGciOi...'` |
| C2 | a verified profile is not applied when the canonical candidate was replaced | `expected 'eyJhbGciOi...' not to be 'eyJhbGciOi...'` |
| C3 | an intent whose candidate was replaced verifies the canonical candidate instead | `expected 'eyJhbGciOi...' not to be 'eyJhbGciOi...'` |
| C4 | an intent verification is rejected when a newer cross-tab event advanced the epoch | `expected 'eyJhbGciOi...' to be 'eyJhbGciOi...'` |

Two tests passed on the parent and are regression guards, not defect
reproductions:

* **A2** — the session restoration verifies the refreshed identity before
  it adopts it (the parent already did this; the fix had to keep it);
* **A3** — a request of an authenticated principal is still retried with
  the refreshed token of that principal (the legitimate retry path).

## 5. Green: the same tests on the change

```
$ cd frontend && npx vitest run
 Test Files  13 passed (13)
      Tests  101 passed (101)
```

```
 ✓ src/auth-sequencing.test.tsx  (13 tests)     <- M4.1.2
 ✓ src/store/alertPrincipalIsolation.test.tsx  (8 tests)   <- M4.1.1
 ✓ src/auth-isolation.test.tsx  (9 tests)       <- M4.1.3
 ✓ src/auth-boundaries.test.tsx  (9 tests)      <- M4.1.4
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

`review-artifacts/auth-isolation-m4-1-4/negative-controls.py` removes one
guard at a time, runs the targeted test and restores the files **byte for
byte** (the originals are kept as bytes and written back, including when
the targeted run fails).  A control passes when the targeted test
**fails** — that is the proof that the test detects the guard.

```
$ python3 review-artifacts/auth-isolation-m4-1-4/negative-controls.py
6/6 controls behaved as expected
```

| Control | Mutation | Targeted test | Observed failure |
| --- | --- | --- | --- |
| NC-1 | the fail-closed guard of the anonymous request path (the `else { return response; }` is removed, restoring the M4.1.3 behaviour) | A | `expected [ ...(2) ] to have a length of 1 but got 2` |
| NC-2 | `AUTH_SEQUENCE_KEY` is put back into `SOCOPILOT_AUTH_STORAGE_KEYS`, i.e. the expiry removes the ordering metadata again | B1 | `expected null to be '500'` |
| NC-3 | the same mutation, observed through the behaviour | B2 | `expected 'analyst-a@tenant-a.example' to be 'analyst-b@tenant-b.example'` |
| NC-4 | the intent handler's epoch guard is replaced by the local generation guard | C4 | `expected 'eyJhbGciOi...' to be 'eyJhbGciOi...'` |
| NC-5 | the freshness check of the intent handler is removed | C3 | `expected 'eyJhbGciOi...' not to be 'eyJhbGciOi...'` |
| NC-6 | the freshness check of the `login` / `token_update` handler is removed | C2 | `expected 'eyJhbGciOi...' not to be 'eyJhbGciOi...'` |

**A note on NC-4.**  The first version of the control targeted the test
`C` and it was **not** detected: in the scenario of `C` the canonical
candidate is replaced before the stale intent resolves, so the *freshness*
check already rejects it and the epoch guard is redundant there.  The
control was therefore pointed at the new test `C4`, in which the canonical
candidate does **not** change and only the epoch can reject the stale
verification.  The control is only reported as load-bearing because its
removal actually makes the targeted test fail.

The full transcript is in `negative-controls-output.txt`.

## 7. Gates that were run

Frontend (from `frontend/`, the commands of the CI frontend job):

| Gate | Command | Result |
| --- | --- | --- |
| focused tests | `npx vitest run src/auth-boundaries.test.tsx` | 9 passed |
| full test suite | `npm run test` | 101 passed / 13 files (parent: 92 passed / 12 files) |
| type check | `npx tsc --noEmit -p tsconfig.json` | clean |
| lint | `npm run lint` | 0 errors, 17 warnings — **the same count as the parent** (`8be647a`: 0 errors, 17 warnings, measured in a pristine worktree) |
| build | `npm run build` | built in 2.43 s |
| whitespace | `git diff --check` | clean |

M4.1.1 / M4.1.2 / M4.1.3 regression suites (all part of the full run
above, all green):

| Suite | File | Result |
| --- | --- | --- |
| M4.1.1 tenant-store isolation | `src/store/alertPrincipalIsolation.test.tsx` | 8 passed |
| M4.1.2 authentication operation sequencing | `src/auth-sequencing.test.tsx` | 13 passed |
| M4.1.3 cross-tab token and refresh isolation | `src/auth-isolation.test.tsx` | 9 passed |
| M4.1.3 low-level API | `src/api/auth.test.ts` | 14 passed |
| WebSocket / cross-tab regressions | `src/auth-context.websocket.test.tsx` | 12 passed |

**Backend: untouched.**  `git diff --stat -- backend/` is empty, so no
backend gate had to be re-run for a code change; the backend suites of
M4.1.3 were green at this parent and no backend file changed in this
commit.

## 8. What is guaranteed, and what is not

**Guaranteed by this change (client side).**

* **An unauthenticated request never carries an unverified token.**  The
  401-retry path requires a principal; an anonymous caller gets the
  original 401, the protected endpoint is not replayed, and the token of
  the origin-wide refresh cookie is neither published nor sent.
* **The session restoration is unchanged.**  It refreshes and then
  verifies `GET /auth/me` before it adopts an identity.
* **The app's authenticated requests all run inside a protected route.**
  `ProtectedRoute` renders a loading state while the provider restores the
  session and only mounts the protected pages once `status ===
  "authenticated"`, so the requests of `api/client.ts` and `api/copilot.ts`
  are issued with a credential.  The anonymous retry was therefore never
  the mechanism the application relied on to load its data — the provider's
  restoration is.
* **A legitimate retry still happens.**  A request of an authenticated
  principal is retried with the refreshed token *of that principal*, after
  the token was checked against it.
* **The ordering survives a session expiry.**  The shared sequence counter
  is kept; a tab that is loaded afterwards allocates a sequence that is
  not older than the high-water mark of the running tabs, and their events
  are accepted.
* **A stale verification publishes nothing.**  The `intent` handler uses
  the cross-tab epoch guard, and both cross-tab handlers check the
  freshness of the candidate before they publish a verified profile.
* **Duplicate and genuinely older messages are still rejected** (asserted
  in B2 after the convergence).
* The M4.1.1 – M4.1.3 protections are unchanged: the tab-local credential
  vault is still the only source of credentials for authenticated
  requests, the refresh flight is still scoped to the principal and the
  authentication-operation generation, same-principal refresh coalescing
  is preserved, a stale flight still publishes/cleans/redirects/replays for
  nobody, the `(sequence, origin)` order and the duplicate suppression are
  preserved, and the cross-tab messages still carry no credential.

**Not guaranteed (and not claimed).**

* **No server-side revocation.**  `backend/app/api/v1/auth.py` keeps no
  denylist and does not rotate refresh tokens; a refresh cookie that was
  already issued stays valid until it expires.
* **No isolation of the refresh cookie itself.**  All tabs of an origin
  share one `soc_refresh_token` cookie, so a login in one tab still
  replaces the refresh credential of the other tabs.  This change makes
  the *client* refuse to act on the consequence; it cannot make the
  cookie per-tab.  The shared HttpOnly-cookie race is **not solved**.
* **No ordering of concurrent cookie responses.**  The browser applies
  `Set-Cookie` and `delete_cookie` when a response arrives.
* **No real-browser evidence.**  The repository has no Playwright, Cypress
  or other browser harness.  The cross-tab behaviour was exercised with
  jsdom simulations of the shared `localStorage` and of the cross-tab
  event — the "newly loaded tab" of test B2 is a **fresh module context**
  (`vi.resetModules()` plus a dynamic import) that shares the jsdom
  `localStorage` with the running tab, not an independent browser tab.
  This is **simulated** evidence, not real-browser evidence.
* **The session expiry keeps one more entry in the storage of the
  origin.**  `socopilot_auth_sequence` survives it.  It is a counter: it
  carries no secret, grants no access and reveals nothing beyond the
  number of authentication events of the origin.

## 9. What was *not* run

* **No GitHub Actions run.**  The change was not pushed to a branch that
  triggers the workflow before the evidence was collected, and no hosted
  run was started.  All numbers above are **local** results from this
  workspace.
* **No backend suite.**  No backend file changed, so no backend gate was
  re-run.  The backend suites were green at this parent (M4.1.3:
  315 passed / 163 skipped, 65 auth-security, 68 guard tests, and the
  PostgreSQL-backed suites green against a disposable database).
* **No Redis / real-broker step.**  Nothing was listening on
  `127.0.0.1:6379` in this sandbox.  The step is `continue-on-error: true`
  in CI (informational), and it was **skipped**, not passed.
* **No real-browser run.**  No browser harness exists in the repository.
* **No production runtime verification.**  No Compose stack, no live
  ingestion, no external provider was exercised.
