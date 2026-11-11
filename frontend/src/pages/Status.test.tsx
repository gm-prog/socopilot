import React from "react";
import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import Status from "./Status";
import { fetchOllamaStatus, fetchReadiness } from "../api/client";

// The backend readiness contract (backend/app/schemas/health.py,
// SubsystemHealthResponse) is a DICTIONARY of subsystem name -> status plus
// the API version. The mock below uses that exact shape on purpose: feeding
// the old array-shaped payload here would preserve the bug this test guards
// against.
vi.mock("../api/client", () => ({
  fetchReadiness: vi.fn(),
  fetchOllamaStatus: vi.fn(),
}));

const mockedFetchReadiness = vi.mocked(fetchReadiness);
const mockedFetchOllamaStatus = vi.mocked(fetchOllamaStatus);

describe("Status", () => {
  beforeEach(() => {
    vi.resetAllMocks();
  });

  it("renders one row per subsystem from the dictionary-shaped readiness checks", async () => {
    mockedFetchReadiness.mockResolvedValue({
      status: "ok",
      checks: {
        database: "ok",
        redis: "ok",
        celery: "ok",
      },
      version: "0.2.0",
    });
    mockedFetchOllamaStatus.mockResolvedValue({});

    render(<Status />);

    // Each subsystem from the dictionary is rendered by name...
    expect(await screen.findByText("database")).toBeTruthy();
    expect(screen.getByText("redis")).toBeTruthy();
    expect(screen.getByText("celery")).toBeTruthy();

    // ...with its dictionary value rendered as the row's status badge, and
    // the overall status badge on top (1 header row + 3 subsystem rows).
    const okTexts = screen.getAllByText("ok");
    expect(okTexts.length).toBe(4);

    const rows = screen.getAllByRole("row");
    expect(rows.length).toBe(4);

    for (const service of ["database", "redis", "celery"]) {
      const row = screen.getByText(service).closest("tr");
      expect(row).toBeTruthy();
      expect(row?.textContent).toContain("ok");
    }

    // The overall readiness status from the payload is shown as well.
    expect(screen.getByText("Readiness Checks")).toBeTruthy();
  });
});
