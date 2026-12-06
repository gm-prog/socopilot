# M4.1.2 — Authentication Operation Sequencing: Phase A investigation note

Read-only investigation of the authentication lifecycle in
`gm-prog/socopilot` at parent commit `47e079817089600e91d5bb173a59904e8ed4574c`.

Scope of this note: which code paths produce out-of-order side effects, which
operations need serialization, which protections are possible client-side, and
which guarantees are *not* achievable without a backend/session change.

---

## 1. Files inspected

| File | Why it matters |
| --- | --- |
| `frontend/src/context/AuthContext.tsx` | The single owner of React auth state; every identity transition funnels through `applyAuthState`. |
| `frontend/src/api/auth.ts` | Token storage, cross-tab broadcast, `refreshAccessToken`, `fetchWithAuth`, `loginRequest`, `logoutRequest`, `fetchProfile`. |
| `frontend/src/store/tenantScope.ts` | Principal identity + principal generation (M4.1.1). Separate concern from auth-operation sequencing. |
| `frontend/src/store/alertStore.ts` | Tenant-scoped state that a principal reset clears. |
| `frontend/src/hooks/useAlertsStream.ts` | Authenticated websocket; consumes `token`, `isAuthenticated`, `refreshSession`, `logout`. |
| `frontend/src/lib/websocketManager.ts` | Socket lifecycle; `onAuthFailure` calls `refreshSession()` then `logout()`. |
| `frontend/src/api/client.ts`, `src/api/copilot.ts` | The only two `fetchWithAuth` callers. |
| `frontend/src/components/auth/ProtectedRoute.tsx` | Renders `status === "loading"` as a full-screen spinner; a stuck `loading` status hides the whole app. |
| `backend/app/api/v1/auth.py` | Cookie behaviour: `login` sets `soc_refresh_token`, `refresh` reads it (no rotation), `logout` deletes it. |
| `backend/app/core/security.py` | `create_refresh_token` / `validate_refresh_token`; refresh tokens are stateless JWTs with a `type` marker. |

Callers of `refreshAccessToken()`: `api/auth.ts` itself (`fetchWithAuth`,
twice) and `context/AuthContext.tsx` (`refreshSession`, `restoreSession` ×2).
Callers of `fetchWithAuth()`: `api/client.ts` (all alert/copilot CRUD) and
`api/copilot.ts`. Direct writers of the access-token key: only
`api/auth.ts::persistAccessToken` / `clearStoredAccessToken`.

---

## 2. Finding A — `AuthContext` has no auth-operation generation

`tenantScope.ts` has a principal generation, but it answers a different
question ("whose data may be shown?"). It does not answer "may this async
auth operation still publish an identity?".

`AuthContext` has six async paths that all call `applyAuthState` after an
`await`:

- `login()` → `loginRequest()` → `resolveProfile()`
- `logout()` → `logoutRequest()`
- `refreshSession()` → `refreshAccessToken()` → (`resolveProfile()`)
- `restoreSession()` → `resolveProfile()` / `refreshAccessToken()`
- the cross-tab event callback → `resolveProfile()` / `refreshAccessToken()`
- `applyAuthState()` itself

None of them capture an identity of their own. A response that arrives after
the operation it belonged to has been superseded calls `applyAuthState`
unconditionally, and `applyAuthState` calls `setPrincipal()` — so a stale
response can *re-establish* a principal and re-authenticate the UI.

Concretely reproducible sequences:

1. `restoreSession()` is in flight on `/auth/me`. A cross-tab `logout` event
   arrives and clears the session. The stale `/auth/me` response then
   resolves and calls `applyAuthState(token, profile, "authenticated")` — the
   session is restored *after* the logout.
2. `login()` A is in flight; `login()` B is started later and completes.
   A's slower response resolves afterwards and overwrites B's profile, token,
   principal and status. "Newest intent wins" is violated — "last response
   wins" is what happens.
3. `refreshSession()` fails (network error) after a newer `login()` has
   succeeded. The stale failure calls `applyAuthState(null, null,
   "unauthenticated")` and logs the freshly authenticated user out.

## 3. Finding B — `refreshAccessToken()` performs side effects of its own

`api/auth.ts::refreshAccessToken` is documented as returning a token, but it
does much more:

- on success it calls `persistAccessToken(accessToken, "token_update")` —
  it writes the access token to `localStorage` **and** broadcasts a
  `token_update` event to every other tab;
- on a non-OK response it calls `handleRefreshRouteUnauthorized()`, which
  clears the **entire** `localStorage` and `sessionStorage` of the origin and
  redirects to `/login`;
- when the shared promise resolves falsy it calls `clearStoredAccessToken()`,
  which removes the token and broadcasts a `logout` event to every tab;
- it shares a single module-level `refreshPromise`, so several callers await
  one request — but each caller then has no way to tell whether the result is
  still relevant to it.

Consequences:

- A stale refresh can overwrite a newer login's token in storage and tell
  every other tab that a new token was issued.
- A stale refresh *failure* clears the token that a newer login just wrote,
  and broadcasts a `logout` to all tabs — logging a healthy session out
  because an obsolete request failed.
- `handleRefreshRouteUnauthorized` clears unrelated origin storage. That is
  outside this task's scope to redesign, but the *trigger* for it must be
  guarded: a stale refresh must not be able to nuke storage or redirect.
- A refresh started under principal A that completes after principal B has
  logged in publishes A's token as if it were current.

A generation check *after* `await refreshAccessToken()` in the caller is not
sufficient, because the damage (storage write, broadcast, storage clear,
redirect) has already happened inside the helper.

## 4. Finding C — `fetchWithAuth()` can replay a request under a new principal

`fetchWithAuth()` reads the stored token, optionally refreshes it if the JWT
looks expired, sends the request, and on `401` refreshes and **retries with
the refreshed token**.

Nothing ties the retry to the identity that issued the original request. A
request started under principal A can therefore be replayed with principal
B's token: the backend then answers with B's data, in a response that lands
in A's component. The same path can also call `handleRefreshRouteUnauthorized`
(clear-all-storage + redirect) because of a 401 that belongs to a superseded
operation.

## 5. Finding D — login publishes the access token before profile verification

`AuthContext.login()` does:

```
const accessToken = await loginRequest(email, password);
persistAccessToken(accessToken, "login");     // <- published here
const profile = await resolveProfile(accessToken);
```

The token is written to storage and broadcast to other tabs *before* the
profile is verified. If the profile request fails, the code calls
`clearStoredAccessToken()` — but between the two, other tabs have already
seen a "login" event and may have started their own profile fetch with an
identity that was never confirmed.

Additionally, `loginRequest()` sets the `soc_refresh_token` HttpOnly cookie
server-side at that moment, so the server-side session already exists even if
the client decides the login failed.

## 6. Finding E — logout is not immediate

`AuthContext.logout()` awaits `logoutRequest()` (a network round trip)
*before* clearing the stored token and calling `applyAuthState(null, null,
"unauthenticated")`. During a slow or hanging logout request:

- the UI still shows the authenticated user;
- the tenant-scoped store still holds the previous tenant's alerts, notes,
  detail and audit trail;
- the authenticated websocket stays open.

The local logout must happen at user-intent time; the server call is a
separate concern that must never be able to restore local state.

## 7. Finding F — cross-tab event handling

`api/auth.ts` broadcasts `{ action, timestamp }` on
`localStorage["socopilot_auth_broadcast"]` and additionally dispatches an
in-page `CustomEvent` so the originating tab sees its own change (the
`storage` event is not delivered to the writing tab).

Issues found:

- The message carries only `action` and `timestamp`. There is no operation
  identity, so a delayed event is indistinguishable from a fresh one. A
  timestamp is not a correctness mechanism: it is not monotonic across tabs
  and it is forgeable/clockskew-prone.
- `AuthContext`'s subscriber treats the payload as authoritative: a `logout`
  message clears the session, a `login`/`token_update` message triggers a
  profile fetch for whatever token is in storage *at that moment*, and the
  result is applied without checking whether it is still current. A stale
  cross-tab profile response can therefore restore a previous principal.
- The subscriber re-subscribes on every `token`/`user` change (its effect
  depends on `token` and `user`), which means the listener identity churns
  and in-flight handlers can observe a mixed pair of old/new values.
- `handleRefreshRouteUnauthorized()` clears all origin storage, which
  includes keys this application does not own.

## 8. Finding G — the shared HttpOnly refresh cookie

`backend/app/api/v1/auth.py`:

- `POST /auth/login` → `set_cookie("soc_refresh_token", …, httponly=True,
  samesite="lax")`. **All tabs of the origin share this cookie.**
- `POST /auth/refresh` → reads the cookie, mints a new access token. It does
  **not** rotate the cookie.
- `POST /auth/logout` → `delete_cookie("soc_refresh_token")`. The handler
  documents explicitly that there is no server-side revocation: the server
  keeps no denylist, so a captured refresh cookie stays valid until it
  expires.

This creates an ordering problem that no client-side generation can fix.
Across two tabs, a late `Set-Cookie` from an earlier login can arrive after a
logout's `delete_cookie` and re-create the cookie; the browser has already
processed the response by the time any JavaScript runs. A tab-local epoch
cannot order HTTP responses that the browser has already applied.

The narrow, safe client-side mitigation would be to serialise the *requests*
that mutate the shared cookie (login and logout) with the Web Locks API, so
that two tabs cannot have a login and a logout in flight at the same time.

### Decision: the Web Locks API is **not** used

The Web Locks API was examined and deliberately **not** adopted:

1. **It cannot deliver the guarantee it looks like it delivers.** A lock
   orders the *requests*. The browser applies `Set-Cookie` and
   `delete_cookie` when the *response* arrives. A response that was already
   on the wire when the lock was taken can still land after the newer
   response and re-create the cookie. The lock reduces the window; it does
   not close it.
2. **It is not universally supported.** `navigator.locks` is not available
   in every browser the console has to run in (notably Safari), so the
   behaviour would differ per browser -- exactly the kind of divergence a
   security control must not have.
3. **It is not testable in this repository.** The frontend has no browser
   harness (`frontend/package.json` has no Playwright/Cypress/Puppeteer
   dependency and there is no local browser cache), and jsdom does not
   implement `navigator.locks`. Adopting it would mean shipping a code path
   that cannot be executed by any gate in the repository.

**This is a limitation to report, not a guarantee to claim.** The real fix
needs a backend session design (refresh-token rotation with a token family,
or a server-side denylist) which is explicitly out of scope for this task
and would require a migration and a separate proposal.

## 9. Every direct token mutation found

| Location | Mutation |
| --- | --- |
| `api/auth.ts::persistAccessToken` | Writes/removes `localStorage["socopilot_access_token"]`, writes the broadcast key, dispatches the in-page event. |
| `api/auth.ts::clearStoredAccessToken` | `persistAccessToken(null, "logout")`. |
| `api/auth.ts::handleRefreshRouteUnauthorized` | `localStorage.clear()` + `sessionStorage.clear()` + `window.location.href = "/login"`. |
| `api/auth.ts::refreshAccessToken` | Calls `persistAccessToken` on success and `clearStoredAccessToken` on failure — i.e. the helper owns the side effects. |
| `context/AuthContext.tsx::login` | Calls `persistAccessToken` before profile verification. |
| `context/AuthContext.tsx::logout` | Calls `clearStoredAccessToken` after the server round trip. |

## 10. Operations that need serialization

| Operation | Needs an identity? | Notes |
| --- | --- | --- |
| `login` | yes | Newest intent wins, even if an older response lands later. |
| `logout` | yes | Must clear local state at intent time. |
| `restoreSession` | yes | Must not resurrect a session after a logout. |
| `refreshSession` | yes | A failed refresh must not log out a newer principal. |
| cross-tab event handling | yes | A stale event must not restore a previous principal. |
| `refreshAccessToken` | yes | It is the shared low-level helper; it must not publish or clear on its own. |
| `fetchWithAuth` retry | yes (principal) | Must not replay a request under a different principal. |
| profile fetch | yes | Stale profile must not establish a principal. |

## 11. What can be done client-side

- A monotonic **authentication-operation generation**, separate from the
  tenant principal generation, that every async auth operation captures at
  start and re-checks before each side effect.
- A second, **cross-tab epoch** that orders the messages of one tab among
  themselves without superseding the local operations.
- Moving token persistence out of `refreshAccessToken()` into an explicit,
  guarded commit step, so the helper stops owning side effects.
- Capturing the principal generation in `fetchWithAuth()` and refusing to
  replay a request when the principal changed.
- Publishing the access token only after the profile has been verified.
- Performing the local part of logout synchronously at user-intent time and
  treating the server call as a separate, non-restoring operation.
- Reconciling cross-tab events against the *current* canonical storage state
  and the current operation identity, instead of trusting the event payload.
- Ordering the cross-tab messages of one tab with a shared, monotonic
  sequence, so that a stale message can be dropped instead of applied.

## 12. What cannot be guaranteed client-side

- **Server-side revocation.** The backend keeps no denylist and does not
  rotate refresh tokens; a captured refresh cookie remains valid until it
  expires. Nothing in the frontend changes that.
- **Ordering of already-in-flight cookie responses.** The browser applies
  `Set-Cookie` / `delete_cookie` when the response arrives. A client-side
  lock orders *requests*; it cannot reorder responses the browser has already
  processed.
- **Real cross-tab behaviour in the current test environment.** The
  repository has no Playwright, Cypress or other browser harness
  (`frontend/package.json` has no browser dependency, and no
  `~/.cache/ms-playwright` exists), so cross-tab cookie and `storage`-event
  behaviour can only be exercised with jsdom simulations. This must be
  labelled as such and not presented as real-browser evidence.

## 13. What was implemented (M4.1.2)

| Concern | Implementation |
| --- | --- |
| Authentication-operation generation | `frontend/src/api/authOperation.ts` -- `beginAuthOperation`, `captureAuthOperation`, `beginCrossTabOperation`, `isAuthOperationCurrent`, `isCrossTabOperationCurrent`. Separate from the tenant principal generation of `frontend/src/store/tenantScope.ts`. |
| One controlled owner of the access token | `frontend/src/api/auth.ts` -- `publishAccessToken()` and `revokeAccessToken()` are the only writers of `socopilot_access_token`; both refuse to act for a superseded operation. |
| `refreshAccessToken()` without side effects | `frontend/src/api/auth.ts` -- the helper now returns `{ token, unauthorized }` and neither publishes nor clears. The owner decides. |
| Login verifies the profile first | `frontend/src/context/AuthContext.tsx` -- `login()` resolves the profile, checks the operation and only then publishes the token and establishes the principal. |
| Immediate local logout | `frontend/src/context/AuthContext.tsx` -- `logout()` revokes the token and closes the session synchronously; the server request happens afterwards and can never restore local state. |
| 401 retry bound to the identity | `frontend/src/api/auth.ts` -- `fetchWithAuth()` captures the principal generation and the operation generation and replays the request only when both are unchanged. |
| Cross-tab messages without credentials | `frontend/src/api/auth.ts` -- the message carries `{ action, sequence, origin, timestamp }`; the receiving tab always reads the canonical state from `localStorage` and verifies the identity against the backend. |
| Stale cross-tab messages | The message sequence is shared through `localStorage`; a message older than the newest one the subscription handled is dropped. The cross-tab epoch additionally stops an outdated message from publishing the token it carried. |

See `EVIDENCE.md` for the executed verification.
