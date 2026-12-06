/**
 * Authentication-operation sequencing.
 *
 * Why this module exists
 * ----------------------
 * The authentication lifecycle is asynchronous: a login, a session
 * restoration, a token refresh, a logout and a cross-tab event all start a
 * request and finish later.  Several of them can be in flight at the same
 * time, and their responses can arrive in an order that has nothing to do
 * with the order in which the user expressed their intent.
 *
 * `tenantScope.ts` already owns a *principal generation*.  It answers a
 * different question -- "whose data may be shown?" -- and it deliberately
 * does not change when the same principal gets a new token.  It therefore
 * cannot order authentication operations: a stale `/auth/me` response can
 * arrive after a logout and would still find a current principal
 * generation.
 *
 * This module owns the missing piece: a monotonic **authentication
 * operation generation**.  Every authentication operation captures the
 * generation when it starts and re-checks it before every side effect.  A
 * mismatch means the operation was superseded and its result must be
 * discarded instead of published.
 *
 * The two counters
 * ----------------
 * * `generation` orders the authentication operations of *this* tab.  It is
 *   bumped by an operation that declares a new intent (a login, a logout,
 *   a restoration, a cross-tab identity change).
 * * `epoch` orders the cross-tab *messages* of this tab among themselves.
 *   It is deliberately separate: a token renewal in another tab must not
 *   supersede a login that is running in this tab, but it must supersede
 *   the cross-tab message that arrived before it.  A response that belongs
 *   to an outdated message must not publish an identity.
 *
 * The rules
 * ---------
 * * `beginAuthOperation` declares a *new intent*.  It bumps the generation
 *   and therefore invalidates every older in-flight operation.  This is the
 *   "newest intent wins" rule: a login that was started earlier can no
 *   longer publish its result once a newer login, logout or cross-tab
 *   event has been declared.
 * * `captureAuthOperation` observes the current generation *without*
 *   invalidating anything.  It is used by operations that must not
 *   supersede their peers -- a token refresh performed by the API layer, or
 *   the retry of an HTTP request.
 * * `beginCrossTabOperation` records an incoming cross-tab message.  It
 *   invalidates the cross-tab messages that came before it, but not the
 *   local operations.
 * * `isAuthOperationCurrent` and `isCrossTabOperationCurrent` are the
 *   guards.  They are checked before a token is written, before a profile
 *   is published, before the React auth state is mutated, before a message
 *   is broadcast, before the storage is cleared and before a redirect
 *   happens.
 *
 * The generation is a client-side ordering mechanism.  It says nothing
 * about the server: a refresh cookie that was already issued stays valid
 * until it expires, because the backend keeps no revocation list.  See
 * `review-artifacts/auth-sequencing-m4-1-2/INVESTIGATION.md`.
 */

/** The kind of authentication operation an intent belongs to. */
export type AuthOperationKind =
  | "login"
  | "logout"
  | "restore"
  | "refresh"
  | "cross-tab"
  | "request";

/**
 * A handle on one authentication operation.
 *
 * The handle is captured when the operation starts and handed to every
 * guard that decides whether the operation may still act.
 */
export interface AuthOperation {
  readonly kind: AuthOperationKind;
  /** The authentication-operation generation the operation started in. */
  readonly generation: number;
  /** The cross-tab epoch the operation started in. */
  readonly epoch: number;
}

let currentGeneration = 0;
let currentEpoch = 0;

/** The current authentication-operation generation. */
export function getAuthOperationGeneration(): number {
  return currentGeneration;
}

/** The current cross-tab epoch. */
export function getCrossTabEpoch(): number {
  return currentEpoch;
}

/**
 * Declare a new authentication intent.
 *
 * Bumping the generation invalidates every operation that is still in
 * flight: their responses belong to a superseded intent and must not be
 * published.
 */
export function beginAuthOperation(kind: AuthOperationKind): AuthOperation {
  currentGeneration += 1;
  return { kind, generation: currentGeneration, epoch: currentEpoch };
}

/**
 * Observe the current generation without invalidating any operation.
 *
 * Used by operations that must not supersede their peers: a token refresh
 * performed by the API layer and the retry of an HTTP request both have to
 * coexist with the session operation that is running in the same tab.
 */
export function captureAuthOperation(kind: AuthOperationKind): AuthOperation {
  return { kind, generation: currentGeneration, epoch: currentEpoch };
}

/**
 * Record an incoming cross-tab message.
 *
 * The epoch invalidates the cross-tab messages that arrived before this
 * one, so that a profile response that belongs to an outdated message
 * cannot publish an identity.  The authentication-operation generation is
 * *not* bumped: a token renewal in another tab must not supersede a login
 * that is running in this tab.
 */
export function beginCrossTabOperation(kind: AuthOperationKind): AuthOperation {
  currentEpoch += 1;
  return { kind, generation: currentGeneration, epoch: currentEpoch };
}

/**
 * Whether the operation may still commit a side effect.
 *
 * A missing handle is never current: every guarded call site has to name
 * the operation it belongs to.
 */
export function isAuthOperationCurrent(
  operation: AuthOperation | null | undefined,
): boolean {
  if (!operation) return false;
  return operation.generation === currentGeneration;
}

/**
 * Whether a cross-tab operation may still commit a side effect.
 *
 * It must be both current with respect to the local operations and the
 * newest with respect to the cross-tab messages.
 */
export function isCrossTabOperationCurrent(
  operation: AuthOperation | null | undefined,
): boolean {
  if (!operation) return false;
  return operation.generation === currentGeneration && operation.epoch === currentEpoch;
}

/**
 * Test-only helper: forget the current counters so that a test file
 * starts from a known state.
 */
export function __resetAuthOperationsForTests(): void {
  currentGeneration = 0;
  currentEpoch = 0;
}
