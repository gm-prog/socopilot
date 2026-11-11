import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";

import IncidentConsole from "./IncidentConsole";
import { useAlertStore } from "../../store/alertStore";
import type { AlertSummary } from "../../types/alert";

/**
 * A complete AlertSummary. The previous fixture passed only `id` plus
 * `enrichment_summary`, which no longer matches the real alert shape.
 */
function makeAlert(
  overrides: Partial<AlertSummary> & { enrichment_summary?: unknown } = {}
): AlertSummary & { enrichment_summary?: unknown } {
  const base: AlertSummary = {
    id: "11111111-1111-4111-8111-111111111111",
    title: "Test alert",
    severity: "high",
    status: "new",
    lifecycle_state: "new",
    source: "test-source",
    detected_at: "2026-01-01T00:00:00Z",
    ingested_at: "2026-01-01T00:00:00Z",
    last_seen_at: "2026-01-01T00:00:00Z",
    duplicate_count: 1,
    fingerprint: "fp-test",
    time_bucket: "2026-01-01T00:00:00Z",
    assigned_to: null,
    tags: [],
  };

  return { ...base, ...overrides };
}

describe("IncidentConsole", () => {
  beforeEach(() => {
    useAlertStore.setState({ selectedEntity: null, alerts: [] });
  });

  it("shows a fallback message when enrichment data is empty", () => {
    useAlertStore.setState({
      selectedEntity: {
        id: "alert-1",
        type: "ALERT",
        origin: "source-a",
        message: "test",
        delta: "0",
        status: "CRITICAL",
        timestamp: "12:00:00",
      },
    });

    render(
      <IncidentConsole
        alerts={[makeAlert({ id: "alert-1", enrichment_summary: "" })]}
      />
    );

    expect(screen.getByText("No enrichment data available")).toBeTruthy();
  });

  it("renders parsed enrichment keys from a JSON string", () => {
    useAlertStore.setState({
      selectedEntity: {
        id: "alert-2",
        type: "ALERT",
        origin: "source-b",
        message: "test",
        delta: "1",
        status: "WARNING",
        timestamp: "12:01:00",
      },
    });

    render(
      <IncidentConsole
        alerts={[makeAlert({ id: "alert-2", enrichment_summary: '{"foo":"bar","baz":2}' })]}
      />
    );

    expect(screen.getByText("foo")).toBeTruthy();
    expect(screen.getByText("baz")).toBeTruthy();
  });
});
