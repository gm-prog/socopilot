import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import AlertsPage from "./Alerts";
import { useAlertStore } from "../store/alertStore";
import { AuthContext } from "../context/AuthContext";
import type { AuthContextType } from "../context/AuthContext";

/**
 * Queue tests run against the real API layer: only the network boundary
 * (`global.fetch`) is replaced. The production Zod schemas therefore
 * validate every payload, so a contract mismatch between the frontend and
 * the backend fails these tests instead of being hidden by a mock.
 */

const ALERT_ID = "11111111-1111-4111-8111-111111111111";
const ALERT_ID_2 = "22222222-2222-4222-8222-222222222222";
const USER_ID = "33333333-3333-4333-8333-333333333333";

function makeSummary(overrides: Record<string, unknown> = {}) {
  return {
    id: ALERT_ID,
    title: "Suspicious PowerShell encoded command",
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
    ...overrides,
  };
}

function makeDetail(overrides: Record<string, unknown> = {}) {
  return {
    ...makeSummary(),
    description: "Encoded base64 command executed by a non-admin user.",
    source_event_id: "evt-1",
    raw_event_id: null,
    normalized_payload: { rule: "encoded-powershell" },
    raw_payload: null,
    enrichment_summary: null,
    analyst_notes: null,
    assigned_at: null,
    closed_at: null,
    iocs: [],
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
  handler: (url: string, method: string, body: unknown) => Response | Promise<Response>
) {
  const mock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === "string" ? input : String(input);
    const method = (init?.method ?? "GET").toUpperCase();
    let body: unknown = null;
    if (typeof init?.body === "string") {
      body = JSON.parse(init.body);
    }
    calls.push({ url, method, body });
    return handler(url, method, body);
  });
  vi.stubGlobal("fetch", mock);
  return mock;
}

const authValue = (role: string): AuthContextType => ({
  user: {
    id: USER_ID,
    email: "analyst@example.com",
    role,
    tenant_id: "44444444-4444-4444-8444-444444444444",
  },
  token: "token",
  status: "authenticated",
  isAuthenticated: true,
  login: async () => {},
  logout: async () => {},
  refreshSession: async () => "token",
});

function renderPage(role = "analyst") {
  return render(
    <AuthContext.Provider value={authValue(role)}>
      <AlertsPage />
    </AuthContext.Provider>
  );
}

beforeEach(() => {
  calls.length = 0;
  useAlertStore.setState({
    queueItems: [],
    queueTotal: 0,
    queuePage: 1,
    queuePageSize: 25,
    queueSeverity: "",
    queueLifecycle: "",
    queueLoading: false,
    queueError: null,
    selectedAlertId: null,
    alertDetail: null,
    detailError: null,
    drawerNotes: "",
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
  });
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("analyst alert queue", () => {
  it("renders the alerts returned by the API", async () => {
    installFetch((url) => {
      if (url.startsWith("/api/v1/alerts?") || url === "/api/v1/alerts") {
        return jsonResponse({
          items: [makeSummary(), makeSummary({ id: ALERT_ID_2, title: "Second alert" })],
          total: 2,
          page: 1,
          page_size: 25,
        });
      }
      return jsonResponse({ items: [] });
    });

    renderPage();

    expect(await screen.findByText("Suspicious PowerShell encoded command")).toBeTruthy();
    expect(screen.getByText("Second alert")).toBeTruthy();
    expect(screen.getByTestId("queue-total").textContent).toBe("2");
    expect(screen.getAllByTestId("alert-row")).toHaveLength(2);
  });

  it("shows the empty state when the queue is empty", async () => {
    installFetch(() =>
      jsonResponse({ items: [], total: 0, page: 1, page_size: 25 })
    );

    renderPage();

    expect(await screen.findByTestId("queue-empty")).toBeTruthy();
    expect(screen.queryAllByTestId("alert-row")).toHaveLength(0);
  });

  it("shows an error state and reloads on retry", async () => {
    let attempt = 0;
    installFetch(() => {
      attempt += 1;
      if (attempt === 1) {
        return jsonResponse({ detail: "boom" }, 500);
      }
      return jsonResponse({
        items: [makeSummary()],
        total: 1,
        page: 1,
        page_size: 25,
      });
    });

    renderPage();

    expect(await screen.findByTestId("queue-error")).toBeTruthy();
    expect(screen.queryAllByTestId("alert-row")).toHaveLength(0);

    fireEvent.click(screen.getByTestId("queue-retry"));

    expect(await screen.findByText("Suspicious PowerShell encoded command")).toBeTruthy();
    expect(screen.queryByTestId("queue-error")).toBeNull();
  });

  it("requests the next page from the server", async () => {
    installFetch((url) => {
      const params = new URLSearchParams(url.split("?")[1] ?? "");
      const page = Number(params.get("page") ?? "1");
      return jsonResponse({
        items: [
          makeSummary({
            id: `${String(page).repeat(8)}-1111-4111-8111-111111111111`,
          }),
        ],
        total: 40,
        page,
        page_size: 25,
      });
    });

    renderPage();

    await screen.findByTestId("alert-row");
    fireEvent.click(screen.getByTestId("page-next"));

    await waitFor(() => {
      const pageTwoCall = calls.find(
        (call) => call.url.includes("page=2") && call.method === "GET"
      );
      expect(pageTwoCall).toBeTruthy();
    });
    expect((await screen.findByTestId("page-label")).textContent).toContain(
      "Page 2 / 2"
    );
  });

  it("applies severity and lifecycle filters on the server", async () => {
    installFetch(() =>
      jsonResponse({ items: [], total: 0, page: 1, page_size: 25 })
    );

    renderPage();
    await screen.findByTestId("queue-empty");

    fireEvent.change(screen.getByTestId("severity-filter"), {
      target: { value: "critical" },
    });
    await waitFor(() => {
      expect(
        calls.some((call) => call.url.includes("severity=critical"))
      ).toBe(true);
    });

    fireEvent.change(screen.getByTestId("lifecycle-filter"), {
      target: { value: "investigating" },
    });
    await waitFor(() => {
      expect(
        calls.some((call) => call.url.includes("lifecycle_state=investigating"))
      ).toBe(true);
    });
  });

  it("opens the alert detail for the selected row", async () => {
    installFetch((url) => {
      if (url.includes("/audit")) {
        return jsonResponse({ items: [], total: 0, page: 1, page_size: 100 });
      }
      if (url.includes("/assignees")) {
        return jsonResponse({ items: [] });
      }
      if (url.includes("/enrichment/")) {
        return jsonResponse([]);
      }
      if (/\/api\/v1\/alerts\/[^/?]+$/.test(url)) {
        return jsonResponse(makeDetail());
      }
      return jsonResponse({
        items: [makeSummary()],
        total: 1,
        page: 1,
        page_size: 25,
      });
    });

    renderPage();

    fireEvent.click(await screen.findByTestId("alert-row"));

    expect(await screen.findByTestId("alert-drawer")).toBeTruthy();
    expect(
      await screen.findByText("Suspicious PowerShell encoded command", {
        selector: ".dp-title",
      })
    ).toBeTruthy();
  });

  it("refreshes the queue row after a successful mutation", async () => {
    let patched = false;
    installFetch((url, method, _body) => {
      if (method === "PATCH") {
        patched = true;
        return jsonResponse(
          makeDetail({ lifecycle_state: "investigating", closed_at: null })
        );
      }
      if (url.includes("/audit")) {
        return jsonResponse({ items: [], total: 0, page: 1, page_size: 100 });
      }
      if (url.includes("/assignees")) {
        return jsonResponse({ items: [] });
      }
      if (url.includes("/enrichment/")) {
        return jsonResponse([]);
      }
      if (/\/api\/v1\/alerts\/[^/?]+$/.test(url)) {
        return jsonResponse(makeDetail());
      }
      return jsonResponse({
        items: [
          makeSummary({
            lifecycle_state: patched ? "investigating" : "new",
          }),
        ],
        total: 1,
        page: 1,
        page_size: 25,
      });
    });

    renderPage();

    fireEvent.click(await screen.findByTestId("alert-row"));
    await screen.findByTestId("alert-drawer");

    const listCallsBefore = calls.filter(
      (call) => call.url.startsWith("/api/v1/alerts?") || call.url === "/api/v1/alerts"
    ).length;

    fireEvent.click(await screen.findByTestId("lifecycle-investigating"));

    await waitFor(() => {
      const listCallsAfter = calls.filter(
        (call) =>
          call.url.startsWith("/api/v1/alerts?") || call.url === "/api/v1/alerts"
      ).length;
      expect(listCallsAfter).toBeGreaterThan(listCallsBefore);
    });

    await waitFor(() => {
      expect(
        screen.getAllByTestId("alert-row")[0].textContent?.toLowerCase()
      ).toContain("investigating");
    });
  });
});
