import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";

import IncidentConsole from "./IncidentConsole";
import { useAlertStore } from "../../store/alertStore";
import type { AlertSummary } from "../../types/alert";

/** Full AlertSummary fixture: representative of the backend schema contract. */
function makeAlert(id: string, enrichmentSummary: unknown): AlertSummary & { enrichment_summary: unknown } {
  return {
    id,
    title: `Incident ${id}`,
    severity: "high",
    status: "open",
    lifecycle_state: "new",
    source: "test-source",
    detected_at: "2026-01-01T12:00:00Z",
    ingested_at: "2026-01-01T12:00:05Z",
    last_seen_at: "2026-01-01T12:00:05Z",
    duplicate_count: 0,
    fingerprint: `fp-${id}`,
    time_bucket: "2026-01-01T12:00:00Z",
    assigned_to: null,
    tags: [],
    enrichment_summary: enrichmentSummary,
  };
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

    render(<IncidentConsole alerts={[makeAlert("alert-1", "")]} />);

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
        alerts={[makeAlert("alert-2", '{"foo":"bar","baz":2}')]}
      />
    );

    expect(screen.getByText("foo")).toBeTruthy();
    expect(screen.getByText("baz")).toBeTruthy();
  });
});
