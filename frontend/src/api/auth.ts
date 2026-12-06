import { apiUrl } from "../config/api";
import {
  getPrincipal,
  getPrincipalGeneration,
  principalKey,
  type PrincipalIdentity,
} from "../store/tenantScope";
import {
  captureAuthOperation,
  getAuthOperationGeneration,
  isAuthOperationCurrent,
  isAuthOrderApplicable,
  recordAuthOrder,
  type AuthOperation,
} from "./authOperation";
import {
  AUTH_SEQUENCE_KEY,
  allocateAuthOrder,
  getAuthSequence,
  getAuthTabOrigin,
  type AuthOrderKey,
} from "./authOrder";
import {
  clearAuthCredential,
  decodeJwtPayload,
  getAuthCredential,
  getCredentialToken,
  principalOfToken,
  setAuthCredential,
  tokenBelongsToPrincipal,
} from "./authCredential";

const ACCESS_TOKEN_KEY = "socopilot_access_token";
const AUTH_BROADCAST_KEY = "socopilot_auth_broadcast";
const AUTH_EVENT_NAME = "socopilot-auth-event";

/**
 * The storage entries SOCoPilot owns **and** that a session expiry has to
 * remove.
 *
 * A session expiry removes exactly these entries -- and nothing else.  The
 * storage of an origin is shared with every other application that runs on
 * it, and a session expiry of this application must not delete the state of
 * an unrelated one.
 *
 * The shared sequence counter (`socopilot_auth_sequence`) is deliberately
 * **not** in this list.  It is ordering metadata, not a credential: it
 * carries no secret and grants no access.  Removing it would reset the
 * counter of the whole origin, and a tab that is loaded afterwards would
 * allocate a sequence that is *older* than the high-water mark of the tabs
 * that are already running -- their messages would then be dropped as
 * stale, and the tabs would never agree on an identity again.
 */
export const SOCOPILOT_AUTH_STORAGE_KEYS = [
  ACCESS_TOKEN_KEY,
  AUTH_BROADCAST_KEY,
] as const;

/**
 * The storage entries that a session expiry keeps.
 *
 * They describe the *position* of the authentication events of the origin,
 * not who is authenticated.
 */
export const SOCOPILOT_AUTH_ORDERING_KEYS = [AUTH_SEQUENCE_KEY] as const;

/**
 * What a cross-tab authentication message means.
 *
 * - "intent": an authentication operation *started* in the other tab.  The
 *   message carries no credential; the receiver uses it to learn that a
 *   newer authentication operation exists and that its own in-flight work
 *   is superseded.
 * - "login": a new identity was established and its token was committed.
 * - "token_update": the token of the existing identity was renewed.
 * - "logout": the session was ended.
 */
export type AuthBroadcastAction = "intent" | "login" | "logout" | "token_update";

export interface AuthBroadcastMessage {
  action: AuthBroadcastAction;
  /**
   * Monotonic ordering of the authentication operations of one origin.
   *
   * A message with a lower sequence than the newest message the tab has
   * already handled is stale: it describes an operation that a newer one
   * has replaced.  A message with the *same* sequence is neither newer nor
   * older: the origin of the message breaks the tie (see `authOrder.ts`).
   */
  sequence: number;
  /** The tab that produced the message. */
  origin: string;
  timestamp: number;
}

export interface UserProfile {
  id: string;
  email: string;
  role: string;
  tenant_id: string;
}

const isBrowser = typeof window !== "undefined";

/**
 * The identity of this tab and the newest sequence of the origin.
 *
 * Both are owned by `authOrder.ts`, which holds the total order and with it
 * the identity of the tab that creates the events.
 */
export { getAuthTabOrigin, getAuthSequence };

function safeJsonParse<T>(value: string | null): T | null {
  if (!value) return null;
  try {
    return JSON.parse(value) as T;
  } catch {
    return null;
  }
}

function normalizeHeaders(headers: HeadersInit | undefined): Record<string, string> {
  if (!headers) return {};
  if (headers instanceof Headers) {
    return Object.fromEntries(Array.from(headers.entries()));
  }
  if (Array.isArray(headers)) {
    return Object.fromEntries(headers);
  }
  return Object.fromEntries(Object.entries(headers) as [string, string][]);
}

function getRequestUrl(input: RequestInfo): string {
  if (typeof input === "string") {
    return input;
  }
  if (input instanceof URL) {
    return input.toString();
  }
  return input.url;
}

/**
 * Whether a cross-tab message changes the identity.
 *
 * A token renewal does not: it renews the token of the principal that is
 * already established, and it must therefore not supersede a local
 * operation.
 */
function isIdentityAffectingAction(action: string): boolean {
  return action !== "token_update";
}

// ---------------------------------------------------------------------------
// Cross-tab ordering
// ---------------------------------------------------------------------------

/**
 * Send an authentication message to the other tabs.
 *
 * The message never carries a credential.  The other tabs learn *that*
 * something changed and reconcile with the canonical state; they never
 * learn a token from the message itself.
 *
 * The message carries the position of the event in the total order of the
 * origin (the sequence and the origin of the tab).  Two events that raced
 * for the same sequence number are ordered by their origin, so every tab
 * that observes both reaches the same conclusion.
 */
function broadcastAuthEvent(action: AuthBroadcastAction): AuthBroadcastMessage {
  const order = allocateAuthOrder();
  const message: AuthBroadcastMessage = {
    action,
    sequence: order.sequence,
    origin: order.origin,
    timestamp: Date.now(),
  };

  if (isBrowser) {
    try {
      // The canonical cross-tab channel: the other tabs receive it as a
      // `storage` event.
      window.localStorage.setItem(AUTH_BROADCAST_KEY, JSON.stringify(message));
      // A `storage` event is not delivered to the tab that wrote the
      // value, so the originating tab is notified directly.
      window.dispatchEvent(new CustomEvent(AUTH_EVENT_NAME, { detail: message }));
    } catch {
      // ignore storage failures
    }
  }

  return message;
}

/**
 * Announce that an authentication operation started in this tab.
 *
 * The message carries no credential and establishes no identity.  It only
 * tells the other tabs that a newer authentication operation exists, so
 * that a response they already have in flight is not published afterwards.
 */
export function broadcastAuthIntent(): void {
  broadcastAuthEvent("intent");
}

// ---------------------------------------------------------------------------
// The canonical published token and the tab-local credential
// ---------------------------------------------------------------------------

/**
 * The canonical access token of the origin.
 *
 * This is the value one tab publishes so that the other tabs can learn
 * *that* the identity changed.  It is a **candidate**, not a credential:
 * it may only be used after it has been verified against the backend
 * (`GET /auth/me`), and the verification is what puts a token into the
 * tab-local credential vault (`authCredential.ts`).
 *
 * The request path never reads this value -- it reads the credential of
 * the tab, which is bound to the identity the tab has verified.
 */
export function getStoredAccessToken(): string | null {
  if (!isBrowser) return null;
  try {
    return window.localStorage.getItem(ACCESS_TOKEN_KEY);
  } catch {
    return null;
  }
}

/**
 * Publish an access token.
 *
 * This is the *only* function that writes the access token, and every
 * publication is bound to an authentication operation.  A superseded
 * operation must not write a token, must not broadcast a success and must
 * not make a token visible to another tab.
 *
 * The publication has two effects: the token becomes the credential of
 * *this* tab (bound to the principal it was verified for), and the token
 * becomes the canonical value the other tabs reconcile with.
 *
 * @param principal the principal the token was verified for.
 * @returns whether the token was published.
 */
export function publishAccessToken(
  token: string,
  principal: PrincipalIdentity,
  operation: AuthOperation,
  action: Extract<AuthBroadcastAction, "login" | "token_update"> = "token_update",
): boolean {
  if (!isBrowser) return false;
  if (!isAuthOperationCurrent(operation)) return false;

  try {
    window.localStorage.setItem(ACCESS_TOKEN_KEY, token);
  } catch {
    return false;
  }

  setAuthCredential(token, principal);
  broadcastAuthEvent(action);
  return true;
}

/**
 * Revoke the published access token.
 *
 * Bound to an authentication operation for the same reason as
 * `publishAccessToken`: a superseded operation must not delete the token
 * of a newer session, and must not tell the other tabs that the session
 * ended.
 *
 * @returns whether the token was revoked.
 */
export function revokeAccessToken(operation: AuthOperation): boolean {
  if (!isBrowser) return false;
  if (!isAuthOperationCurrent(operation)) return false;

  clearAuthCredential();
  try {
    window.localStorage.removeItem(ACCESS_TOKEN_KEY);
  } catch {
    return false;
  }

  broadcastAuthEvent("logout");
  return true;
}

/**
 * The session is gone: the backend rejected the stored refresh cookie.
 *
 * The cleanup and the redirect are bound to an authentication operation.  A
 * refresh that was superseded must not be able to clear the state of a
 * newer session or to navigate away from it.
 *
 * Only the storage entries SOCoPilot owns are removed.  The storage of an
 * origin is shared with every other application that runs on it, and an
 * expired session of this application must not delete the state of an
 * unrelated one.
 */
export function handleSessionExpired(operation: AuthOperation): void {
  if (!isBrowser) return;
  if (!isAuthOperationCurrent(operation)) return;

  clearAuthCredential();
  for (const key of SOCOPILOT_AUTH_STORAGE_KEYS) {
    try {
      window.localStorage.removeItem(key);
      window.sessionStorage.removeItem(key);
    } catch {
      // ignore storage failures
    }
  }

  window.location.href = "/login";
}

/**
 * Subscribe to the authentication messages of this origin.
 *
 * A message that is not newer than the newest message the subscription has
 * already handled is dropped: in the total order of the origin it is
 * either a duplicate delivery or an event that a newer one has replaced.
 */
export function subscribeToAuthEvents(
  listener: (payload: AuthBroadcastMessage) => void,
): () => void {
  if (!isBrowser) return () => { };

  const handle = (payload: AuthBroadcastMessage | null | undefined) => {
    if (!payload || typeof payload.action !== "string") return;
    const sequence = typeof payload.sequence === "number" ? payload.sequence : 0;
    const origin = typeof payload.origin === "string" ? payload.origin : "";
    const order: AuthOrderKey = { sequence, origin };

    if (payload.origin === getAuthTabOrigin()) {
      // This tab's own event. It was applied here already, and it must not
      // invalidate the operation that produced it.
      listener(payload);
      return;
    }

    if (!isAuthOrderApplicable(order)) return;
    recordAuthOrder(order, isIdentityAffectingAction(payload.action));
    listener(payload);
  };

  const storageHandler = (event: StorageEvent) => {
    if (event.key !== AUTH_BROADCAST_KEY) return;
    handle(safeJsonParse<AuthBroadcastMessage>(event.newValue));
  };

  const customHandler = (event: Event) => {
    const custom = event as CustomEvent<AuthBroadcastMessage>;
    if (!custom.detail) return;
    handle(custom.detail);
  };

  window.addEventListener("storage", storageHandler);
  window.addEventListener(AUTH_EVENT_NAME, customHandler as EventListener);

  return () => {
    window.removeEventListener("storage", storageHandler);
    window.removeEventListener(AUTH_EVENT_NAME, customHandler as EventListener);
  };
}

export function isJwtExpired(token: string, leewaySeconds = 10): boolean {
  const payload = decodeJwtPayload(token);
  if (!payload || typeof payload.exp !== "number") return true;
  return Date.now() / 1000 >= payload.exp - leewaySeconds;
}

// ---------------------------------------------------------------------------
// Refresh
// ---------------------------------------------------------------------------

export interface AuthRefreshOutcome {
  /** The refreshed access token, or `null` when the refresh failed. */
  token: string | null;
  /** The backend rejected the refresh cookie (HTTP 401). */
  unauthorized: boolean;
  /**
   * The principal the refresh flight was started for (`null` when the tab
   * did not act as anybody yet).
   *
   * The scope travels with the result so that a consumer can check that
   * the outcome belongs to the principal it acts as.  A result of another
   * principal must never be consumed.
   */
  scopePrincipal: string | null;
  /**
   * The authentication-operation generation the refresh flight was started
   * in.  A result of a superseded operation must never be consumed.
   */
  scopeGeneration: number;
}

/**
 * One in-flight refresh request.
 *
 * A flight belongs to exactly one principal and to exactly one
 * authentication-operation generation.  A caller may only join a flight
 * that was started for its own principal in its own generation.
 */
interface RefreshFlight {
  principal: string | null;
  generation: number;
  promise: Promise<AuthRefreshOutcome>;
}

const refreshFlights = new Map<string, RefreshFlight>();

/** The flight key of a refresh that does not belong to a principal. */
const ANONYMOUS_FLIGHT_KEY = "anonymous";

/**
 * Ask the backend for a new access token.
 *
 * The helper performs **no** side effect on the shared state: it neither
 * publishes a token nor clears one.  Publishing is the job of the owner of
 * the session (`publishAccessToken`), which binds the publication to an
 * authentication operation.  That is what makes a superseded refresh
 * harmless -- it can no longer overwrite the token of a newer session, no
 * longer tell the other tabs that a new token was issued and no longer
 * clear the storage.
 *
 * Concurrent callers of the **same** principal share a single request.
 * A caller of a **different** principal neither joins nor consumes the
 * flight of another principal: the flight is keyed by the principal, and
 * the result carries its scope so that the consumer can reject a result
 * that belongs to somebody else.
 */
export async function refreshAccessToken(
  principal: PrincipalIdentity | null,
): Promise<AuthRefreshOutcome> {
  const scopePrincipal = principal ? principalKey(principal) : null;
  const key = scopePrincipal ?? ANONYMOUS_FLIGHT_KEY;
  const generation = getAuthOperationGeneration();

  const existing = refreshFlights.get(key);
  if (existing && existing.generation === generation) {
    // Same principal, same authentication operation: share the request.
    return existing.promise;
  }

  const promise = (async (): Promise<AuthRefreshOutcome> => {
    try {
      const response = await fetch(apiUrl("/api/v1/auth/refresh"), {
        method: "POST",
        credentials: "include",
        headers: {
          "Content-Type": "application/json",
        },
      });

      if (!response.ok) {
        return {
          token: null,
          unauthorized: response.status === 401,
          scopePrincipal,
          scopeGeneration: generation,
        };
      }

      const body = await response.json();
      const accessToken = body.access_token as string | undefined;
      if (!accessToken) {
        return {
          token: null,
          unauthorized: false,
          scopePrincipal,
          scopeGeneration: generation,
        };
      }

      return {
        token: accessToken,
        unauthorized: false,
        scopePrincipal,
        scopeGeneration: generation,
      };
    } catch (err) {
      console.warn("[refreshAccessToken] Token refresh failed:", err instanceof Error ? err.message : err);
      return {
        token: null,
        unauthorized: false,
        scopePrincipal,
        scopeGeneration: generation,
      };
    }
  })();

  const flight: RefreshFlight = { principal: scopePrincipal, generation, promise };
  refreshFlights.set(key, flight);

  try {
    return await promise;
  } finally {
    if (refreshFlights.get(key) === flight) {
      refreshFlights.delete(key);
    }
  }
}

/**
 * Whether a refresh result may be consumed by the caller.
 *
 * The result belongs to the principal and to the authentication operation
 * the caller acts as.  A result of another principal -- for example the
 * result of a refresh that was still in flight when another principal took
 * over -- must be discarded: its token belongs to somebody else, and its
 * "unauthorized" verdict says nothing about the session of the caller.
 */
export function isRefreshOutcomeConsumable(
  outcome: AuthRefreshOutcome,
  principal: PrincipalIdentity | null,
  operation: AuthOperation,
): boolean {
  const scope = principal ? principalKey(principal) : null;
  if (outcome.scopePrincipal !== scope) return false;
  if (outcome.scopeGeneration !== operation.generation) return false;
  return isAuthOperationCurrent(operation);
}

// ---------------------------------------------------------------------------
// Requests
// ---------------------------------------------------------------------------

export async function loginRequest(email: string, password: string): Promise<string> {
  const response = await fetch(apiUrl("/api/v1/auth/login"), {
    method: "POST",
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ email, password }),
  });

  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(body.detail || "Login failed");
  }

  const body = await response.json();
  const accessToken = body.access_token as string | undefined;
  if (!accessToken) {
    throw new Error("Missing access token");
  }

  return accessToken;
}

export async function logoutRequest(): Promise<void> {
  const response = await fetch(apiUrl("/api/v1/auth/logout"), {
    method: "POST",
    credentials: "include",
  });
  if (!response.ok) {
    console.warn(`[logoutRequest] Server returned ${response.status}`);
  }
}

export async function fetchProfile(accessToken: string): Promise<UserProfile | null> {
  try {
    const response = await fetch(apiUrl("/api/v1/auth/me"), {
      credentials: "include",
      headers: {
        Authorization: `Bearer ${accessToken}`,
      },
    });
    if (!response.ok) {
      console.warn(`[fetchProfile] Server returned ${response.status}`);
      return null;
    }
    return (await response.json()) as UserProfile;
  } catch (err) {
    console.warn(`[fetchProfile] Failed:`, err instanceof Error ? err.message : err);
    return null;
  }
}

function unauthorizedResponse(): Response {
  return new Response(null, { status: 401, statusText: "Unauthorized" });
}

/**
 * Perform an authenticated request.
 *
 * The request is bound to the identity that issued it.  The credential
 * comes from the tab-local vault, so it is the token this tab has verified
 * for the principal it acts as -- never a token that another tab published.
 * Both the principal generation and the authentication-operation
 * generation are captured before the request is sent, and the retry after a
 * 401 is only performed when both are still the same.  A request that was
 * started by one principal is therefore never replayed with the token of
 * another one, and a request of a superseded session never triggers a
 * refresh, a publication or a redirect.
 */
export async function fetchWithAuth(
  input: RequestInfo,
  init: RequestInit = {},
  options: { retry?: boolean } = { retry: true },
): Promise<Response> {
  const requestHeaders = normalizeHeaders(init.headers);
  const operation = captureAuthOperation("request");
  const principalGeneration = getPrincipalGeneration();
  const principal = getPrincipal();
  let token = getCredentialToken(principal);

  const identityChanged = () =>
    !isAuthOperationCurrent(operation) || principalGeneration !== getPrincipalGeneration();

  if (token && isJwtExpired(token, 30)) {
    const outcome = await refreshAccessToken(principal);

    if (identityChanged()) {
      // The session changed while the refresh was in flight.  The request
      // must not be sent under a token that belongs to a superseded
      // identity.
      return unauthorizedResponse();
    }

    if (!isRefreshOutcomeConsumable(outcome, principal, operation)) {
      // The refresh belonged to another principal or to a superseded
      // operation.
      return unauthorizedResponse();
    }

    if (outcome.token) {
      if (!principal || !tokenBelongsToPrincipal(outcome.token, principal)) {
        // The refreshed token belongs to somebody else: it must not be used
        // for this request.
        return unauthorizedResponse();
      }
      token = outcome.token;
      if (!publishAccessToken(outcome.token, principal, operation)) {
        return unauthorizedResponse();
      }
    } else if (outcome.unauthorized) {
      handleSessionExpired(operation);
      return unauthorizedResponse();
    }
  }

  const headers = {
    ...requestHeaders,
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
  };

  const response = await fetch(input, {
    ...init,
    credentials: "include",
    headers,
  });

  if (response.status === 401 && getRequestUrl(input).includes("/auth/refresh")) {
    handleSessionExpired(operation);
    return response;
  }

  if (response.status !== 401 || options.retry === false) {
    return response;
  }

  const outcome = await refreshAccessToken(principal);

  if (!outcome.token) {
    if (outcome.unauthorized && isRefreshOutcomeConsumable(outcome, principal, operation)) {
      handleSessionExpired(operation);
    }
    return response;
  }

  if (identityChanged()) {
    // The request belongs to an identity that no longer exists.  Replaying
    // it with the current token would answer with somebody else's data.
    return response;
  }

  if (!isRefreshOutcomeConsumable(outcome, principal, operation)) {
    return response;
  }

  // The refreshed token may only be used for a request of the principal it
  // belongs to.
  //
  // The refresh cookie is shared by the whole origin, so the refreshed token
  // may belong to a principal that took over in another tab; such a token
  // must not be used for a request of this tab.
  //
  // A tab that acts as *nobody* has no verified identity at all: the token
  // the refresh returned belongs to whoever the origin-wide refresh cookie
  // belongs to, and this tab has not verified that identity.  It may
  // neither be adopted nor sent.  A token that is not stored is not
  // automatically safe to use -- the request itself is the security
  // boundary.  The session restoration (`restoreSession()`) is the path
  // that may establish an identity: it refreshes and then verifies
  // `/auth/me` before it adopts anything.  A request does not establish
  // one.
  if (principal) {
    if (!tokenBelongsToPrincipal(outcome.token, principal)) {
      return response;
    }
    publishAccessToken(outcome.token, principal, operation);
  } else {
    return response;
  }

  const retryHeaders = {
    ...requestHeaders,
    Authorization: `Bearer ${outcome.token}`,
  };

  return fetch(input, {
    ...init,
    credentials: "include",
    headers: retryHeaders,
  });
}

/**
 * The principal a token was issued for, or `null` when the token carries
 * no usable claims.
 *
 * Exported for the callers that have to decide whether a token belongs to
 * the identity they act as.
 */
export { principalOfToken, getAuthCredential };
