# Evidence — M4.1.5, principal-scoped historical alert fetches

All results in this document were produced in the Arena sandbox on
2026-12-06. They are **deterministic Vitest runs under the project's test
environment** (`frontend/`, jsdom, Vitest 1.6.1). No browser test, no
manual verification and no hosted CI result is claimed here.

---

## 1. Provenance

| Item | Value |
|------|-------|
| Repository | `gm-prog/socopilot` (`https://github.com/gm-prog/socopilot.git`) |
| Source branch | `arena/53ef0fb6-socopilot` |
| Parent commit (the exact base of this change) | `6ff8e50def417e55b24518c9ab6afe9472b551a3` |
| Change | one normal commit, parent = `6ff8e50…` (its own SHA is reported in the final report — a commit cannot contain its own SHA) |
| Integration ref | `86a372041929fff224534a5cff4f48be91ea6eec` (`fix/enrichment-outbox-recovery-20261108`) — unchanged |
| `main` | `000ae7b8ebd96d2f187d85fe5150b5864aceb5b7` — unchanged |
| PR | #20 — open, non-draft, unmerged, mergeable/clean; head was `6ff8e50…` before this change |
| Push | fast-forward to `origin/arena/53ef0fb6-socopilot`, no force-push |
| Pull request | none created, none merged |
| Excluded commit `c354bb325edf6e367b43fd8744d09f8736a91c5d` | not an ancestor of the source branch; not merged, not cherry-picked, not modified |

Preflight was re-verified before the first edit: the remote source branch,
the integration branch and `main` matched the pins above, the working tree
and the index were clean, there was no stash and exactly one worktree.

---

## 2. Files changed

| File | Change |
|------|--------|
| `frontend/src/hooks/useAlertsStream.ts` | Production fix: the in-flight historical-alert request became a principal-generation-scoped record with an identity-safe finalizer. **+77 / −9.** |
| `frontend/src/hooks/useAlertsStream.principalFetchIsolation.test.tsx` | New, 4 deterministic regression tests (dedicated file — see §6). |
| `review-artifacts/alert-stream-fetch-isolation-m4-1-5/*` | This evidence directory. |

Nothing else was touched: no backend file, no auth-lifecycle code, no
tenant-generation semantics, no API contract, no dependency or lockfile,
no CI configuration, no product documentation.

---

## 3. Red baseline — the new tests fail on the exact untouched parent

The test file was copied into a **detached worktree at the exact parent
SHA** `6ff8e50def417e55b24518c9ab6afe9472b551a3`; the production source
there was the untouched parent file.

```
$ git worktree add --detach /tmp/m415-red 6ff8e50def417e55b24518c9ab6afe9472b551a3
$ cp .../useAlertsStream.principalFetchIsolation.test.tsx /tmp/m415-red/frontend/src/hooks/
$ cd /tmp/m415-red/frontend && npx vitest run src/hooks/useAlertsStream.principalFetchIsolation.test.tsx
```

```
 ❯ src/hooks/useAlertsStream.principalFetchIsolation.test.tsx  (4 tests | 3 failed) 327ms
   ❯ … > starts an independent history request for the new principal while the old one is pending
     → expected [ { …(3) } ] to have a length of 2 but got 1
   ❯ … > keeps the flight of the new principal alive when the old request settles
     → expected [ { …(3) } ] to have a length of 2 but got 1
   ❯ … > ignores the failure of a superseded principal
     → expected [ { …(3) } ] to have a length of 2 but got 1

 Test Files  1 failed (1)
      Tests  3 failed | 1 passed (4)
```

Exit code `1`. Raw output: `red-run-6ff8e50.txt`.

**Exact failing assertions.** The first failing assertion is
`expect(alertRequests).toHaveLength(2)` at
`useAlertsStream.principalFetchIsolation.test.tsx:349` — "expected 2 but
got 1": after the handover to principal B, **no second historical request
was ever sent**, because B joined A's promise. The same assertion fails at
`:384` and `:464` for the other two scenarios.

The fourth test ("shares one request between the consumers and the
refetches of the same principal") **passes on the parent** — deliberately.
It is the guard against over-correcting: the fix must not break the
same-principal single-flight behaviour that the parent already had.

The failures are explicit assertion failures, not timeouts.

---

## 4. Green candidate

The candidate patch was applied to the same disposable worktree (the only
delta between the red run and the green run is the production file), and
then to the Arena workspace:

```
$ cd /tmp/m415-red/frontend && npx vitest run src/hooks/useAlertsStream.principalFetchIsolation.test.tsx
 ✓ src/hooks/useAlertsStream.principalFetchIsolation.test.tsx  (4 tests) 366ms
 Test Files  1 passed (1)
      Tests  4 passed (4)
```

Exit code `0`. Raw output: `green-run-candidate.txt`.

---

## 5. Negative controls

Each control was applied as a **temporary mutation of the candidate source
in the disposable worktree** (never on the candidate branch), the focused
test was run, and the candidate file was then restored **byte-for-byte**
(verified by SHA-256: `3566c3210fd6…` identical before and after every
control).

| Control | Mutation | Intended victim | Result |
|---------|----------|-----------------|--------|
| NC-1 | The flight is no longer scoped to the principal generation — a caller joins any running flight. | Test 1 | **caught** — 3 tests failed. `expected [ { …(3) } ] to have a length of 2 but got 1` |
| NC-2 | The finalizer releases the slot unconditionally (`this.fetchInFlight = null`). | Test 2 | **caught** — 1 test failed: `expected [ { …(3) }, { …(3) }, { …(3) } ] to have a length of 2 but got 3` at line 407 — a *third* request appeared, i.e. A's finalizer had erased B's slot. |
| NC-3 | The principal-generation guard of the response is removed (success path). | Stale-A isolation | **caught** — 2 tests failed: `expected [ 'PRINCIPAL-A-HISTORY-MARKER' ] to deeply equal [ 'PRINCIPAL-B-HISTORY-MARKER' ]` — A's late response overwrote B's cache. |
| NC-4 | The same-generation deduplication is bypassed (a joining caller starts its own request). | Test 3 | **caught** — 2 tests failed, including `shares one request between the consumers and the refetches of the same principal` (three requests instead of one). |

**4 of 4 controls were load-bearing.** Raw output per control:
`control-NC-1-no-generation-scoping.txt`,
`control-NC-2-unconditional-finalizer.txt`,
`control-NC-3-no-generation-response-guard.txt`,
`control-NC-4-no-same-generation-dedupe.txt`.

Note that NC-2 fails **only** the finalizer test, and NC-4 fails **only**
the deduplication test — the tests discriminate the two guards instead of
failing together.

---

## 6. Acceptance criteria → concrete assertion

| Criterion (task §5/§6) | Assertion in the new test file |
|---|---|
| A — same-principal deduplication | "shares one request …": a second consumer **and** an explicit `refetch()` produce **one** request (`expect(alertRequests).toHaveLength(1)`), and the response is applied once (`expect(alertTitles()).toEqual([A_TITLE])`). |
| B — different-principal independence | "starts an independent history request …": after the handover, `expect(alertRequests).toHaveLength(2)` and `expect(alertRequests[1].authorization).toBe("Bearer " + TOKEN_B)` — B sent its **own** request, carrying B's token. |
| C — identity-safe finalization | "keeps the flight of the new principal alive …": after A's request settles, an explicit `refetch()` while B is pending must not start a third request (`expect(alertRequests).toHaveLength(2)` at line 407 and at the end of the test). |
| D — stale-result protection | "starts an independent history request …": after A's late success, `expect(alertTitles()).toEqual([B_TITLE])` and the marker A is absent from the store and from the DOM. "ignores the failure of a superseded principal": a stale failure leaves `alertTitles()` at `[B_TITLE]` and the error state at `none`. |
| D — stale result must not clear B's loading state | "keeps the flight …": after A's stale success the loading indicator is still `loading` and the error indicator is `none`. |
| E — safe promise initialization | The flight record is installed before the request body can run; see `INVESTIGATION.md` §3. NC-1…NC-4 all start from this construction. |
| F — teardown behaviour | `teardown()` was not changed; `INVESTIGATION.md` §3 explains why the generation-scoped flight with an identity-guarded finalizer makes that safe. |
| Test 1 — B does not join A's request | "starts an independent history request for the new principal while the old one is pending" (red on the parent). |
| Test 2 — A's finalizer cannot erase B's flight | "keeps the flight of the new principal alive when the old request settles" (red on the parent; killed by NC-2). |
| Test 3 — same-principal work still deduplicates | "shares one request between the consumers and the refetches of the same principal" (passes on the parent; killed by NC-4). |
| Distinct A/B tokens and markers | `TOKEN_A` / `TOKEN_B` minted with `createAccessToken` (claims `sub`, `tenant_id`, `role`); markers `PRINCIPAL-A-HISTORY-MARKER` / `PRINCIPAL-B-HISTORY-MARKER`; the request's `Authorization` header is asserted per request. |
| Real principal transition, not a mutated counter | The transition is driven by `authApi.logout()` and `authApi.login()` of the real `AuthProvider`; `setPrincipal` is never called from the test. |
| Deterministic, no sleep / network | Every historical response is a deferred promise the test resolves; the only `setTimeout(…, 0)` uses are bounded scheduler turns that give the promise chain and React's effect scheduling a chance to run — no assertion depends on a duration, and no request is left to timing. |

**Why a dedicated test file.** The task allows `frontend/src/store/alertPrincipalIsolation.test.tsx`
"or a dedicated tightly scoped test file if justified". The existing file
is 980 lines and covers the *store* lifecycle (queue, detail drawer,
audit, assignees); the behaviour under test here is the **flight
bookkeeping of the hook**, and the harness needs a different module graph
(a fresh controller singleton per test). A separate file keeps both suites
readable and was accepted by the lint gate (`vitest/no-identical-title`,
`vitest/no-focused-tests`, `vitest/no-disabled-tests` — no violations).

---

## 7. Validation gates (candidate workspace)

| # | Gate | Command | Exit | Result |
|---|------|---------|------|--------|
| 1 | Focused regression file | `npx vitest run src/hooks/useAlertsStream.principalFetchIsolation.test.tsx` | 0 | **4 passed / 4** |
| 2 | Existing principal-isolation suite | `npx vitest run src/store/alertPrincipalIsolation.test.tsx` | 0 | **8 passed / 8** |
| 3 | Full frontend suite | `npx vitest run` | 0 | **14 files / 105 tests passed** (baseline on the untouched parent: 13 files / 101 tests — +1 file, +4 tests) |
| 4 | TypeScript | `npx tsc --noEmit -p tsconfig.json` | 0 | clean, no output |
| 5 | Lint | `npm run lint` | 0 | **0 errors, 17 warnings** — identical to the parent baseline; no warning refers to the changed or the new file |
| 6 | Production build | `npm run build` | 0 | built successfully (`✓ built in 2.49s`) |
| 7 | Whitespace | `git -c core.whitespace=cr-at-eol diff --check` | 0 | clean, no output |

Full console output: `validation-gates.txt`.

### Warnings — reported, not reclassified

* **Lint:** 17 warnings, 0 errors — the same 17 as the parent baseline
  (all pre-existing: unused variables and `exhaustive-deps`/`no-console`
  in unrelated files). The count did **not** change.
* **React `act(...)` warnings:** the full suite prints
  `Warning: An update to AuthProvider inside a test was not wrapped in
  act(...)`. The count is **57 on the untouched parent and 57 on the
  candidate** — measured by running the full suite in a second disposable
  worktree at `6ff8e50` and counting the occurrences. The new test file
  therefore adds **no** new act warning.
* The `console.error` line `[SOCopilot] API error 404 on GET
  /api/v1/alerts/…` in the existing isolation suite is pre-existing and
  unchanged.

---

## 8. Limitations and things not run

* **No hosted CI.** The results above are local Vitest runs. GitHub
  Actions must run again on the new PR head before the PR is considered
  ready; the previously observed hosted result for `6ff8e50` does **not**
  validate the new commit.
* **No backend run.** No backend source changed, so no backend suite was
  executed for this task. The backend results quoted in the task
  description belong to the previous head and are not restated here.
* **No browser test.** All evidence is a jsdom/Vitest integration test.
  The websocket path itself was not exercised by the new file (the fake
  socket never opens); the new tests concern the historical fetch only.
* The new test file asserts the *observable* behaviour (requests, store,
  rendered loading/error state). It deliberately does not inspect private
  fields of the controller.
* The `settle()` helper drains a bounded number of promise hops and
  scheduler turns. It is not a sleep and no assertion depends on elapsed
  time, but it is a synchronisation aid: on a pathologically slow host a
  turn could in principle be scheduled later than expected. Every
  assertion is additionally backed by an event that the test itself
  triggers (a resolved deferred response or an awaited login/logout).

---

## 9. Git and safety record

* No rebase, no reset, no amend of an existing commit, no cherry-pick, no
  force push, no ref deletion, no PR creation, no PR merge.
* `main` and the integration branch were **not** mutated; their SHAs are
  unchanged from the preflight (§1).
* The excluded workspace-qualified-login commit
  `c354bb325edf6e367b43fd8744d09f8736a91c5d` was not merged, not
  cherry-picked and not modified.
* The candidate commit is a **direct child** of `6ff8e50…` and was pushed
  with a normal fast-forward push to `arena/53ef0fb6-socopilot` only
  after re-reading the remote ref.
* Both disposable worktrees (`/tmp/m415-red`, `/tmp/m415-base`) were
  removed after the runs; exactly one worktree remains.
