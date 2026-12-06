# M4.1.3 — Phase A investigation note

Read-only investigation of the M4.1.2 candidate `d824a86` in
`gm-prog/socopilot`.  No file was modified while this note was written.

---

## 1. The state that is shared and the state that is not

| State | Where | Shared between tabs? |
| --- | --- | --- |
| Access token | `localStorage["socopilot_access_token"]` (`api/auth.ts`) | **yes** |
| Refresh cookie | `soc_refresh_token`, HttpOnly, set by `POST /auth/login` | **yes** (one cookie per origin) |
| Broadcast payload | `localStorage["socopilot_auth_broadcast"]` | yes |
| Sequence counter | `localStorage["socopilot_auth_sequence"]` | yes |
| Principal identity + generation | `store/tenantScope.ts` (module memory) | no |
| Authentication-operation generation | `api/authOperation.ts` (module memory) | no |
| React auth state | `context/AuthContext.tsx` | no |

The backend (`backend/app/api/v1/auth.py`) mints access tokens with the
claims `sub` (user id), `tenant_id`, `role`, `exp` (`backend/app/core/security.py`).
The access token lives 60 minutes, the refresh cookie 7 days.  `/auth/refresh`
mints a token from the cookie alone; it does **not** rotate the cookie, and
`/auth/logout` only deletes it — there is no server-side revocation.

## 2. P1-A — the cross-tab token exposure

### The exact sequence

1. Tab A is authenticated as principal A.  `AuthContext.applyAuthState`
   called `setPrincipal(A)`, so the tenant-scoped store holds A's alerts.
2. Tab B logs in as principal B.  `AuthContext.login()` verified B's profile
   and then called `publishAccessToken(tokenB, operation, "login")`
   (`api/auth.ts`), which wrote `tokenB` into the **shared**
   `localStorage["socopilot_access_token"]` and broadcast a `"login"`
   message.
3. Tab A's cross-tab subscriber (`AuthContext`, the `subscribeToAuthEvents`
   effect) received the message, read `getStoredAccessToken()` — which is
   now `tokenB` — and started `resolveProfile(tokenB)`, i.e. a `GET
   /auth/me` with `Authorization: Bearer tokenB`.
4. **While that request was in flight**, any request that Tab A made went
   through `fetchWithAuth()`, which read the **shared** key
   (`api/auth.ts`: `let token = getStoredAccessToken();`) and therefore sent
   `Authorization: Bearer tokenB` — while Tab A's React state, its principal
   and its tenant-scoped store still described principal A.
5. The backend answered with **B's** data.  `useAlertsStream` /
   `api/client.ts` handed the response to the tenant-scoped store.  The
   M4.1.1 guard (`getPrincipalGeneration()`) did **not** discard it: the
   principal generation only changes when the principal changes, and it had
   not changed yet — Tab A still believed it was A.
6. Only when Tab A's `/auth/me` response arrived did `applyAuthState` switch
   the principal and reset the store.

The exposure window is exactly *"B's token is in the shared storage"* →
*"Tab A finished verifying it"*.  Nothing in the request path prevented a
request from using the shared token in that window: the M4.1.2 generation
guard orders the *operations*, it does not bind a *credential* to a
*verified identity*.

The same gap exists without any cross-tab event at all: `fetchWithAuth()`
reads the shared key on every call, so any tab that writes it changes the
credential every other tab uses.

### The affected state

* the tenant-scoped alert store (`store/alertStore.ts`) — B's alerts in A's
  workspace;
* the selected alert detail and its mutations;
* the websocket (`useAlertsStream` uses the React `token`, so the socket
  used A's token while the HTTP path used B's — the two paths disagreed);
* `ProtectedRoute` and every component that reads `auth.token`.

## 3. P1-B — the refresh flight is not scoped to a principal

`api/auth.ts::refreshAccessToken()` keeps one module-level `refreshPromise`.
Every caller — `fetchWithAuth()` (two call sites), `AuthContext.refreshSession()`
and `AuthContext.restoreSession()` — awaits the same promise.

The M4.1.2 guards check the *caller's* operation after the await, but they
cannot undo the fact that **the caller joined a flight that belongs to
somebody else**:

```
A: refreshSession()  -> flight F starts (principal A)
B: login()           -> the principal and the auth generation change
B: refreshSession()  -> joins flight F (it is still in flight)
F resolves with A's access token
   -> B publishes A's token (storage + broadcast)   <-- cross-principal credential
F resolves with HTTP 401
   -> B calls handleSessionExpired() -> storage wipe + redirect to /login
```

Both outcomes are reachable in one tab: the websocket's `onAuthFailure`
calls `refreshSession()` while the user logs in through the login form.
The flight keying has to be inside the flight, not only at the consumer.

## 4. P2-A — the sequence allocation is not atomic

`nextAuthSequence()` reads `localStorage["socopilot_auth_sequence"]`,
increments it in memory and writes it back.  Two tabs that allocate at the
same time get the **same** number.  `subscribeToAuthEvents()` rejects
`sequence < lastHandledSequence` but accepts `sequence === lastHandledSequence`,
so two different messages with the same number are both applied, in arrival
order — the tabs can therefore end up with different principals.

The shared counter also means the allocation depends on a *write* to shared
storage, which is exactly what the token isolation must get rid of.

## 5. P2-B — the session expiry wipes the whole origin

`handleSessionExpired()` (guarded, but still) executes
`window.localStorage.clear()` and `window.sessionStorage.clear()`.  That
deletes every key of every application on the origin, not only SOCoPilot's
authentication state.  The existing test `api/auth.test.ts` ("clears storage
and redirects on a 401 from the refresh route") asserts exactly that
behaviour and has to be updated.

## 6. Why a generation check after `await` is not enough

The M4.1.2 guards answer "may this operation still publish?".  They do not
answer "is this credential mine?".  The second question can only be
answered by binding the credential to the identity that was verified:
a request must use the token of the identity the tab has **verified and
adopted**, never "whatever is in the shared storage right now".

## 7. What the backend does and does not allow

* The backend **cannot** tell two tabs apart: one refresh cookie per origin.
* The backend has no revocation, so a client-side ordering can never be
  presented as a server-side guarantee.
* The backend *can* be used to obtain a tab-local credential: `/auth/refresh`
  mints an access token from the shared HttpOnly cookie, and `/auth/me`
  verifies which principal that token belongs to.

## 8. Where the boundaries are

* Backend session design (rotation, denylist, per-tab sessions) stays out of
  scope — it needs a migration and a separate proposal.
* The shared HttpOnly cookie race is **not** solved by this task; only the
  client-side credential isolation is.
* The M4.1, M4.1.1 and M4.1.2 protections must keep working: the tenant
  principal generation, the stale alert/detail/mutation guards, the websocket
  flush isolation and the authentication-operation generation.
