import { act, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { AuthContextType } from "../context/AuthContext";
import { createAccessToken } from "../tests/authTestUtils";

/**
 * Principal-scoped historical alert fetches.
 *
 * The alert-stream controller keeps the in-flight request of the historical
 * alert query.  That request belongs to the principal that started it, so
 * the record that holds it has to say which principal it belongs to:
 *
 * * a caller for the *same* principal joins the running request -- several
 *   hook consumers, a re-render or an explicit `refetch()` must not send
 *   the same history twice;
 * * a caller for a *different* principal does **not** join it -- the new
 *   principal has to load its own history instead of waiting for the
 *   request of the principal it replaced;
 * * a request that settles late may only release the slot if the slot still
 *   holds that very request -- otherwise the finalizer of a superseded
 *   principal erases the slot of the current one and the next `refetch()`
 *   sends a duplicate request.
 *
 * The tests drive the real `AuthProvider` (login, logout), the real
 * `useAlertsStream` hook and the real API client.  Only `global.fetch` and
 * `WebSocket` are replaced.  The order in which the two principals'
 * responses arrive is controlled by deferred promises: there is no sleep,
 * no polling and no real network.
 *
 * A dedicated file is used because `store/alertPrincipalIsolation.test.tsx`
 * covers the *store* lifecycle and is already long; the behaviour under
 * test here is the flight bookkeeping of the hook.
 */

// ---------------------------------------------------------------------------
// identities
// ---------------------------------------------------------------------------

interface Profile {
  id: string;
  email: string;
  role: string;
  tenant_id: string;
}

const TENANT_A = "aaaaaaaa-0000-4000-8000-00000000000a";
const TENANT_B = "bbbbbbbb-0000-4000-8000-00000000000b";
const USER_A = "aaaaaaaa-0000-4000-8000-0000000000aa";
const USER_B = "bbbbbbbb-0000-4000-8000-0000000000bb";

const PROFILE_A: Profile = {
  id: USER_A,
  email: "analyst-a@tenant-a.example",
  role: "analyst",
  tenant_id: TENANT_A,
};
const PROFILE_B: Profile = {
  id: USER_B,
  email: "analyst-b@tenant-b.example",
  role: "analyst",
  tenant_id: TENANT_B,
};

/** Distinct tokens: the request path binds a token to its principal. */
const TOKEN_A = createAccessToken(
  { id: USER_A, tenant_id: TENANT_A, role: "analyst" },
  { marker: "principal-a" }
);
const TOKEN_B = createAccessToken(
  { id: USER_B, tenant_id: TENANT_B, role: "analyst" },
  { marker: "principal-b" }
);

const ALERT_A = "11111111-1111-4111-8111-111111111111";
const ALERT_B = "22222222-2222-4222-8222-222222222222";

/** Unique markers: a leak of either principal is unambiguous. */
const A_TITLE = "PRINCIPAL-A-HISTORY-MARKER";
const B_TITLE = "PRINCIPAL-B-HISTORY-MARKER";

// ---------------------------------------------------------------------------
// module graph
//
// The stream controller is a module singleton, so every test starts from a
// freshly imported module graph.  That gives each test its own controller,
// its own tenant-scope generation counter and its own alert store.
// ---------------------------------------------------------------------------

type AlertsStreamModule = typeof import("./useAlertsStream");
type AuthContextModule = typeof import("../context/AuthContext");
type AlertStoreModule = typeof import("../store/alertStore");
type TenantScopeModule = typeof import("../store/tenantScope");

let alertsStreamModule: AlertsStreamModule;
let authContextModule: AuthContextModule;
let alertStoreModule: AlertStoreModule;
let tenantScopeModule: TenantScopeModule;

// ---------------------------------------------------------------------------
// fetch double
// ---------------------------------------------------------------------------

interface Deferred<T> {
  promise: Promise<T>;
  resolve: (value: T) => void;
  reject: (reason: unknown) => void;
}

function deferred<T>(): Deferred<T> {
  let resolve!: (value: T) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

/** One observed historical-alert request. */
interface AlertRequest {
  url: string;
  /** The bearer token the request carried: it names the principal. */
  authorization: string | null;
  /** The response the test controls. */
  response: Deferred<Response>;
}

let alertRequests: AlertRequest[] = [];

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function normalizeHeaders(headers: HeadersInit | undefined): Record<string, string> {
  if (!headers) return {};
  if (headers instanceof Headers) return Object.fromEntries(headers.entries());
  if (Array.isArray(headers)) return Object.fromEntries(headers);
  return { ...headers };
}

function installFetch() {
  const mock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url =
      typeof input === "string" ? input : input instanceof URL ? input.href : String(input);
    const headers = normalizeHeaders(init?.headers);

    if (url.includes("/api/v1/auth/login")) {
      const body = JSON.parse(String(init?.body ?? "{}")) as { email?: string };
      const token = body.email === PROFILE_B.email ? TOKEN_B : TOKEN_A;
      return jsonResponse({ access_token: token });
    }
    if (url.includes("/api/v1/auth/me")) {
      const authorization = headers.Authorization ?? "";
      if (authorization === `Bearer ${TOKEN_A}`) return jsonResponse(PROFILE_A);
      if (authorization === `Bearer ${TOKEN_B}`) return jsonResponse(PROFILE_B);
      return jsonResponse({ detail: "Unauthorized" }, 401);
    }
    if (url.includes("/api/v1/auth/refresh")) {
      // No session exists when the test starts: the restore of the tab
      // fails deterministically instead of racing the explicit login.
      return jsonResponse({ detail: "No session" }, 401);
    }
    if (url.includes("/api/v1/auth/logout")) {
      return jsonResponse({ detail: "Session revoked" });
    }
    if (url.includes("/api/v1/alerts")) {
      const request: AlertRequest = {
        url,
        authorization: headers.Authorization ?? null,
        response: deferred<Response>(),
      };
      alertRequests.push(request);
      return request.response.promise;
    }

    return jsonResponse({ detail: "not found" }, 404);
  });
  vi.stubGlobal("fetch", mock);
  return mock;
}

/** jsdom has no usable WebSocket; the manager only attaches listeners. */
class FakeWebSocket {
  constructor(
    public url: string,
    public protocols?: string[],
  ) {}
  addEventListener() {}
  removeEventListener() {}
  close() {}
  send() {}
}

// ---------------------------------------------------------------------------
// harness
// ---------------------------------------------------------------------------

let authApi: AuthContextType | null = null;
let refetchRef: (() => void) | null = null;

function AuthCapture() {
  authApi = authContextModule.useAuth();
  return null;
}

function StreamWatcher({ testId }: { testId: string }) {
  const { isLoading, error, refetch } = alertsStreamModule.useAlertsStream({
    enabled: true,
    maxQueueSize: 10,
  });
  refetchRef = refetch;
  return (
    <div>
      <span data-testid={`${testId}-loading`}>{isLoading ? "loading" : "idle"}</span>
      <span data-testid={`${testId}-error`}>{error ?? "none"}</span>
    </div>
  );
}

function renderHarness(secondConsumer = false) {
  const { AuthProvider } = authContextModule;
  return render(
    <AuthProvider>
      <AuthCapture />
      <StreamWatcher testId="primary" />
      {secondConsumer ? <StreamWatcher testId="secondary" /> : null}
    </AuthProvider>
  );
}

/**
 * Let the pending asynchronous work of the pipeline settle.
 *
 * Nothing between an authentication event and the historical-alert request
 * uses a timer, so a bounded number of scheduler turns is deterministic:
 * it does not depend on how fast the machine is.  The turns only give the
 * promise chain and React's effect scheduling a chance to run -- they are
 * not a sleep, and no assertion depends on a duration.
 */
async function settle(turns = 30): Promise<void> {
  for (let i = 0; i < turns; i += 1) {
    await Promise.resolve();
  }
  for (let i = 0; i < 3; i += 1) {
    await new Promise<void>((resolve) => {
      setTimeout(resolve, 0);
    });
  }
}

async function loginAs(profile: Profile) {
  await act(async () => {
    await authApi!.login(profile.email, "Password123!");
    await settle();
  });
}

async function logout() {
  await act(async () => {
    await authApi!.logout();
    await settle();
  });
}

/** Sign in as A, then hand the tab over to B through the real auth flow. */
async function switchToB() {
  await logout();
  await loginAs(PROFILE_B);
}

function alertTitles(): string[] {
  return alertStoreModule.useAlertStore.getState().alerts.map((alert) => alert.title);
}

function makeSummary(id: string, title: string) {
  return {
    id,
    title,
    severity: "high",
    status: "NORMALIZED",
    lifecycle_state: "new",
    source: "siem",
    detected_at: "2026-12-01T10:00:00Z",
    ingested_at: "2026-12-01T10:00:05Z",
    last_seen_at: "2026-12-01T10:00:05Z",
    duplicate_count: 1,
    fingerprint: "fingerprint-1",
    time_bucket: "2026-12-01T10:00:00Z",
    assigned_to: null,
    assigned_to_email: null,
    tags: [],
  };
}

function makeList(items: unknown[]) {
  return { items, total: items.length, page: 1, page_size: 50 };
}

beforeEach(async () => {
  vi.resetModules();

  alertsStreamModule = await import("./useAlertsStream");
  authContextModule = await import("../context/AuthContext");
  alertStoreModule = await import("../store/alertStore");
  tenantScopeModule = await import("../store/tenantScope");

  tenantScopeModule.__resetPrincipalForTests();

  alertRequests = [];
  authApi = null;
  refetchRef = null;

  window.localStorage.clear();
  window.sessionStorage.clear();

  vi.stubGlobal("WebSocket", FakeWebSocket);
  installFetch();
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

// ---------------------------------------------------------------------------
// tests
// ---------------------------------------------------------------------------

describe("principal-scoped historical alert fetches", () => {
  it("starts an independent history request for the new principal while the old one is pending", async () => {
    renderHarness();

    // -- principal A signs in and its history request stays pending -----
    await loginAs(PROFILE_A);

    expect(alertRequests).toHaveLength(1);
    expect(alertRequests[0].authorization).toBe(`Bearer ${TOKEN_A}`);
    expect(screen.getByTestId("primary-loading").textContent).toBe("loading");

    // -- the tab hands over to principal B -----------------------------
    await switchToB();

    // The core assertion: B must run a request of its own.  B may not
    // join the request of the principal it replaced.
    expect(alertRequests).toHaveLength(2);
    expect(alertRequests[1].authorization).toBe(`Bearer ${TOKEN_B}`);

    // -- B's response populates the queue of B --------------------------
    await act(async () => {
      alertRequests[1].response.resolve(
        jsonResponse(makeList([makeSummary(ALERT_B, B_TITLE)]))
      );
      await settle();
    });

    expect(alertTitles()).toEqual([B_TITLE]);
    expect(screen.getByTestId("primary-loading").textContent).toBe("idle");
    expect(screen.getByTestId("primary-error").textContent).toBe("none");

    // -- A's late response is ignored -----------------------------------
    await act(async () => {
      alertRequests[0].response.resolve(
        jsonResponse(makeList([makeSummary(ALERT_A, A_TITLE)]))
      );
      await settle();
    });

    expect(alertTitles()).toEqual([B_TITLE]);
    expect(alertTitles()).not.toContain(A_TITLE);
    expect(document.body.textContent).not.toContain(A_TITLE);
  });

  it("keeps the flight of the new principal alive when the old request settles", async () => {
    renderHarness();

    await loginAs(PROFILE_A);
    expect(alertRequests).toHaveLength(1);

    await switchToB();
    expect(alertRequests).toHaveLength(2);

    // -- the stale request of A settles while B is still pending ---------
    await act(async () => {
      alertRequests[0].response.resolve(
        jsonResponse(makeList([makeSummary(ALERT_A, A_TITLE)]))
      );
      await settle();
    });

    // The stale response changes nothing of the current principal.
    expect(alertTitles()).toEqual([]);
    expect(screen.getByTestId("primary-loading").textContent).toBe("loading");
    expect(screen.getByTestId("primary-error").textContent).toBe("none");

    // -- an explicit refetch must join the running request of B ----------
    await act(async () => {
      refetchRef!();
      await settle();
    });

    // A third request would mean that the finalizer of A's request had
    // erased the slot of B's request.
    expect(alertRequests).toHaveLength(2);

    // -- B's response populates the queue of B ---------------------------
    await act(async () => {
      alertRequests[1].response.resolve(
        jsonResponse(makeList([makeSummary(ALERT_B, B_TITLE)]))
      );
      await settle();
    });

    expect(alertTitles()).toEqual([B_TITLE]);
    expect(alertRequests).toHaveLength(2);
    expect(screen.getByTestId("primary-loading").textContent).toBe("idle");
  });

  it("shares one request between the consumers and the refetches of the same principal", async () => {
    renderHarness();

    await loginAs(PROFILE_A);
    expect(alertRequests).toHaveLength(1);

    // -- a second consumer of the same principal -------------------------
    await act(async () => {
      render(
        <authContextModule.AuthProvider>
          <StreamWatcher testId="secondary" />
        </authContextModule.AuthProvider>
      );
      await settle();
    });

    // -- an explicit refetch of the same principal -----------------------
    await act(async () => {
      refetchRef!();
      await settle();
    });

    // Same principal, same generation: one request, no duplicate.
    expect(alertRequests).toHaveLength(1);

    await act(async () => {
      alertRequests[0].response.resolve(
        jsonResponse(makeList([makeSummary(ALERT_A, A_TITLE)]))
      );
      await settle();
    });

    expect(alertTitles()).toEqual([A_TITLE]);
  });

  it("ignores the failure of a superseded principal", async () => {
    renderHarness();

    await loginAs(PROFILE_A);
    expect(alertRequests).toHaveLength(1);

    await switchToB();
    expect(alertRequests).toHaveLength(2);

    // -- B's response populates the queue of B ---------------------------
    await act(async () => {
      alertRequests[1].response.resolve(
        jsonResponse(makeList([makeSummary(ALERT_B, B_TITLE)]))
      );
      await settle();
    });

    expect(alertTitles()).toEqual([B_TITLE]);
    expect(screen.getByTestId("primary-loading").textContent).toBe("idle");

    // -- the request of A fails afterwards -------------------------------
    await act(async () => {
      alertRequests[0].response.reject(new Error("network down"));
      await settle();
    });

    // The failure belongs to a principal that does not exist any more: it
    // must not clear the queue of B and must not show an error.
    expect(alertTitles()).toEqual([B_TITLE]);
    expect(screen.getByTestId("primary-error").textContent).toBe("none");
    expect(screen.getByTestId("primary-loading").textContent).toBe("idle");
  });
});
