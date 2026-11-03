import { renderHook, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

// The stream controller is a module singleton; capture every initial-history
// fetch so the assertions can check the page_size actually requested.
type PageParams = { page_size?: number };
const fetchAlertsMock = vi.fn(async (_params?: PageParams) => ({ items: [] }));

vi.mock("../api/alerts", () => ({
  fetchAlerts: (params?: PageParams) => fetchAlertsMock(params),
}));

// Stable identities are mandatory: the hook's consumer-registration effect
// depends on refreshSession/logout, so fresh function instances per render
// would resubscribe, notify the store, and loop renders forever.
const { stableAuth } = vi.hoisted(() => ({
  stableAuth: {
    token: "test-token",
    isAuthenticated: true,
    refreshSession: async () => true,
    logout: async () => undefined,
  },
}));

vi.mock("../context/AuthContext", () => ({
  useAuth: () => stableAuth,
}));

// jsdom has no WebSocket; the stream manager only constructs it and attaches
// listeners, so a no-op stand-in is sufficient here.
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
vi.stubGlobal("WebSocket", FakeWebSocket);

import { MAX_ALERT_PAGE_SIZE, useAlertsStream } from "./useAlertsStream";

describe("useAlertsStream initial history page size", () => {
  afterEach(() => {
    fetchAlertsMock.mockClear();
  });

  it("caps the documented constant at the backend limit", () => {
    // Backend /api/v1/alerts declares page_size le=200.
    expect(MAX_ALERT_PAGE_SIZE).toBe(200);
    expect(MAX_ALERT_PAGE_SIZE).toBeLessThanOrEqual(200);
  });

  it("defaults the initial history request to the backend maximum, never above it", async () => {
    renderHook(() => useAlertsStream());

    await waitFor(() => expect(fetchAlertsMock).toHaveBeenCalled());

    for (const call of fetchAlertsMock.mock.calls) {
      expect(call[0]?.page_size).toBeLessThanOrEqual(200);
    }
    expect(fetchAlertsMock.mock.calls[0][0]?.page_size).toBe(200);
  });

  it("clamps an oversized caller-supplied queue size to the backend limit", async () => {
    renderHook(() => useAlertsStream({ maxQueueSize: 5000 }));

    await waitFor(() => expect(fetchAlertsMock).toHaveBeenCalled());

    const last =
      fetchAlertsMock.mock.calls[fetchAlertsMock.mock.calls.length - 1];
    expect(last[0]?.page_size).toBe(200);
  });
});
