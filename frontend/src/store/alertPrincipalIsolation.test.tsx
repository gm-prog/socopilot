import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AuthProvider, useAuth } from "../context/AuthContext";
import type { AuthContextType } from "../context/AuthContext";
import AlertDetailDrawer from "../components/AlertDetailDrawer";
import { useAlertStore } from "./alertStore";
import { __resetPrincipalForTests } from "./tenantScope";
import { createExpiringJwt } from "../tests/authTestUtils";
import { MockWebSocketServer } from "../tests/mockWebSocket";
import { useAlertsStream } from "../hooks/useAlertsStream";

/**
 * Principal isolation of the tenant-scoped frontend state.
 *
 * The backend refuses a cross-tenant alert with a 404.  That is not enough:
 * the *frontend* keeps tenant data in a global Zustand store, and a global
 * store survives a logout.  These tests therefore drive the real
 * `AuthProvider` (login, logout, refresh, cross-tab events) against the
 * real store and the real API client -- only `global.fetch` is replaced.
 *
 * Every test uses unique markers so that a leak is unambiguous: if a
 * marker of tenant A is anywhere in the rendered output while principal B
 * is authenticated, the isolation is broken.
 */

const TENANT_A = "aaaaaaaa-0000-4000-8000-00000000000a";
const TENANT_B = "bbbbbbbb-0000-4000-8000-00000000000b";
const USER_A = "aaaaaaaa-0000-4000-8000-0000000000aa";
const USER_A2 = "aaaaaaaa-0000-4000-8000-0000000000a2";
const USER_B = "bbbbbbbb-0000-4000-8000-0000000000bb";

const ALERT_A = "11111111-1111-4111-8111-111111111111";
const ALERT_B = "22222222-2222-4222-8222-222222222222";

/** Unique markers of tenant A. None of them may survive a principal change. */
const A_TITLE = "TENANT-A-TITLE-MARKER";
const A_NOTES = "TENANT-A-NOTES-MARKER";
const A_NORMALIZED = "TENANT-A-NORMALIZED-MARKER";
const A_RAW = "TENANT-A-RAW-MARKER";
const A_ASSIGNEE = "tenant-a-assignee@tenant-a.example";
const A_ACTOR = "tenant-a-actor@tenant-a.example";

/** Unique markers of tenant B. */
const B_TITLE = "TENANT-B-TITLE-MARKER";
const B_NOTES = "TENANT-B-NOTES-MARKER";
const B_ASSIGNEE = "tenant-b-assignee@tenant-b.example";

interface Profile {
  id: string;
  email: string;
  role: string;
  tenant_id: string;
}

const PROFILE_A: Profile = {
  id: USER_A,
  email: "analyst-a@tenant-a.example",
  role: "analyst",
  tenant_id: TENANT_A,
};
const PROFILE_A2: Profile = {
  id: USER_A2,
  email: "analyst-a2@tenant-a.example",
  role: "analyst",
  tenant_id: TENANT_A,
};
const PROFILE_B: Profile = {
  id: USER_B,
  email: "analyst-b@tenant-b.example",
  role: "analyst",
  tenant_id: TENANT_B,
};

// --------------------------------------------------------------------------
// fetch double
// --------------------------------------------------------------------------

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

type Handler = (
  url: string,
  method: string,
  body: unknown,
  headers: Record<string, string>
) => Response | Promise<Response>;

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

let handler: Handler;
const calls: { url: string; method: string; body: unknown }[] = [];

function installFetch() {
  const mock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === "string" ? input : String(input);
    const method = (init?.method ?? "GET").toUpperCase();
    const headers = normalizeHeaders(init?.headers);
    let body: unknown = null;
    if (typeof init?.body === "string") body = JSON.parse(init.body);
    calls.push({ url, method, body });
    return handler(url, method, body, headers);
  });
  vi.stubGlobal("fetch", mock);
  return mock;
}

// --------------------------------------------------------------------------
// payload builders
// --------------------------------------------------------------------------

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

function makeDetail(
  id: string,
  title: string,
  notes: string,
  normalized: string,
  raw: string | null
) {
  return {
    ...makeSummary(id, title),
    description: "description",
    source_event_id: "evt-1",
    raw_event_id: raw ? "33333333-3333-4333-8333-333333333333" : null,
    normalized_payload: { marker: normalized },
    raw_payload: raw ? { marker: raw } : null,
    enrichment_summary: null,
    analyst_notes: notes,
    assigned_at: null,
    closed_at: null,
    iocs: [],
  };
}

function auditEvent(id: number, actor: string) {
  return {
    id,
    action: "alert.lifecycle_changed",
    resource_type: "normalized_alert",
    resource_id: ALERT_A,
    actor_id: USER_A,
    actor_email: actor,
    metadata: { from: "new", to: "triaged" },
    created_at: "2026-12-01T11:00:00Z",
  };
}

// --------------------------------------------------------------------------
// harness
// --------------------------------------------------------------------------

let authApi: AuthContextType | null = null;

function AuthCapture() {
  authApi = useAuth();
  return null;
}

function AlertsStreamWatcher() {
  const { isConnected } = useAlertsStream({ enabled: true, maxQueueSize: 10 });
  return <span data-testid="ws-connected">{isConnected ? "yes" : "no"}</span>;
}

function renderHarness() {
  return render(
    <AuthProvider>
      <AuthCapture />
      <AlertDetailDrawer />
    </AuthProvider>
  );
}

function storeState() {
  return useAlertStore.getState();
}

/** Everything tenant A could possibly have left behind in the store. */
function assertNoTenantAData() {
  const state = storeState();
  expect(state.alertDetail).toBeNull();
  expect(state.alertDetailEnrichment).toEqual([]);
  expect(state.drawerNotes).toBe("");
  expect(state.selectedAlertId).toBeNull();
  expect(state.selectedEntity).toBeNull();
  expect(state.selectedRows.size).toBe(0);
  expect(state.assignees).toEqual([]);
  expect(state.assigneesLoaded).toBe(false);
  expect(state.auditEvents).toEqual([]);
  expect(state.auditTotal).toBe(0);
  expect(state.queueItems).toEqual([]);
  expect(state.queueTotal).toBe(0);
  expect(state.alerts).toEqual([]);
  expect(state.mutationSuccess).toBeNull();
  expect(state.mutationError).toBeNull();
  expect(state.mutationPending).toBe(false);

  const rendered = document.body.textContent ?? "";
  expect(rendered).not.toContain(A_TITLE);
  expect(rendered).not.toContain(A_NOTES);
  expect(rendered).not.toContain(A_NORMALIZED);
  expect(rendered).not.toContain(A_RAW);
  expect(rendered).not.toContain(A_ASSIGNEE);
  expect(rendered).not.toContain(A_ACTOR);
}

beforeEach(() => {
  calls.length = 0;
  authApi = null;
  __resetPrincipalForTests();
  window.localStorage.clear();
  useAlertStore.setState({
    alerts: [],
    selectedAlertId: null,
    selectedEntity: null,
    selectedRows: new Set<string>(),
    alertDetail: null,
    alertDetailEnrichment: [],
    detailLoading: false,
    detailError: null,
    drawerTab: "normalized",
    drawerNotes: "",
    assignees: [],
    assigneesLoading: false,
    assigneesLoaded: false,
    assigneesError: null,
    auditEvents: [],
    auditTotal: 0,
    auditPage: 1,
    auditPageSize: 50,
    auditLoading: false,
    auditError: null,
    queueItems: [],
    queueTotal: 0,
    queuePage: 1,
    queuePageSize: 25,
    queueSeverity: "",
    queueLifecycle: "",
    queueLoading: false,
    queueError: null,
    mutationPending: false,
    mutationError: null,
    mutationSuccess: null,
  });

  // Default routing: tenant A sees tenant A's data, tenant B sees tenant
  // B's. The bearer token tells the two apart.
  handler = (url, _method, _body, headers) => {
    if (url.includes("/auth/refresh")) {
      return jsonResponse({ access_token: createExpiringJwt(3600, currentProfile) });
    }
    if (url.includes("/auth/login")) {
      return jsonResponse({ access_token: createExpiringJwt(3600, currentProfile) });
    }
    if (url.includes("/auth/me")) {
      const auth = headers.Authorization ?? "";
      if (auth.includes("Bearer ")) {
        // Every issued token maps to the profile of the principal that
        // logged in last; the tests override this where it matters.
        return jsonResponse(currentProfile);
      }
      return jsonResponse({ detail: "Unauthorized" }, 401);
    }
    if (url.includes("/auth/logout")) {
      return jsonResponse({ detail: "Session revoked" });
    }
    if (url.includes("/audit")) {
      return jsonResponse({ items: [], total: 0, page: 1, page_size: 50 });
    }
    if (url.includes("/assignees")) {
      return jsonResponse({ items: [] });
    }
    if (url.includes("/enrichment/")) {
      return jsonResponse([]);
    }
    if (url.startsWith("/api/v1/alerts?") || url === "/api/v1/alerts") {
      return jsonResponse({ items: [], total: 0, page: 1, page_size: 25 });
    }
    if (/\/api\/v1\/alerts\/[^/?]+$/.test(url)) {
      return jsonResponse(makeDetail(ALERT_A, A_TITLE, A_NOTES, A_NORMALIZED, A_RAW));
    }
    return jsonResponse({ detail: "not found" }, 404);
  };
});

let currentProfile: Profile = PROFILE_A;

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

// --------------------------------------------------------------------------
// Test A -- account switch across tenants
// --------------------------------------------------------------------------

describe("principal isolation of tenant-scoped state", () => {
  it("A: drops tenant A's data completely when another tenant signs in", async () => {
    installFetch();
    renderHarness();

    // -- analyst A signs in and opens an alert of tenant A ---------------
    currentProfile = PROFILE_A;
    await act(async () => {
      await authApi!.login("analyst-a@tenant-a.example", "Password123!");
    });

    handler = (url, _method, _body, _headers) => {
      if (url.includes("/auth/refresh")) {
        return jsonResponse({ access_token: createExpiringJwt(3600, currentProfile) });
      }
      if (url.includes("/auth/login")) {
        return jsonResponse({ access_token: createExpiringJwt(3600, currentProfile) });
      }
      if (url.includes("/auth/me")) {
        return jsonResponse(currentProfile);
      }
      if (url.includes("/auth/logout")) {
        return jsonResponse({ detail: "Session revoked" });
      }
      if (url.includes("/audit")) {
        return jsonResponse({
          items: [auditEvent(1, A_ACTOR)],
          total: 1,
          page: 1,
          page_size: 50,
        });
      }
      if (url.includes("/assignees")) {
        return jsonResponse({
          items: [
            {
              id: USER_A,
              email: A_ASSIGNEE,
              role: "analyst",
            },
          ],
        });
      }
      if (url.includes("/enrichment/")) {
        return jsonResponse([]);
      }
      if (/\/api\/v1\/alerts\/[^/?]+$/.test(url)) {
        return jsonResponse(
          makeDetail(ALERT_A, A_TITLE, A_NOTES, A_NORMALIZED, A_RAW)
        );
      }
      return jsonResponse({ detail: "not found" }, 404);
    };

    act(() => {
      useAlertStore.setState({ selectedAlertId: ALERT_A });
    });

    // A's data really is on screen before the switch.
    expect(await screen.findByText(A_TITLE, { selector: ".dp-title" })).toBeTruthy();
    expect(document.body.textContent).toContain(A_NOTES);
    expect(document.body.textContent).toContain(A_NORMALIZED);
    clickDrawerTab("raw");
    expect(await screen.findByText(/TENANT-A-RAW-MARKER/)).toBeTruthy();
    clickDrawerTab("normalized");
    await waitFor(() => expect(storeState().assignees.length).toBe(1));
    expect(document.body.textContent).toContain(A_ASSIGNEE);
    clickDrawerTab("audit");
    expect(await screen.findByTestId("audit-timeline")).toBeTruthy();
    expect(document.body.textContent).toContain(A_ACTOR);

    // -- analyst A logs out ----------------------------------------------
    await act(async () => {
      await authApi!.logout();
    });

    // The state is dropped immediately, not "eventually".
    assertNoTenantAData();

    // -- analyst B signs in to a different tenant ------------------------
    currentProfile = PROFILE_B;
    handler = (url, _method, _body, _headers) => {
      if (url.includes("/auth/refresh")) {
        return jsonResponse({ access_token: createExpiringJwt(3600, currentProfile) });
      }
      if (url.includes("/auth/login")) {
        return jsonResponse({ access_token: createExpiringJwt(3600, currentProfile) });
      }
      if (url.includes("/auth/me")) {
        return jsonResponse(currentProfile);
      }
      if (url.includes("/auth/logout")) {
        return jsonResponse({ detail: "Session revoked" });
      }
      if (url.includes("/audit")) {
        return jsonResponse({ items: [], total: 0, page: 1, page_size: 50 });
      }
      if (url.includes("/assignees")) {
        return jsonResponse({
          items: [
            {
              id: USER_B,
              email: B_ASSIGNEE,
              role: "analyst",
            },
          ],
        });
      }
      if (url.includes("/enrichment/")) {
        return jsonResponse([]);
      }
      if (url.includes(ALERT_B)) {
        return jsonResponse(
          makeDetail(ALERT_B, B_TITLE, B_NOTES, "B-NORMALIZED", "B-RAW")
        );
      }
      if (/\/api\/v1\/alerts\/[^/?]+$/.test(url)) {
        // Tenant B does not own alert A: the backend answers 404.
        return jsonResponse({ detail: "Alert not found" }, 404);
      }
      return jsonResponse({ detail: "not found" }, 404);
    };

    await act(async () => {
      await authApi!.login("analyst-b@tenant-b.example", "Password123!");
    });

    // B must not see a single byte of tenant A's data.
    assertNoTenantAData();

    // B opens one of *its own* alerts and sees only its own data.
    act(() => {
      useAlertStore.setState({ selectedAlertId: ALERT_B });
    });

    expect(
      await screen.findByText(B_TITLE, { selector: ".dp-title" })
    ).toBeTruthy();
    expect(document.body.textContent).not.toContain(A_TITLE);
    expect(document.body.textContent).not.toContain(A_NOTES);
    expect(document.body.textContent).not.toContain(A_NORMALIZED);
    expect(document.body.textContent).not.toContain(A_RAW);
    expect(document.body.textContent).not.toContain(A_ASSIGNEE);
    expect(document.body.textContent).not.toContain(A_ACTOR);
  });

  it("B: drops user A's data when another user of the same tenant signs in", async () => {
    installFetch();
    renderHarness();

    currentProfile = PROFILE_A;
    await act(async () => {
      await authApi!.login("analyst-a@tenant-a.example", "Password123!");
    });

    handler = (url, _method, _body, _headers) => {
      if (url.includes("/auth/")) {
        if (url.includes("/auth/login")) {
          return jsonResponse({ access_token: createExpiringJwt(3600, currentProfile) });
        }
        if (url.includes("/auth/me")) {
          return jsonResponse(currentProfile);
        }
        if (url.includes("/auth/refresh")) {
          return jsonResponse({ access_token: createExpiringJwt(3600, currentProfile) });
        }
        return jsonResponse({ detail: "Session revoked" });
      }
      if (url.includes("/audit")) {
        return jsonResponse({
          items: [auditEvent(1, A_ACTOR)],
          total: 1,
          page: 1,
          page_size: 50,
        });
      }
      if (url.includes("/assignees")) {
        return jsonResponse({
          items: [{ id: USER_A, email: A_ASSIGNEE, role: "analyst" }],
        });
      }
      if (url.includes("/enrichment/")) {
        return jsonResponse([]);
      }
      if (/\/api\/v1\/alerts\/[^/?]+$/.test(url)) {
        return jsonResponse(
          makeDetail(ALERT_A, A_TITLE, A_NOTES, A_NORMALIZED, A_RAW)
        );
      }
      return jsonResponse({ detail: "not found" }, 404);
    };

    act(() => {
      useAlertStore.setState({ selectedAlertId: ALERT_A });
    });

    expect(await screen.findByText(A_TITLE, { selector: ".dp-title" })).toBeTruthy();
    await waitFor(() => expect(storeState().assignees.length).toBe(1));

    // -- the same tenant, a different user -------------------------------
    currentProfile = PROFILE_A2;
    await act(async () => {
      await authApi!.logout();
    });
    await act(async () => {
      await authApi!.login("analyst-a2@tenant-a.example", "Password123!");
    });

    // A different user id is a different principal, even in the same
    // tenant: the caches must not be inherited.
    assertNoTenantAData();
  });

  it("C: ignores a late detail response for an alert that is no longer selected", async () => {
    installFetch();

    const detailA = deferred<Response>();
    const detailB = deferred<Response>();
    const enrichmentA = deferred<Response>();
    const enrichmentB = deferred<Response>();

    handler = (url, _method, _body, _headers) => {
      if (url.includes("/auth/")) {
        if (url.includes("/auth/login")) {
          return jsonResponse({ access_token: createExpiringJwt(3600, currentProfile) });
        }
        if (url.includes("/auth/me")) {
          return jsonResponse(currentProfile);
        }
        if (url.includes("/auth/refresh")) {
          return jsonResponse({ access_token: createExpiringJwt(3600, currentProfile) });
        }
        return jsonResponse({ detail: "Session revoked" });
      }
      if (url.includes("/audit")) {
        return jsonResponse({ items: [], total: 0, page: 1, page_size: 50 });
      }
      if (url.includes("/assignees")) {
        return jsonResponse({ items: [] });
      }
      if (url.includes("/enrichment/")) {
        if (url.includes(ALERT_A)) return enrichmentA.promise;
        return enrichmentB.promise;
      }
      if (url.includes(ALERT_A)) return detailA.promise;
      if (url.includes(ALERT_B)) return detailB.promise;
      return jsonResponse({ detail: "not found" }, 404);
    };

    renderHarness();
    currentProfile = PROFILE_A;
    await act(async () => {
      await authApi!.login("analyst-a@tenant-a.example", "Password123!");
    });

    // -- request for alert A ---------------------------------------------
    act(() => {
      useAlertStore.setState({ selectedAlertId: ALERT_A });
    });
    await waitFor(() => expect(calls.some((c) => c.url.includes(ALERT_A))).toBe(true));

    // -- the user switches to alert B before A answered -------------------
    act(() => {
      useAlertStore.setState({ selectedAlertId: ALERT_B });
    });
    await waitFor(() => expect(calls.some((c) => c.url.includes(ALERT_B))).toBe(true));

    // B answers first.
    await act(async () => {
      enrichmentB.resolve(jsonResponse([]));
      detailB.resolve(
        jsonResponse(makeDetail(ALERT_B, B_TITLE, B_NOTES, "B-NORMALIZED", "B-RAW"))
      );
      await Promise.resolve();
    });
    expect(await screen.findByText(B_TITLE, { selector: ".dp-title" })).toBeTruthy();

    // -- now the stale response for alert A arrives ----------------------
    await act(async () => {
      enrichmentA.resolve(jsonResponse([]));
      detailA.resolve(
        jsonResponse(makeDetail(ALERT_A, A_TITLE, A_NOTES, A_NORMALIZED, A_RAW))
      );
      await Promise.resolve();
    });

    // B's detail is still the one on screen.
    expect(
      (await screen.findByText(B_TITLE, { selector: ".dp-title" })).textContent
    ).toBe(B_TITLE);
    expect(document.body.textContent).not.toContain(A_TITLE);
    expect(storeState().alertDetail?.id).toBe(ALERT_B);
  });

  it("D: ignores a response that arrives after the principal was reset", async () => {
    installFetch();

    const detailA = deferred<Response>();
    const enrichmentA = deferred<Response>();
    const assigneesA = deferred<Response>();

    handler = (url, _method, _body, _headers) => {
      if (url.includes("/auth/")) {
        if (url.includes("/auth/login")) {
          return jsonResponse({ access_token: createExpiringJwt(3600, currentProfile) });
        }
        if (url.includes("/auth/me")) {
          return jsonResponse(currentProfile);
        }
        if (url.includes("/auth/refresh")) {
          return jsonResponse({ access_token: createExpiringJwt(3600, currentProfile) });
        }
        return jsonResponse({ detail: "Session revoked" });
      }
      if (url.includes("/audit")) {
        return jsonResponse({ items: [], total: 0, page: 1, page_size: 50 });
      }
      if (url.includes("/assignees")) {
        return assigneesA.promise;
      }
      if (url.includes("/enrichment/")) {
        return enrichmentA.promise;
      }
      if (/\/api\/v1\/alerts\/[^/?]+$/.test(url)) {
        return detailA.promise;
      }
      return jsonResponse({ detail: "not found" }, 404);
    };

    renderHarness();
    currentProfile = PROFILE_A;
    await act(async () => {
      await authApi!.login("analyst-a@tenant-a.example", "Password123!");
    });

    act(() => {
      useAlertStore.setState({ selectedAlertId: ALERT_A });
    });
    await waitFor(() => expect(calls.some((c) => c.url.includes(ALERT_A))).toBe(true));
    await waitFor(() => expect(calls.some((c) => c.url.includes("/assignees"))).toBe(true));

    // -- logout while both requests are in flight ------------------------
    await act(async () => {
      await authApi!.logout();
    });
    assertNoTenantAData();

    // -- the old responses arrive afterwards -----------------------------
    await act(async () => {
      enrichmentA.resolve(jsonResponse([]));
      detailA.resolve(
        jsonResponse(makeDetail(ALERT_A, A_TITLE, A_NOTES, A_NORMALIZED, A_RAW))
      );
      assigneesA.resolve(
        jsonResponse({ items: [{ id: USER_A, email: A_ASSIGNEE, role: "analyst" }] })
      );
      await Promise.resolve();
    });

    // They must not repopulate the store.
    assertNoTenantAData();
    expect(storeState().assignees).toEqual([]);
    expect(storeState().alertDetail).toBeNull();
  });

  it("E: ignores a stale mutation response and shows no success message", async () => {
    installFetch();

    const patchA = deferred<Response>();

    handler = (url, method, _body, _headers) => {
      if (url.includes("/auth/")) {
        if (url.includes("/auth/login")) {
          return jsonResponse({ access_token: createExpiringJwt(3600, currentProfile) });
        }
        if (url.includes("/auth/me")) {
          return jsonResponse(currentProfile);
        }
        if (url.includes("/auth/refresh")) {
          return jsonResponse({ access_token: createExpiringJwt(3600, currentProfile) });
        }
        return jsonResponse({ detail: "Session revoked" });
      }
      if (method === "PATCH") {
        return patchA.promise;
      }
      if (url.includes("/audit")) {
        return jsonResponse({ items: [], total: 0, page: 1, page_size: 50 });
      }
      if (url.includes("/assignees")) {
        return jsonResponse({ items: [] });
      }
      if (url.includes("/enrichment/")) {
        return jsonResponse([]);
      }
      if (/\/api\/v1\/alerts\/[^/?]+$/.test(url)) {
        return jsonResponse(
          makeDetail(ALERT_A, A_TITLE, A_NOTES, A_NORMALIZED, A_RAW)
        );
      }
      return jsonResponse({ detail: "not found" }, 404);
    };

    renderHarness();
    currentProfile = PROFILE_A;
    await act(async () => {
      await authApi!.login("analyst-a@tenant-a.example", "Password123!");
    });

    act(() => {
      useAlertStore.setState({ selectedAlertId: ALERT_A });
    });
    expect(await screen.findByText(A_TITLE, { selector: ".dp-title" })).toBeTruthy();

    // -- start a mutation and leave it pending ---------------------------
    act(() => {
      void storeState().applyWorkflowUpdate(
        { lifecycle_state: "triaged" },
        "Lifecycle set to triaged"
      );
    });
    await waitFor(() => expect(calls.some((c) => c.method === "PATCH")).toBe(true));

    // -- the principal changes while the mutation is in flight ------------
    currentProfile = PROFILE_B;
    await act(async () => {
      await authApi!.logout();
    });

    // -- the stale mutation response arrives ------------------------------
    await act(async () => {
      patchA.resolve(
        jsonResponse(
          makeDetail(ALERT_A, A_TITLE, A_NOTES, A_NORMALIZED, A_RAW)
        )
      );
      await Promise.resolve();
    });

    // The new principal sees neither the old detail nor a success message.
    assertNoTenantAData();
    expect(screen.queryByTestId("mutation-success")).toBeNull();
    expect(storeState().mutationSuccess).toBeNull();
  });

  it("F: keeps the analyst workspace across a normal token refresh", async () => {
    installFetch();
    renderHarness();

    currentProfile = PROFILE_A;
    await act(async () => {
      await authApi!.login("analyst-a@tenant-a.example", "Password123!");
    });

    handler = (url, _method, _body, _headers) => {
      if (url.includes("/auth/")) {
        if (url.includes("/auth/login")) {
          return jsonResponse({ access_token: createExpiringJwt(3600, currentProfile) });
        }
        if (url.includes("/auth/me")) {
          return jsonResponse(currentProfile);
        }
        if (url.includes("/auth/refresh")) {
          return jsonResponse({ access_token: createExpiringJwt(7200, currentProfile) });
        }
        return jsonResponse({ detail: "Session revoked" });
      }
      if (url.includes("/audit")) {
        return jsonResponse({ items: [], total: 0, page: 1, page_size: 50 });
      }
      if (url.includes("/assignees")) {
        return jsonResponse({ items: [] });
      }
      if (url.includes("/enrichment/")) {
        return jsonResponse([]);
      }
      if (/\/api\/v1\/alerts\/[^/?]+$/.test(url)) {
        return jsonResponse(
          makeDetail(ALERT_A, A_TITLE, A_NOTES, A_NORMALIZED, A_RAW)
        );
      }
      return jsonResponse({ detail: "not found" }, 404);
    };

    act(() => {
      useAlertStore.setState({ selectedAlertId: ALERT_A });
    });
    expect(await screen.findByText(A_TITLE, { selector: ".dp-title" })).toBeTruthy();

    // -- refresh the credentials, keep the principal ---------------------
    await act(async () => {
      await authApi!.refreshSession();
    });

    // The workspace survived: no reset, no flicker, no refetch.
    expect(storeState().alertDetail?.title).toBe(A_TITLE);
    expect(storeState().selectedAlertId).toBe(ALERT_A);
    expect(storeState().drawerNotes).toBe(A_NOTES);
    expect(
      (await screen.findByText(A_TITLE, { selector: ".dp-title" })).textContent
    ).toBe(A_TITLE);
    expect(document.body.textContent).toContain(A_NOTES);

    const detailCalls = calls.filter(
      (c) =>
        c.url.includes(`/api/v1/alerts/${ALERT_A}`) && !c.url.includes("/audit")
    );
    expect(detailCalls.length).toBe(1);
  });

  it("G: never presents a stale detail after a failed reload", async () => {
    installFetch();
    renderHarness();

    currentProfile = PROFILE_A;
    await act(async () => {
      await authApi!.login("analyst-a@tenant-a.example", "Password123!");
    });

    let failDetail = false;
    handler = (url, _method, _body, _headers) => {
      if (url.includes("/auth/")) {
        if (url.includes("/auth/login")) {
          return jsonResponse({ access_token: createExpiringJwt(3600, currentProfile) });
        }
        if (url.includes("/auth/me")) {
          return jsonResponse(currentProfile);
        }
        if (url.includes("/auth/refresh")) {
          return jsonResponse({ access_token: createExpiringJwt(3600, currentProfile) });
        }
        return jsonResponse({ detail: "Session revoked" });
      }
      if (url.includes("/audit")) {
        return jsonResponse({ items: [], total: 0, page: 1, page_size: 50 });
      }
      if (url.includes("/assignees")) {
        return jsonResponse({ items: [] });
      }
      if (url.includes("/enrichment/")) {
        return jsonResponse([]);
      }
      if (/\/api\/v1\/alerts\/[^/?]+$/.test(url)) {
        if (failDetail) {
          return jsonResponse({ detail: "Alert not found" }, 404);
        }
        return jsonResponse(
          makeDetail(ALERT_A, A_TITLE, A_NOTES, A_NORMALIZED, A_RAW)
        );
      }
      return jsonResponse({ detail: "not found" }, 404);
    };

    act(() => {
      useAlertStore.setState({ selectedAlertId: ALERT_A });
    });
    expect(await screen.findByText(A_TITLE, { selector: ".dp-title" })).toBeTruthy();

    // -- the next request for the same alert fails -----------------------
    failDetail = true;
    await act(async () => {
      await storeState().loadAlertDetail(ALERT_A);
    });

    // The stale detail is gone and the error is shown instead.
    expect(storeState().alertDetail).toBeNull();
    expect(screen.queryByText(A_TITLE, { selector: ".dp-title" })).toBeNull();
    expect(await screen.findByTestId("drawer-error")).toBeTruthy();
    expect(document.body.textContent).not.toContain(A_NOTES);
    expect(document.body.textContent).not.toContain(A_NORMALIZED);
  });

  it("H: does not let the websocket cache of the old principal survive a logout", async () => {
    const server = new MockWebSocketServer();
    (globalThis as unknown as { WebSocket: unknown }).WebSocket = class {
      constructor(url: string) {
        return server.connect(url) as unknown as WebSocket;
      }
    } as unknown as typeof WebSocket;

    installFetch();

    handler = (url, _method, _body, _headers) => {
      if (url.includes("/auth/")) {
        if (url.includes("/auth/login")) {
          return jsonResponse({ access_token: createExpiringJwt(3600, currentProfile) });
        }
        if (url.includes("/auth/me")) {
          return jsonResponse(currentProfile);
        }
        if (url.includes("/auth/refresh")) {
          return jsonResponse({ access_token: createExpiringJwt(3600, currentProfile) });
        }
        return jsonResponse({ detail: "Session revoked" });
      }
      if (url.startsWith("/api/v1/alerts?") || url === "/api/v1/alerts") {
        return jsonResponse({ items: [], total: 0, page: 1, page_size: 200 });
      }
      return jsonResponse({ detail: "not found" }, 404);
    };

    render(
      <AuthProvider>
        <AuthCapture />
        <AlertsStreamWatcher />
      </AuthProvider>
    );

    currentProfile = PROFILE_A;
    await act(async () => {
      await authApi!.login("analyst-a@tenant-a.example", "Password123!");
    });

    await waitFor(() => expect(server.activeConnections).toBe(1));

    // A frame of tenant A arrives and is still buffered.
    server.broadcast(
      JSON.stringify({
        type: "NEW_ALERT",
        tenant_id: TENANT_A,
        data: makeSummary(ALERT_A, A_TITLE),
      })
    );

    // -- logout before the buffer flushes --------------------------------
    await act(async () => {
      await authApi!.logout();
    });

    // The stream teardown flushes whatever is still buffered. That flush
    // happens *after* the principal was reset and must not repopulate the
    // alert cache of the (now) unauthenticated session.
    expect(storeState().alerts).toEqual([]);
    expect(document.body.textContent).not.toContain(A_TITLE);
  });
});

function clickDrawerTab(tab: "normalized" | "raw" | "audit") {
  fireEvent.click(screen.getByTestId(`drawer-tab-${tab}`));
}
