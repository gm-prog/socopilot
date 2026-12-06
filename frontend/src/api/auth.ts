import { apiUrl } from "../config/api";
import { getPrincipalGeneration } from "../store/tenantScope";
import {
  captureAuthOperation,
  isAuthOperationCurrent,
  type AuthOperation,
} from "./authOperation";

const ACCESS_TOKEN_KEY = "socopilot_access_token";
const AUTH_BROADCAST_KEY = "socopilot_auth_broadcast";
const AUTH_SEQUENCE_KEY = "socopilot_auth_sequence";
const AUTH_EVENT_NAME = "socopilot-auth-event";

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
   * has replaced.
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
 * Identifies this tab.
 *
 * A tab has to be able to tell its own messages from the ones of another
 * tab: its own commit is already applied here, while a foreign commit has
 * to be reconciled with the canonical state in `localStorage`.
 */
const TAB_ORIGIN = `tab-${Math.random().toString(36).slice(2, 10)}-${Date.now().toString(36)}`;

/** The identity of this tab, as it appears in the broadcast messages. */
export function getAuthTabOrigin(): string {
  return TAB_ORIGIN;
}

function safeJsonParse<T>(value: string | null): T | null {
  if (!value) return null;
  try {
    return JSON.parse(value) as T;
  } catch {
    return null;
  }
}

function decodeJwtPayload(token: string): Record<string, unknown> | null {
  const parts = token.split(".");
  if (parts.length !== 3) return null;
  try {
    const payload = parts[1].replace(/-/g, "+").replace(/_/g, "/");
    const decoded = atob(payload);
    return JSON.parse(decoded);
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

// ---------------------------------------------------------------------------
// Cross-tab ordering
// ---------------------------------------------------------------------------

/**
 * The newest authentication sequence of this origin.
 *
 * The counter lives in `localStorage`, so it is shared by all tabs of the
 * origin.  It orders the *client side* authentication operations of the
 * tabs; it says nothing about the order in which the browser applies the
 * `Set-Cookie` headers of concurrent responses.
 */
function readAuthSequence(): number {
  if (!isBrowser) return 0;
  try {
    const raw = window.localStorage.getItem(AUTH_SEQUENCE_KEY);
    const parsed = raw ? Number.parseInt(raw, 10) : 0;
    return Number.isFinite(parsed) && parsed > 0 ? parsed : 0;
  } catch {
    return 0;
  }
}

/**
 * The newest sequence this tab has used.
 *
 * The shared counter in `localStorage` can disappear -- the whole storage
 * is wiped when the session expires -- but the ordering of the messages
 * must not go backwards while that happens, so the tab keeps its own
 * high-water mark.
 */
let localSequence = 0;

/** The newest authentication sequence of this origin. */
export function getAuthSequence(): number {
  return Math.max(readAuthSequence(), localSequence);
}

function nextAuthSequence(): number {
  const next = getAuthSequence() + 1;
  localSequence = next;
  try {
    window.localStorage.setItem(AUTH_SEQUENCE_KEY, String(next));
  } catch {
    // ignore storage failures
  }
  return next;
}

/**
 * Send an authentication message to the other tabs.
 *
 * The message never carries a credential.  The other tabs learn *that*
 * something changed and reconcile with the canonical state in
 * `localStorage`; they never learn a token from the message itself.
 */
function broadcastAuthEvent(action: AuthBroadcastAction): AuthBroadcastMessage {
  const message: AuthBroadcastMessage = {
    action,
    sequence: nextAuthSequence(),
    origin: TAB_ORIGIN,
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
// Access token: one controlled owner
// ---------------------------------------------------------------------------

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
 * @returns whether the token was published.
 */
export function publishAccessToken(
  token: string,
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
 * The storage wipe and the redirect are bound to an authentication
 * operation.  A refresh that was superseded must not be able to clear the
 * storage of a newer session or to navigate away from it.
 */
export function handleSessionExpired(operation: AuthOperation): void {
  if (!isBrowser) return;
  if (!isAuthOperationCurrent(operation)) return;

  try {
    window.localStorage.clear();
    window.sessionStorage.clear();
  } catch {
    // ignore storage failures
  }

  window.location.href = "/login";
}

/**
 * Subscribe to the authentication messages of this origin.
 *
 * A message that is older than the newest message the subscription has
 * already handled is stale and is dropped: it describes an authentication
 * operation that a newer one has replaced.
 */
export function subscribeToAuthEvents(
  listener: (payload: AuthBroadcastMessage) => void,
): () => void {
  if (!isBrowser) return () => { };

  let lastHandledSequence = 0;

  const handle = (payload: AuthBroadcastMessage | null | undefined) => {
    if (!payload || typeof payload.action !== "string") return;
    const sequence = typeof payload.sequence === "number" ? payload.sequence : 0;
    if (sequence < lastHandledSequence) return;
    lastHandledSequence = sequence;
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
}

let refreshPromise: Promise<AuthRefreshOutcome> | null = null;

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
 * Concurrent callers share a single request.
 */
export async function refreshAccessToken(): Promise<AuthRefreshOutcome> {
  if (refreshPromise) return refreshPromise;

  refreshPromise = (async (): Promise<AuthRefreshOutcome> => {
    try {
      const response = await fetch(apiUrl("/api/v1/auth/refresh"), {
        method: "POST",
        credentials: "include",
        headers: {
          "Content-Type": "application/json",
        },
      });

      if (!response.ok) {
        return { token: null, unauthorized: response.status === 401 };
      }

      const body = await response.json();
      const accessToken = body.access_token as string | undefined;
      if (!accessToken) {
        return { token: null, unauthorized: false };
      }

      return { token: accessToken, unauthorized: false };
    } catch (err) {
      console.warn("[refreshAccessToken] Token refresh failed:", err instanceof Error ? err.message : err);
      return { token: null, unauthorized: false };
    } finally {
      refreshPromise = null;
    }
  })();

  return refreshPromise;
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
 * The request is bound to the identity that issued it.  Both the
 * principal generation and the authentication-operation generation are
 * captured before the request is sent, and the retry after a 401 is only
 * performed when both are still the same.  A request that was started by
 * one principal is therefore never replayed with the token of another one,
 * and a request of a superseded session never triggers a refresh, a
 * publication or a redirect.
 */
export async function fetchWithAuth(
  input: RequestInfo,
  init: RequestInit = {},
  options: { retry?: boolean } = { retry: true },
): Promise<Response> {
  const requestHeaders = normalizeHeaders(init.headers);
  const operation = captureAuthOperation("request");
  const principalGeneration = getPrincipalGeneration();
  let token = getStoredAccessToken();

  const identityChanged = () =>
    !isAuthOperationCurrent(operation) || principalGeneration !== getPrincipalGeneration();

  if (token && isJwtExpired(token, 30)) {
    const outcome = await refreshAccessToken();

    if (identityChanged()) {
      // The session changed while the refresh was in flight.  The request
      // must not be sent under a token that belongs to a superseded
      // identity.
      return unauthorizedResponse();
    }

    if (outcome.token) {
      token = outcome.token;
      publishAccessToken(token, operation);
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

  const outcome = await refreshAccessToken();

  if (!outcome.token) {
    if (outcome.unauthorized) handleSessionExpired(operation);
    return response;
  }

  if (identityChanged()) {
    // The request belongs to an identity that no longer exists.  Replaying
    // it with the current token would answer with somebody else's data.
    return response;
  }

  publishAccessToken(outcome.token, operation);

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
