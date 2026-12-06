# M4.1.4 — Phase A investigation note

Read-only analysis of the three review findings of M4.1.3, carried out
against the M4.1.3 candidate `8be647a` in `gm-prog/socopilot`.

---

## 1. The state that is shared and the state that is not

| State | Where | Shared between tabs? |
| --- | --- | --- |
| Canonical access token | `localStorage["socopilot_access_token"]` | **yes** (a *candidate*, never a credential) |
| Tab-local credential | `api/authCredential.ts` (module memory) | no |
| Refresh cookie | `soc_refresh_token`, HttpOnly, set by `POST /auth/login` | **yes** (one cookie per origin) |
| Cross-tab payload | `localStorage["socopilot_auth_broadcast"]` | yes (carries no credential) |
| Sequence counter | `localStorage["socopilot_auth_sequence"]` | yes (ordering metadata) |
| Principal identity + generation | `store/tenantScope.ts` (module memory) | no |
| Authentication-operation generation / cross-tab epoch | `api/authOperation.ts` (module memory) | no |
| React auth state | `context/AuthContext.tsx` | no |

The backend (`backend/app/api/v1/auth.py`) mints access tokens with the
claims `sub`, `tenant_id`, `role`, `exp`
(`backend/app/core/security.py`).  `/auth/refresh` mints a token from the
shared cookie alone; it does **not** rotate the cookie, and `/auth/logout`
only deletes it — there is no server-side revocation.

## 2. Finding A (P1) — the anonymous request path used an unverified token

### The exact sequence

`fetchWithAuth()` in `api/auth.ts` had two 401-handling paths.  The second
one (the retry) read:

```ts
  if (principal) {
    if (!tokenBelongsToPrincipal(outcome.token, principal)) {
      return response;
    }
    publishAccessToken(outcome.token, principal, operation);
  }

  const retryHeaders = {
    ...requestHeaders,
    Authorization: `Bearer ${outcome.token}`,
  };
  return fetch(input, { ...init, credentials: "include", headers: retryHeaders });
```

The `principal` guard covered only the *publication*.  When `principal` was
`null` — the tab acts as nobody, no credential in the vault — the code fell
through to the retry and sent `Authorization: Bearer <token>` where
`<token>` was whatever the **origin-wide refresh cookie** returned.  The
M4.1.3 comment stated the reasoning explicitly:

> A tab that acts as *nobody* has no identity that a foreign token could be
> confused with.  The token it sends comes from its own session cookie, and
> it is used for this request only: it is not adopted, because an identity
> has to be verified before it may be adopted.

The reasoning is wrong in the place that matters.  "Not adopted" only says
the token is not *stored*; the request still *carries* it, and the request
is the security boundary: the backend answers it with the data of the
principal the token belongs to.  A tab that has not verified an identity
has no identity to confuse the token with — that is exactly the problem.

Concretely, on `8be647a`:

1. The tab has no principal and no tab-local credential (it is anonymous,
   or its session was cleared).
2. `GET /api/v1/alerts` → 401.
3. `POST /auth/refresh` → the shared cookie belongs to principal B → the
   backend returns **B's** access token.
4. `fetchWithAuth()` replays `GET /api/v1/alerts` with `Bearer <B's token>`
   and hands **B's response** to the anonymous caller.

The legitimate path exists and was kept: `restoreSession()` refreshes and
then verifies `GET /auth/me` before it adopts anything.  Only the *request*
path was unsafe.

## 3. Finding B (P2) — the session expiry reset the ordering counter

`handleSessionExpired()` removed three keys:

```ts
export const SOCOPILOT_AUTH_STORAGE_KEYS = [
  ACCESS_TOKEN_KEY,
  AUTH_BROADCAST_KEY,
  AUTH_SEQUENCE_KEY,
] as const;
```

`socopilot_auth_sequence` is the shared counter of the total order
(`api/authOrder.ts`).  It is **ordering metadata**, not a credential: it
carries no secret and grants no access.  Removing it has this effect:

1. Tab A is running.  It has observed sequence *N* — both in the shared
   counter and in its own module-level high-water mark (`localSequence`).
2. The session expires.  The shared counter is deleted.  Tab A's
   in-memory high-water mark is still *N*.
3. A **newly loaded** tab B starts with a fresh module-level counter
   (`localSequence = 0`) and reads the (now missing) shared counter → 0.
   It allocates sequence **1**.
4. Tab B publishes its event with sequence 1.
5. Tab A evaluates `isAuthOrderApplicable({sequence: 1})` against its
   current order *N*: `1 < N` → the event is **dropped as stale**.

Tab B's events are invisible to tab A until its counter climbs past *N*.
The two tabs never agree on an identity again.

The review's preferred correction is the one that was implemented: keep
the ordering metadata, remove only the credential and the broadcast state
that actually need cleanup.

## 4. Finding C (P2) — the `intent` handler used the wrong guard

`context/AuthContext.tsx` had two asynchronous cross-tab handlers.  The
`login` / `token_update` handler used the **cross-tab epoch**:

```ts
  const profile = await resolveProfile(candidate);
  if (!isCrossTabOperationCurrent(operation)) return;
```

The `intent` handler used the **local generation**:

```ts
  const profile = await resolveProfile(candidate);
  if (!isAuthOperationCurrent(operation)) return;
```

`isAuthOperationCurrent()` checks the local generation and compares the
newest *identity-affecting* foreign order with the operation's own order.
It does **not** look at the cross-tab epoch.  The epoch is what distinguishes
"a newer cross-tab event replaced this one" from "a local intent replaced
this one" — and the `intent` handler is exactly the path where a newer
cross-tab event (`beginCrossTabOperation`, which does *not* bump the local
generation) can arrive while the profile is in flight.

With the wrong guard, a stale `intent` verification published its own
candidate after a newer cross-tab event had already advanced the epoch:

* the `intent` handler calls `beginCrossTabSupersede()` → the generation
  is bumped to *G+1*;
* a newer `token_update` arrives → `beginCrossTabOperation()` → the epoch
  is bumped to *E+2*, the generation stays *G+1*;
* the stale `intent` resolves → `isAuthOperationCurrent()` sees
  `generation === G+1` ✓ and `highestForeignIdentityOrder` equal to its own
  order ✓ → **the guard passes** → the stale candidate is published.

A second, related gap: **neither** handler checked that the candidate was
still the canonical one.  The candidate was read from the shared storage
before the (asynchronous) `/auth/me` request; if another tab committed a
newer token in the meantime, the profile that came back belonged to a token
that was no longer canonical, and it was published anyway — including as the
tab-local credential.

## 5. Why the fix is where it is

| Finding | Fix | Why there |
| --- | --- | --- |
| A | `fetchWithAuth()` returns the original 401 for an anonymous caller | the *request* is the boundary; `restoreSession()` keeps the legitimate refresh-and-verify path |
| B | the sequence counter survives the expiry | it is ordering metadata; the alternative (a cross-tab reset/epoch protocol) is a much larger design with no additional guarantee |
| C | the `intent` handler uses `isCrossTabOperationCurrent()`, and both handlers check the freshness of the candidate | the epoch is the guard that distinguishes a replaced cross-tab event from a superseded local intent; the freshness check is the guard that survives a candidate change without a newer event |

## 6. Where the boundaries are

* Backend session design (rotation, denylist, per-tab sessions) stays out
  of scope — it needs a migration and a separate proposal.
* The shared HttpOnly cookie race is **not** solved by this task.  A login
  in one tab still replaces the refresh credential of the other tabs; the
  change only makes the *client* refuse to act on the consequence.
* The M4.1, M4.1.1, M4.1.2 and M4.1.3 protections must keep working: the
  tenant principal generation, the stale alert/detail/mutation guards, the
  websocket flush isolation, the authentication-operation generation, the
  tab-local credential vault, the principal-scoped refresh flight and the
  deterministic `(sequence, origin)` ordering.
