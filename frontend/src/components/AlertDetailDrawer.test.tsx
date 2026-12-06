import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import AlertDetailDrawer from "./AlertDetailDrawer";
import { useAlertStore } from "../store/alertStore";
import { AuthContext } from "../context/AuthContext";
import type { AuthContextType } from "../context/AuthContext";

/**
 * Drawer tests exercise the real API layer (only `global.fetch` is
 * replaced), so the Zod response schemas validate every payload the drawer
 * renders.
 */

const ALERT_ID = "11111111-1111-4111-8111-111111111111";
const ASSIGNEES = [
  { id: "33333333-3333-4333-8333-333333333333", email: "lead@example.com", role: "lead" },
  { id: "55555555-5555-4555-8555-555555555555", email: "peer@example.com", role: "analyst" },
];

function makeDetail(overrides: Record<string, unknown> = {}) {
  return {
    id: ALERT_ID,
    title: "Credential dumping via LSASS access",
    severity: "critical",
    status: "NORMALIZED",
    lifecycle_state: "new",
    source: "edr",
    detected_at: "2026-12-01T10:00:00Z",
    ingested_at: "2026-12-01T10:00:05Z",
    last_seen_at: "2026-12-01T10:00:05Z",
    duplicate_count: 3,
    fingerprint: "fingerprint-1",
    time_bucket: "2026-12-01T10:00:00Z",
    assigned_to: null,
    assigned_to_email: null,
    tags: [],
    description: "LSASS memory read by a suspicious process.",
    source_event_id: "evt-1",
    raw_event_id: null,
    normalized_payload: { rule: "lsass-access" },
    raw_payload: null,
    enrichment_summary: null,
    analyst_notes: null,
    assigned_at: null,
    closed_at: null,
    iocs: [
      {
        id: "66666666-6666-4666-8666-666666666666",
        ioc_type: "process",
        ioc_value: "mimikatz.exe",
        confidence: 0.98,
      },
    ],
    ...overrides,
  };
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

type FetchCall = { url: string; method: string; body: unknown };
const calls: FetchCall[] = [];

function installFetch(
  handler: (
    url: string,
    method: string,
    body: unknown
  ) => Response | Promise<Response>
) {
  const mock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === "string" ? input : String(input);
    const method = (init?.method ?? "GET").toUpperCase();
    let body: unknown = null;
    if (typeof init?.body === "string") body = JSON.parse(init.body);
    calls.push({ url, method, body });
    return handler(url, method, body);
  });
  vi.stubGlobal("fetch", mock);
  return mock;
}

const authValue = (role: string): AuthContextType => ({
  user: {
    id: "77777777-7777-4777-8777-777777777777",
    email: `${role}@example.com`,
    role,
    tenant_id: "88888888-8888-4888-8888-888888888888",
  },
  token: "token",
  status: "authenticated",
  isAuthenticated: true,
  login: async () => {},
  logout: async () => {},
  refreshSession: async () => "token",
});

function renderDrawer(role = "analyst") {
  return render(
    <AuthContext.Provider value={authValue(role)}>
      <AlertDetailDrawer />
    </AuthContext.Provider>
  );
}

function patchCall() {
  return calls.find((call) => call.method === "PATCH");
}

beforeEach(() => {
  calls.length = 0;
  useAlertStore.setState({
    selectedAlertId: ALERT_ID,
    alertDetail: null,
    detailError: null,
    detailLoading: false,
    drawerNotes: "",
    drawerTab: "normalized",
    assignees: [],
    assigneesLoading: false,
    assigneesLoaded: false,
    assigneesError: null,
    auditEvents: [],
    auditTotal: 0,
    auditLoading: false,
    auditError: null,
    mutationPending: false,
    mutationError: null,
    mutationSuccess: null,
    queueItems: [],
    queueTotal: 0,
    queuePage: 1,
    queuePageSize: 25,
    queueSeverity: "",
    queueLifecycle: "",
    queueLoading: false,
    queueError: null,
  });
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("alert detail drawer", () => {
  it("renders the real alert detail and its indicators", async () => {
    installFetch((url) => {
      if (url.includes("/audit")) {
        return jsonResponse({ items: [], total: 0, page: 1, page_size: 100 });
      }
      if (url.includes("/assignees")) {
        return jsonResponse({ items: ASSIGNEES });
      }
      if (url.includes("/enrichment/")) return jsonResponse([]);
      if (url.startsWith("/api/v1/alerts?")) {
        return jsonResponse({ items: [], total: 0, page: 1, page_size: 25 });
      }
      return jsonResponse(makeDetail());
    });

    renderDrawer();

    expect(
      await screen.findByText("Credential dumping via LSASS access", {
        selector: ".dp-title",
      })
    ).toBeTruthy();
    expect(screen.getByText("mimikatz.exe")).toBeTruthy();
    expect(screen.getByTestId("current-assignee").textContent).toBe("Unassigned");
    expect(screen.getByTestId("no-enrichment")).toBeTruthy();
  });

  it("lists the assignable colleagues of the tenant", async () => {
    installFetch((url) => {
      if (url.includes("/audit")) {
        return jsonResponse({ items: [], total: 0, page: 1, page_size: 100 });
      }
      if (url.includes("/assignees")) {
        return jsonResponse({ items: ASSIGNEES });
      }
      if (url.includes("/enrichment/")) return jsonResponse([]);
      if (url.startsWith("/api/v1/alerts?")) {
        return jsonResponse({ items: [], total: 0, page: 1, page_size: 25 });
      }
      return jsonResponse(makeDetail());
    });

    renderDrawer();

    const select = (await screen.findByTestId(
      "assignee-select"
    )) as HTMLSelectElement;
    await waitFor(() => {
      expect(select.options).toHaveLength(3);
    });
    expect(select.options[1].textContent).toContain("lead@example.com");
  });

  it("assigns the alert to the selected analyst", async () => {
    installFetch((url, method, _body) => {
      if (method === "PATCH") {
        return jsonResponse(
          makeDetail({
            assigned_to: ASSIGNEES[1].id,
            assigned_to_email: ASSIGNEES[1].email,
          })
        );
      }
      if (url.includes("/audit")) {
        return jsonResponse({ items: [], total: 0, page: 1, page_size: 100 });
      }
      if (url.includes("/assignees")) {
        return jsonResponse({ items: ASSIGNEES });
      }
      if (url.includes("/enrichment/")) return jsonResponse([]);
      if (url.startsWith("/api/v1/alerts?")) {
        return jsonResponse({ items: [], total: 0, page: 1, page_size: 25 });
      }
      return jsonResponse(makeDetail());
    });

    renderDrawer();

    const select = (await screen.findByTestId(
      "assignee-select"
    )) as HTMLSelectElement;
    await waitFor(() => expect(select.options).toHaveLength(3));

    fireEvent.change(select, { target: { value: ASSIGNEES[1].id } });
    fireEvent.click(screen.getByTestId("assign-button"));

    await waitFor(() => expect(patchCall()).toBeTruthy());
    expect(patchCall()?.body).toEqual({ assigned_to: ASSIGNEES[1].id });
    expect(await screen.findByTestId("mutation-success")).toBeTruthy();
    expect(
      (await screen.findByTestId("current-assignee")).textContent
    ).toBe("peer@example.com");
  });

  it("unassigns the alert explicitly", async () => {
    installFetch((url, method) => {
      if (method === "PATCH") {
        return jsonResponse(makeDetail({ assigned_to: null, assigned_to_email: null }));
      }
      if (url.includes("/audit")) {
        return jsonResponse({ items: [], total: 0, page: 1, page_size: 100 });
      }
      if (url.includes("/assignees")) {
        return jsonResponse({ items: ASSIGNEES });
      }
      if (url.includes("/enrichment/")) return jsonResponse([]);
      return jsonResponse(
        makeDetail({
          assigned_to: ASSIGNEES[1].id,
          assigned_to_email: ASSIGNEES[1].email,
        })
      );
    });

    renderDrawer();

    await screen.findByTestId("current-assignee");
    await waitFor(() =>
      expect(
        (screen.getByTestId("unassign-button") as HTMLButtonElement).disabled
      ).toBe(false)
    );

    fireEvent.click(screen.getByTestId("unassign-button"));

    await waitFor(() => expect(patchCall()).toBeTruthy());
    expect(patchCall()?.body).toEqual({ assigned_to: null });
  });

  it("changes the lifecycle state", async () => {
    installFetch((url, method) => {
      if (method === "PATCH") {
        return jsonResponse(makeDetail({ lifecycle_state: "investigating" }));
      }
      if (url.includes("/audit")) {
        return jsonResponse({ items: [], total: 0, page: 1, page_size: 100 });
      }
      if (url.includes("/assignees")) {
        return jsonResponse({ items: ASSIGNEES });
      }
      if (url.includes("/enrichment/")) return jsonResponse([]);
      if (url.startsWith("/api/v1/alerts?")) {
        return jsonResponse({ items: [], total: 0, page: 1, page_size: 25 });
      }
      return jsonResponse(makeDetail());
    });

    renderDrawer();

    fireEvent.click(await screen.findByTestId("lifecycle-investigating"));

    await waitFor(() => expect(patchCall()).toBeTruthy());
    expect(patchCall()?.body).toEqual({ lifecycle_state: "investigating" });
  });

  it("saves analyst notes", async () => {
    installFetch((url, method) => {
      if (method === "PATCH") {
        return jsonResponse(makeDetail({ analyst_notes: "credential dumping" }));
      }
      if (url.includes("/audit")) {
        return jsonResponse({ items: [], total: 0, page: 1, page_size: 100 });
      }
      if (url.includes("/assignees")) {
        return jsonResponse({ items: ASSIGNEES });
      }
      if (url.includes("/enrichment/")) return jsonResponse([]);
      if (url.startsWith("/api/v1/alerts?")) {
        return jsonResponse({ items: [], total: 0, page: 1, page_size: 25 });
      }
      return jsonResponse(makeDetail());
    });

    renderDrawer();

    const textarea = (await screen.findByTestId(
      "notes-input"
    )) as HTMLTextAreaElement;
    fireEvent.change(textarea, { target: { value: "credential dumping" } });
    fireEvent.click(screen.getByTestId("save-notes"));

    await waitFor(() => expect(patchCall()).toBeTruthy());
    expect(patchCall()?.body).toEqual({ analyst_notes: "credential dumping" });
  });

  it("renders the recorded audit history", async () => {
    installFetch((url) => {
      if (url.includes("/audit")) {
        return jsonResponse({
          items: [
            {
              id: 1,
              action: "alert.lifecycle_changed",
              resource_type: "normalized_alert",
              resource_id: ALERT_ID,
              actor_id: "77777777-7777-4777-8777-777777777777",
              actor_email: "analyst@example.com",
              metadata: { from: "new", to: "investigating" },
              created_at: "2026-12-01T11:00:00Z",
            },
          ],
          total: 1,
          page: 1,
          page_size: 100,
        });
      }
      if (url.includes("/assignees")) {
        return jsonResponse({ items: ASSIGNEES });
      }
      if (url.includes("/enrichment/")) return jsonResponse([]);
      if (url.startsWith("/api/v1/alerts?")) {
        return jsonResponse({ items: [], total: 0, page: 1, page_size: 25 });
      }
      return jsonResponse(makeDetail());
    });

    renderDrawer();

    fireEvent.click(await screen.findByTestId("drawer-tab-audit"));

    expect(await screen.findByTestId("audit-timeline")).toBeTruthy();
    expect(screen.getByText("Lifecycle changed")).toBeTruthy();
    expect(
      screen.getByText(/Lifecycle changed from new to investigating/)
    ).toBeTruthy();
  });

  it("hides mutation controls for readonly users", async () => {
    installFetch((url) => {
      if (url.includes("/audit")) {
        return jsonResponse({ items: [], total: 0, page: 1, page_size: 100 });
      }
      if (url.includes("/assignees")) {
        return jsonResponse({ items: ASSIGNEES });
      }
      if (url.includes("/enrichment/")) return jsonResponse([]);
      if (url.startsWith("/api/v1/alerts?")) {
        return jsonResponse({ items: [], total: 0, page: 1, page_size: 25 });
      }
      return jsonResponse(makeDetail());
    });

    renderDrawer("readonly");

    await screen.findByTestId("current-assignee");

    expect(screen.queryByTestId("assignee-select")).toBeNull();
    expect(screen.queryByTestId("assign-button")).toBeNull();
    expect(screen.queryByTestId("unassign-button")).toBeNull();
    expect(
      (screen.getByTestId("lifecycle-investigating") as HTMLButtonElement)
        .disabled
    ).toBe(true);
    expect(
      (screen.getByTestId("save-notes") as HTMLButtonElement).disabled
    ).toBe(true);
    expect(screen.getByTestId("readonly-notice")).toBeTruthy();
  });

  it("reports a failed mutation without claiming success", async () => {
    installFetch((url, method) => {
      if (method === "PATCH") {
        return jsonResponse({ detail: "Assignee not found" }, 404);
      }
      if (url.includes("/audit")) {
        return jsonResponse({ items: [], total: 0, page: 1, page_size: 100 });
      }
      if (url.includes("/assignees")) {
        return jsonResponse({ items: ASSIGNEES });
      }
      if (url.includes("/enrichment/")) return jsonResponse([]);
      if (url.startsWith("/api/v1/alerts?")) {
        return jsonResponse({ items: [], total: 0, page: 1, page_size: 25 });
      }
      return jsonResponse(makeDetail());
    });

    renderDrawer();

    const select = (await screen.findByTestId(
      "assignee-select"
    )) as HTMLSelectElement;
    await waitFor(() => expect(select.options).toHaveLength(3));

    fireEvent.change(select, { target: { value: ASSIGNEES[1].id } });
    fireEvent.click(screen.getByTestId("assign-button"));

    const error = await screen.findByTestId("mutation-error");
    expect(error.textContent).toContain("Assignee not found");
    expect(screen.queryByTestId("mutation-success")).toBeNull();
  });

  it("does not show a success message before the API confirms", async () => {
    let releasePatch!: () => void;
    const pending = new Promise<void>((resolve) => {
      releasePatch = resolve;
    });

    installFetch(async (url, method) => {
      if (method === "PATCH") {
        await pending;
        return jsonResponse(makeDetail({ lifecycle_state: "resolved" }));
      }
      if (url.includes("/audit")) {
        return jsonResponse({ items: [], total: 0, page: 1, page_size: 100 });
      }
      if (url.includes("/assignees")) {
        return jsonResponse({ items: ASSIGNEES });
      }
      if (url.includes("/enrichment/")) return jsonResponse([]);
      if (url.startsWith("/api/v1/alerts?")) {
        return jsonResponse({ items: [], total: 0, page: 1, page_size: 25 });
      }
      return jsonResponse(makeDetail());
    });

    renderDrawer();

    fireEvent.click(await screen.findByTestId("lifecycle-resolved"));

    await waitFor(() => expect(patchCall()).toBeTruthy());
    expect(screen.queryByTestId("mutation-success")).toBeNull();

    releasePatch();

    expect(await screen.findByTestId("mutation-success")).toBeTruthy();
  });

  it("labels the audit history as a bounded page and loads older events on demand", async () => {
    const TOTAL = 120;
    const PAGE_SIZE = 50;

    const eventsFor = (page: number) => {
      const count = page === 3 ? TOTAL - 2 * PAGE_SIZE : PAGE_SIZE;
      return Array.from({ length: count }, (_, index) => ({
        id: (page - 1) * PAGE_SIZE + index + 1,
        action: "alert.lifecycle_changed",
        resource_type: "normalized_alert",
        resource_id: ALERT_ID,
        actor_id: "77777777-7777-4777-8777-777777777777",
        actor_email: "analyst@example.com",
        metadata: { from: "new", to: "triaged" },
        created_at: "2026-12-01T11:00:00Z",
      }));
    };

    installFetch((url) => {
      if (url.includes("/audit")) {
        const params = new URLSearchParams(url.split("?")[1] ?? "");
        const page = Number(params.get("page") ?? "1");
        return jsonResponse({
          items: eventsFor(page),
          total: TOTAL,
          page,
          page_size: PAGE_SIZE,
        });
      }
      if (url.includes("/assignees")) {
        return jsonResponse({ items: ASSIGNEES });
      }
      if (url.includes("/enrichment/")) return jsonResponse([]);
      if (url.startsWith("/api/v1/alerts?")) {
        return jsonResponse({ items: [], total: 0, page: 1, page_size: 25 });
      }
      return jsonResponse(makeDetail());
    });

    renderDrawer();

    fireEvent.click(await screen.findByTestId("drawer-tab-audit"));

    // The visible history is a bounded page, and the drawer says so.
    const range = await screen.findByTestId("audit-range");
    expect(range.textContent).toContain("Showing 1–50 of 120 recorded events");
    expect(range.textContent).toContain("page 1 of 3");

    // Older events are reachable on demand, not claimed to be loaded.
    fireEvent.click(screen.getByTestId("audit-next"));

    await waitFor(() => {
      expect(screen.getByTestId("audit-range").textContent).toContain(
        "Showing 51–100 of 120 recorded events"
      );
    });
    expect(
      calls.some((call) => call.url.includes("/audit?") && call.url.includes("page=2"))
    ).toBe(true);

    fireEvent.click(screen.getByTestId("audit-prev"));

    await waitFor(() => {
      expect(screen.getByTestId("audit-range").textContent).toContain(
        "Showing 1–50 of 120 recorded events"
      );
    });
  });

  it("offers a retry after a failed assignee request", async () => {
    let attempts = 0;
    installFetch((url) => {
      if (url.includes("/assignees")) {
        attempts += 1;
        if (attempts === 1) {
          return jsonResponse({ detail: "boom" }, 500);
        }
        return jsonResponse({ items: ASSIGNEES });
      }
      if (url.includes("/audit")) {
        return jsonResponse({ items: [], total: 0, page: 1, page_size: 100 });
      }
      if (url.includes("/enrichment/")) return jsonResponse([]);
      if (url.startsWith("/api/v1/alerts?")) {
        return jsonResponse({ items: [], total: 0, page: 1, page_size: 25 });
      }
      return jsonResponse(makeDetail());
    });

    renderDrawer();

    expect(await screen.findByTestId("assignees-error")).toBeTruthy();

    fireEvent.click(screen.getByTestId("assignees-retry"));

    const select = (await screen.findByTestId(
      "assignee-select"
    )) as HTMLSelectElement;
    await waitFor(() => expect(select.options).toHaveLength(3));
    expect(screen.queryByTestId("assignees-error")).toBeNull();
  });
});
