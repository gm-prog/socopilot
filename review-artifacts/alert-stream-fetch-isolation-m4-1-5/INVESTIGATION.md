# Investigation — M4.1.5, principal-scoped historical alert fetches

Source under investigation: `frontend/src/hooks/useAlertsStream.ts`
Investigated parent: `6ff8e50def417e55b24518c9ab6afe9472b551a3`

Every statement below was verified against the source at the pinned parent
SHA. Line numbers refer to the **parent** file unless stated otherwise.

---

## 1. The race, step by step

The controller keeps **one** in-flight request for the historical-alert
query. At the parent:

```
frontend/src/hooks/useAlertsStream.ts:58   private fetchInFlight: Promise<void> | null = null;
```

| # | Event | Source |
|---|-------|--------|
| 1 | Principal A is authenticated. `useAlertsStream` registers a consumer, `sync()` installs the config and calls `fetchHistoricalAlerts()`. The request for A's history starts and stays pending. | `useAlertsStream.ts:71-83`, `:87-104` |
| 2 | A new identity is established. `AuthContext.applyAuthState()` calls `setPrincipal(nextPrincipal)` **synchronously**; `setPrincipal` bumps the monotonic principal generation and resets every tenant-scoped store. | `context/AuthContext.tsx:164`, `store/tenantScope.ts:116-124` |
| 3 | The stream configuration switches to B: the token in the consumer config changes, so `isSameConfig()` is false, `sync()` tears the old stream down, installs B's config and calls `fetchHistoricalAlerts()` again — **while A's promise is still pending**. | `useAlertsStream.ts:87-104` |
| 4 | The current implementation sees a non-null global `fetchInFlight` and returns **A's promise** to B. B never issues a request of its own. | `useAlertsStream.ts:135-137` |
| 5 | A eventually resolves or rejects. The generation guard suppresses the stale cache write, but **B did not get a request at all**: B's historical queue stays empty and `isLoading` stays `true` until some later re-registration or refetch happens. | `useAlertsStream.ts:151-154`, `:158-160` |
| 6 | A's `finally` assigns `this.fetchInFlight = null` **unconditionally**. If B had installed a newer promise in the meantime, A's finalizer erases B's slot; the next B `refetch()` then starts a duplicate request instead of joining B's running one. | `useAlertsStream.ts:168-170` |

The two races are coupled: race (4) hides race (6) in the current code,
because B never installs a promise of its own. Fixing (4) without fixing
(6) would expose (6) directly — which is exactly what negative control
NC-2 demonstrates.

---

## 2. Questions the investigation had to answer

### Does `getPrincipalGeneration()` change on logout and on a new principal login?

Yes, in both cases, and always through the real production path:

* `AuthContext.applyAuthState()` (`context/AuthContext.tsx:164`) calls
  `setPrincipal(nextPrincipal)` on **every** identity transition — login,
  logout, session restore, cross-tab event.
* `setPrincipal()` (`store/tenantScope.ts:116-124`) compares the principal
  key and, when it differs, increments `currentGeneration` **before** it
  resets the tenant-scoped stores.
* A logout sets the principal to `null` → generation +1. A subsequent login
  of B sets a different principal → generation +1 again.
* A refresh of the **same** principal calls `setPrincipal(principal)` with
  an unchanged key → the function returns early → **the generation does not
  change** and the tenant-scoped caches survive. This is the documented
  "no flicker on refresh" behaviour and it must not be broken.

So a principal handover in the test harness moves the generation at least
twice (logout → login), and the new principal always carries a generation
that differs from the one the old request was started in.

### Is a refresh for the same principal intended to preserve the generation and cache?

Yes. `setPrincipal` is a no-op for an unchanged principal key, so a token
renewal keeps both the generation and the analyst workspace. A
generation-scoped flight therefore **joins** across a same-principal
refresh: the refresh does not change the generation, so the running request
is still the request of the current principal. The fix does not alter this.

### Can a stale A request update B's `isLoading`, error state or alert store through any path other than the already-present generation guards?

No, not through the controller. Both the success path
(`useAlertsStream.ts:151-156`) and the failure path
(`useAlertsStream.ts:158-167`) re-check `generation !==
getPrincipalGeneration()` **before** every state mutation, and both return
early when the principal changed. The websocket path is guarded separately
and identically in `startStream()` (`useAlertsStream.ts:181-190`).

One caveat was checked explicitly: `fetchWithAuth()` (`api/auth.ts:602`)
captures the principal generation of the request and refuses to replay a
401 after the identity changed, so a stale request cannot be re-sent under
B's token either.

The gap was never the *write* path — it was that **B never had a request
whose result it could write**.

### Can A's finalizer clear a newer B flight?

Yes. `finally { this.fetchInFlight = null; }` (parent `:169`) has no
identity check at all. It clears whatever is in the slot, including a
promise that a newer principal installed in the meantime.

### Does `sync()` call `fetchHistoricalAlerts()` on principal/token changes and on same-configuration re-registration?

Yes, in both cases:

* `sync()` (`useAlertsStream.ts:87-104`): a **changed** config → tear down,
  install, `startStream()`, `void this.fetchHistoricalAlerts()`. An
  **unchanged** config → `this.fetchHistoricalAlerts()` directly.
* `registerConsumer()` (`:96-108`) calls `sync()`, so every additional
  consumer of the hook triggers a historical fetch attempt.

### Can React StrictMode or multiple hook consumers cause duplicate calls, and does the proposed change preserve intended same-principal single-flight behavior?

Multiple consumers and re-registrations *do* call
`fetchHistoricalAlerts()` repeatedly; the single-flight slot is what makes
that cheap. The fix keeps that behaviour for the **same** generation
(a joining caller returns the running promise and issues no request) and
makes it deliberately *not* apply across generations.

StrictMode double-mounting is not a special case: the consumer effect
tears down and re-registers, and both attempts belong to the same
generation, so the second one joins the first.

### What is the smallest harness that reproduces the race using the public hook and the real `AuthProvider`?

The harness in `frontend/src/hooks/useAlertsStream.principalFetchIsolation.test.tsx`:

* the real `AuthProvider` (login/logout drive the real principal
  transition),
* the real `useAlertsStream` hook in a component,
* the real API client and the real `fetchAlerts` — only `global.fetch` and
  `WebSocket` are replaced,
* a deferred promise per historical request, so the order of the two
  principals' responses is decided by the test, not by timing.

No private field of the controller is inspected; every assertion is about
observable requests, the alert store and the rendered loading/error state.

---

## 3. Design decision

The in-flight slot became a **record** instead of a bare promise:

```ts
interface AlertFetchFlight {
  principalGeneration: number;   // which principal the request belongs to
  token: symbol;                 // which request this is
  promise: Promise<void>;        // the request
}
```

* **Same generation → join.** `running.principalGeneration === generation`
  returns `running.promise`. Several consumers, a re-render, a
  same-configuration re-registration and an explicit `refetch()` therefore
  send the history exactly once.
* **Different generation → independent request.** A caller of another
  principal does not join; it installs a request of its own. The old
  request is not cancelled (cancellation is out of scope) but its result
  stays unusable because the generation guard rejects it.
* **Identity-safe finalization.** The finalizer releases the slot only when
  the slot still holds *this* request (`this.fetchInFlight?.token ===
  token`). A request of a superseded principal can no longer erase the slot
  of the current principal, and it can no longer erase the slot of a
  *same*-generation replacement either — the token is unique per request,
  which a generation comparison would not be.

### Why the initialization order is safe

The request body runs inside `Promise.resolve().then(async () => { … })`,
and the flight record is installed synchronously **before** that
microtask can run:

```ts
const token = Symbol("historical-alert-fetch");
const promise = Promise.resolve().then(async () => { /* … finally … */ });
const flight = { principalGeneration: generation, token, promise };
this.fetchInFlight = flight;          // ← runs before the body starts
```

An async IIFE runs synchronously up to its first `await`; a request that
failed *before* that `await` would reach its `finally` while the slot was
still empty, and a naive identity check would then compare against a slot
that did not hold the request yet. Deferring the body by one microtask
removes that window completely: when the finalizer runs, the slot has
always held a record, and the token comparison decides the question.

The deferral also keeps the observable ordering identical to the parent:
`updateState({ isLoading: true, error: null })` still happens
synchronously inside `fetchHistoricalAlerts()`, before the request is
issued.

### Why `teardown()` was left alone

`teardown()` only disposes the websocket manager and the ingest buffer; it
does not touch the flight slot. Leaving it alone is safe with the new
record, because:

* a logout moves the principal generation, so the next principal cannot
  join the old flight anyway;
* the finalizer can no longer erase a newer flight, so a flight that
  outlives a teardown is harmless.

Changing the teardown would have been a larger lifecycle change than the
finding requires.

---

## 4. Scope

Only `frontend/src/hooks/useAlertsStream.ts` changed. No auth logic, no
tenant-generation semantics, no API contract, no backend file, no CI
configuration and no product documentation was touched.
