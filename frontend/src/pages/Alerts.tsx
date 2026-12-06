import { useEffect } from "react";
import "../styles/alerts-futuristic.css";
import "../styles/alerts-queue.css";

import AlertDetailDrawer from "../components/AlertDetailDrawer";
import { useAlertStore } from "../store/alertStore";
import type { AlertSummary } from "../types/alert";

/**
 * Analyst alert queue.
 *
 * Everything rendered here comes from the backend: the rows are the result
 * of `GET /api/v1/alerts` (server-paginated and server-filtered), the
 * lifecycle/assignee/notes/audit controls live in the detail drawer and
 * operate on the same real records. There are no fixtures, no invented
 * risk scores and no simulated mutations.
 */

const SEVERITY_FILTERS = [
  { value: "", label: "All severities" },
  { value: "critical", label: "Critical" },
  { value: "high", label: "High" },
  { value: "medium", label: "Medium" },
  { value: "low", label: "Low" },
  { value: "informational", label: "Informational" },
];

const LIFECYCLE_FILTERS = [
  { value: "", label: "All states" },
  { value: "new", label: "New" },
  { value: "triaged", label: "Triaged" },
  { value: "investigating", label: "Investigating" },
  { value: "contained", label: "Contained" },
  { value: "resolved", label: "Resolved" },
  { value: "false_positive", label: "False positive" },
];

/** Display-only mapping of the real lifecycle values onto the theme pills. */
const LIFECYCLE_PILL: Record<string, string> = {
  new: "NEW",
  triaged: "ACKNOWLEDGED",
  investigating: "IN_PROGRESS",
  contained: "ESCALATED",
  resolved: "CLOSED",
  false_positive: "FALSE_POSITIVE",
};

function severityPillClass(severity: string): string {
  const normalized = severity.toLowerCase();
  if (normalized === "informational" || normalized === "info") return "INFO";
  return normalized.toUpperCase();
}

function formatTimestamp(value: string): string {
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return value;
  return parsed.toLocaleString();
}

function shortId(id: string): string {
  return id.slice(0, 8);
}

export default function AlertsPage() {
  const queueItems = useAlertStore((state) => state.queueItems);
  const queueTotal = useAlertStore((state) => state.queueTotal);
  const queuePage = useAlertStore((state) => state.queuePage);
  const queuePageSize = useAlertStore((state) => state.queuePageSize);
  const queueSeverity = useAlertStore((state) => state.queueSeverity);
  const queueLifecycle = useAlertStore((state) => state.queueLifecycle);
  const queueLoading = useAlertStore((state) => state.queueLoading);
  const queueError = useAlertStore((state) => state.queueError);
  // The queue is emptied when the authenticated principal changes. The
  // generation makes the page fetch the new principal's queue instead of
  // showing an empty list until someone presses refresh.
  const principalGeneration = useAlertStore((state) => state.principalGeneration);

  const loadAlertQueue = useAlertStore((state) => state.loadAlertQueue);
  const setQueuePage = useAlertStore((state) => state.setQueuePage);
  const setQueueSeverity = useAlertStore((state) => state.setQueueSeverity);
  const setQueueLifecycle = useAlertStore((state) => state.setQueueLifecycle);
  const setSelectedAlertId = useAlertStore((state) => state.setSelectedAlertId);

  useEffect(() => {
    void loadAlertQueue();
  }, [loadAlertQueue, principalGeneration]);

  const totalPages = Math.max(1, Math.ceil(queueTotal / queuePageSize));
  const hasFilters = Boolean(queueSeverity || queueLifecycle);

  const openAlert = (alert: AlertSummary) => {
    setSelectedAlertId(alert.id);
  };

  return (
    <div className="alerts-shell">
      <div className="content">
        <div className="toolbar">
          <div className="page-title">Alert Queue</div>
          <div className="tb-sp" />
          <label className="tb-btn" htmlFor="severity-filter">
            <i className="ti ti-filter" /> Severity
          </label>
          <select
            id="severity-filter"
            data-testid="severity-filter"
            className="filter-select"
            value={queueSeverity}
            onChange={(event) => setQueueSeverity(event.target.value)}
          >
            {SEVERITY_FILTERS.map((option) => (
              <option key={option.value || "all"} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
          <label className="tb-btn" htmlFor="lifecycle-filter">
            <i className="ti ti-filter" /> State
          </label>
          <select
            id="lifecycle-filter"
            data-testid="lifecycle-filter"
            className="filter-select"
            value={queueLifecycle}
            onChange={(event) => setQueueLifecycle(event.target.value)}
          >
            {LIFECYCLE_FILTERS.map((option) => (
              <option key={option.value || "all"} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
          <button
            type="button"
            className="tb-btn"
            data-testid="refresh-queue"
            onClick={() => void loadAlertQueue()}
            disabled={queueLoading}
          >
            <i className="ti ti-refresh" /> Refresh
          </button>
        </div>

        <div className="table-area">
          <div className="table-wrap" data-testid="alert-queue">
            {queueLoading && (
              <div className="dp-empty" data-testid="queue-loading">
                <i className="ti ti-loader-2" />
                <div className="dp-empty-t">Loading alerts…</div>
                <div className="dp-empty-s">
                  Fetching the alert queue from the API.
                </div>
              </div>
            )}

            {!queueLoading && queueError && (
              <div className="dp-empty" data-testid="queue-error">
                <i className="ti ti-alert-triangle" />
                <div className="dp-empty-t">Could not load alerts</div>
                <div className="dp-empty-s">{queueError}</div>
                <button
                  type="button"
                  className="notes-save-btn"
                  data-testid="queue-retry"
                  onClick={() => void loadAlertQueue()}
                >
                  <i className="ti ti-refresh" /> Retry
                </button>
              </div>
            )}

            {!queueLoading && !queueError && queueItems.length === 0 && (
              <div className="dp-empty" data-testid="queue-empty">
                <i className="ti ti-inbox" />
                <div className="dp-empty-t">No alerts</div>
                <div className="dp-empty-s">
                  {hasFilters
                    ? "No alert matches the selected filters."
                    : "The queue is empty — no alerts have been ingested for this tenant."}
                </div>
              </div>
            )}

            {!queueLoading && !queueError && queueItems.length > 0 && (
              <table id="alert-table">
                <thead>
                  <tr>
                    <th className="col-sev">Sev</th>
                    <th className="col-title">Alert</th>
                    <th className="col-src">Source</th>
                    <th className="col-state">State</th>
                    <th className="col-time">Detected</th>
                    <th className="col-analyst">Assignee</th>
                    <th className="col-act">Action</th>
                  </tr>
                </thead>
                <tbody>
                  {queueItems.map((alert) => (
                    <tr
                      key={alert.id}
                      data-testid="alert-row"
                      data-alert-id={alert.id}
                      onClick={() => openAlert(alert)}
                    >
                      <td className="col-sev">
                        <span
                          className={`sev-pill ${severityPillClass(alert.severity)}`}
                        >
                          {alert.severity}
                        </span>
                      </td>
                      <td className="col-title">
                        <div className="title-wrap">
                          <span className="title-txt">{alert.title}</span>
                          <span className="mono">{shortId(alert.id)}</span>
                          {alert.duplicate_count > 1 && (
                            <span className="corr-tag">
                              {alert.duplicate_count} dup
                            </span>
                          )}
                        </div>
                      </td>
                      <td className="col-src">
                        <span className="src-pill">{alert.source}</span>
                      </td>
                      <td className="col-state">
                        <span
                          className={`state-pill st-${LIFECYCLE_PILL[alert.lifecycle_state] ?? "NEW"}`}
                        >
                          {alert.lifecycle_state.replace(/_/g, " ")}
                        </span>
                      </td>
                      <td className="col-time mono">
                        {formatTimestamp(alert.detected_at)}
                      </td>
                      <td className="col-analyst">
                        {alert.assigned_to_email ? (
                          <span className="analyst-name">
                            {alert.assigned_to_email}
                          </span>
                        ) : (
                          <span className="unassigned">Unassigned</span>
                        )}
                      </td>
                      <td className="col-act">
                        <button
                          type="button"
                          className="act-ic"
                          data-testid="open-alert"
                          aria-label={`Open ${alert.title}`}
                          onClick={(event) => {
                            event.stopPropagation();
                            openAlert(alert);
                          }}
                        >
                          <i className="ti ti-chevron-right" />
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </div>

        <div className="statusbar">
          <div className="sb-item">
            <span data-testid="queue-total">{queueTotal}</span> alerts
          </div>
          <div className="sb-item">
            <span data-testid="queue-page-label">
              Page {queuePage} / {totalPages}
            </span>
          </div>
          <div className="sb-sp2" />
          <div className="sb-pager">
            <button
              type="button"
              className="pg-b"
              data-testid="page-prev"
              aria-label="Previous page"
              disabled={queuePage <= 1 || queueLoading}
              onClick={() => setQueuePage(queuePage - 1)}
            >
              <i className="ti ti-chevron-left" />
            </button>
            <span className="pg-label" data-testid="page-label">
              Page {queuePage} / {totalPages}
            </span>
            <button
              type="button"
              className="pg-b"
              data-testid="page-next"
              aria-label="Next page"
              disabled={queuePage >= totalPages || queueLoading}
              onClick={() => setQueuePage(queuePage + 1)}
            >
              <i className="ti ti-chevron-right" />
            </button>
          </div>
        </div>
      </div>

      <AlertDetailDrawer />
    </div>
  );
}
