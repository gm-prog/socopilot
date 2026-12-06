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
 * The counters
 * ------------
 * * `generation` orders the authentication operations of *this* tab.  It is
 *   bumped by an operation that declares a new intent (a login, a logout,
 *   a restoration, a cross-tab identity change).
 * * `epoch` orders the cross-tab *messages* of this tab among themselves.
 *   It is deliberately separate: a token renewal in another tab must not
 *   supersede a login that is running in this tab, but it must supersede
 *   the cross-tab message that arrived before it.  A response that belongs
 *   to an outdated message must not publish an identity.
 * * `order` places the operation in the **total order** of the
 *   authentication events of the origin (see `authOrder.ts`).  It is what
 *   makes a local operation and a foreign message comparable: the two are
 *   concurrent far more often than not, and without a total order the
 *   winner would be decided by the order in which the responses happened to
 *   arrive.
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
 * * `beginCrossTabSupersede` records an incoming cross-tab message that
 *   *does* supersede the local work of this tab -- a logout, or an identity
 *   change that another tab established.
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

import {
  allocateAuthOrder,
  compareAuthOrder,
  observeAuthSequence,
  type AuthOrderKey,
} from "./authOrder";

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
  /** The position of the operation in the total order of the origin. */
  readonly order: AuthOrderKey;
}

let currentGeneration = 0;
let currentEpoch = 0;

/**
 * The newest local operation that declared an intent.
 *
 * It is the reference point of the local side of the total order: a
 * cross-tab operation whose position is older than this one has been
 * overtaken by a local intent and must not publish an identity.
 */
let highestLocalOrder: AuthOrderKey | null = null;

/** The newest cross-tab message this tab has observed. */
let highestForeignOrder: AuthOrderKey | null = null;

/**
 * The newest cross-tab message this tab has observed that changes the
 * identity.
 *
 * A token renewal in another tab does not change the identity: it renews
 * the token of the principal that is already established.  It therefore
 * does not supersede a local operation.
 */
let highestForeignIdentityOrder: AuthOrderKey | null = null;

/** The current authentication-operation generation. */
export function getAuthOperationGeneration(): number {
  return currentGeneration;
}

/** The current cross-tab epoch. */
export function getCrossTabEpoch(): number {
  return currentEpoch;
}

/**
 * The newest position in the total order that this tab has observed.
 *
 * It is the reference point of the "is this event still applicable?"
 * question: an event that is not newer than the newest observed one is
 * either a duplicate or an older event, and both are dropped.
 */
function currentOrder(): AuthOrderKey {
  let highest: AuthOrderKey | null = null;
  if (highestLocalOrder && (!highest || compareAuthOrder(highestLocalOrder, highest) > 0)) {
    highest = highestLocalOrder;
  }
  if (highestForeignOrder && (!highest || compareAuthOrder(highestForeignOrder, highest) > 0)) {
    highest = highestForeignOrder;
  }
  return highest ?? { sequence: 0, origin: "" };
}

/**
 * Whether an incoming event is still applicable in this tab.
 *
 * An event is applicable when it is strictly newer than every event this
 * tab has already observed.  The comparison is a comparison in the *total
 * order* of the origin, so two events that carry the same counter are
 * ordered by their origin instead of by their arrival time, and a
 * duplicate delivery of the same event is dropped.
 */
export function isAuthOrderApplicable(order: AuthOrderKey): boolean {
  // Every sequence this tab sees raises its high-water mark, so that the
  // order never goes backwards -- not even after the shared counter was
  // wiped by a session expiry.
  observeAuthSequence(order.sequence);
  return compareAuthOrder(order, currentOrder()) > 0;
}

/**
 * Record an event that this tab has observed.
 *
 * @param identityAffecting whether the event changes the identity.  A
 * token renewal does not, and therefore does not supersede a local
 * operation.
 */
export function recordAuthOrder(order: AuthOrderKey, identityAffecting: boolean): void {
  observeAuthSequence(order.sequence);
  highestForeignOrder = order;
  if (identityAffecting) {
    highestForeignIdentityOrder = order;
  }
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
  const order = allocateAuthOrder();
  highestLocalOrder = order;
  return { kind, generation: currentGeneration, epoch: currentEpoch, order };
}

/**
 * Observe the current generation without invalidating any operation.
 *
 * Used by operations that must not supersede their peers: a token refresh
 * performed by the API layer and the retry of an HTTP request both have to
 * coexist with the session operation that is running in the same tab.
 */
export function captureAuthOperation(kind: AuthOperationKind): AuthOperation {
  return {
    kind,
    generation: currentGeneration,
    epoch: currentEpoch,
    order: currentOrder(),
  };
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
export function beginCrossTabOperation(
  kind: AuthOperationKind,
  order: AuthOrderKey,
): AuthOperation {
  currentEpoch += 1;
  return { kind, generation: currentGeneration, epoch: currentEpoch, order };
}

/**
 * Record an incoming cross-tab message that supersedes the local work.
 *
 * A logout in another tab, and an identity change that another tab
 * established, invalidate everything this tab has in flight: the response
 * of the local operation belongs to an identity that no longer exists.
 */
export function beginCrossTabSupersede(
  kind: AuthOperationKind,
  order: AuthOrderKey,
): AuthOperation {
  currentGeneration += 1;
  currentEpoch += 1;
  highestForeignOrder = order;
  highestForeignIdentityOrder = order;
  return { kind, generation: currentGeneration, epoch: currentEpoch, order };
}

/**
 * Whether the operation may still commit a side effect.
 *
 * A missing handle is never current: every guarded call site has to name
 * the operation it belongs to.
 *
 * An operation is superseded when a newer *local* intent was declared (the
 * generation moved on) or when a newer cross-tab message changed the
 * identity (the tab has to reconcile with the identity of the other tab
 * before it may act again).
 */
export function isAuthOperationCurrent(
  operation: AuthOperation | null | undefined,
): boolean {
  if (!operation) return false;
  if (operation.generation !== currentGeneration) return false;
  if (
    highestForeignIdentityOrder &&
    compareAuthOrder(highestForeignIdentityOrder, operation.order) > 0
  ) {
    return false;
  }
  return true;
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
  if (operation.generation !== currentGeneration) return false;
  if (operation.epoch !== currentEpoch) return false;
  if (highestLocalOrder && compareAuthOrder(highestLocalOrder, operation.order) > 0) {
    // A local intent that is newer than the message has overtaken it.
    return false;
  }
  if (
    highestForeignIdentityOrder &&
    compareAuthOrder(highestForeignOrder ?? operation.order, operation.order) > 0
  ) {
    return false;
  }
  return true;
}

/**
 * Test-only helper: forget the current counters so that a test file
 * starts from a known state.
 */
export function __resetAuthOperationsForTests(): void {
  currentGeneration = 0;
  currentEpoch = 0;
  highestLocalOrder = null;
  highestForeignOrder = null;
  highestForeignIdentityOrder = null;
}
