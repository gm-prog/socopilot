import { useContext, useEffect, useState } from "react";

import { AuthContext } from "../context/AuthContext";
import { useAlertStore } from "../store/alertStore";
import type { AuditEvent } from "../types/alert";

/**
 * Analyst detail drawer for a normalized alert.
 *
 * Every value shown here comes from the API: the alert detail, its IOCs, the
 * enrichment summary (only when enrichment really ran), the list of
 * assignable colleagues and the recorded audit history. Lifecycle, assignment
 * and note changes are sent to `PATCH /api/v1/alerts/{id}` and are only
 * reported as successful once the backend confirmed them.
 */

const LIFECYCLE_STATES = [
  "new",
  "triaged",
  "investigating",
  "contained",
  "resolved",
  "false_positive",
] as const;

const WRITE_ROLES = ["analyst", "lead", "admin"];

const AUDIT_LABELS: Record<string, string> = {
  "alert.lifecycle_changed": "Lifecycle changed",
  "alert.assigned": "Assigned",
  "alert.reassigned": "Reassigned",
  "alert.unassigned": "Unassigned",
  "alert.notes_changed": "Analyst notes changed",
  "alert.tags_changed": "Tags changed",
};

function formatTimestamp(value: string): string {
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return value;
  return parsed.toLocaleString();
}

function describeEvent(event: AuditEvent): string {
  const metadata = event.metadata ?? {};
  switch (event.action) {
    case "alert.lifecycle_changed":
      return `Lifecycle changed from ${String(metadata.from ?? "?")} to ${String(
        metadata.to ?? "?"
      )}`;
    case "alert.assigned":
      return "Alert assigned";
    case "alert.reassigned":
      return `Reassigned from ${String(metadata.from_assignee_id ?? "?")} to ${String(
        metadata.to_assignee_id ?? "?"
      )}`;
    case "alert.unassigned":
      return "Alert unassigned";
    case "alert.notes_changed":
      return `Analyst notes changed (${String(metadata.to_length ?? 0)} characters)`;
    case "alert.tags_changed":
      return `Tags changed (${String(metadata.to_count ?? 0)} tags)`;
    default:
      return event.action;
  }
}

export default function AlertDetailDrawer() {
  const auth = useContext(AuthContext);
  const role = auth?.user?.role ?? null;
  // Fail closed: without a known identity no mutation control is offered.
  const canMutate = role !== null && WRITE_ROLES.includes(role);

  const selectedAlertId = useAlertStore((state) => state.selectedAlertId);
  const alert = useAlertStore((state) => state.alertDetail);
  const loading = useAlertStore((state) => state.detailLoading);
  const error = useAlertStore((state) => state.detailError);
  const tab = useAlertStore((state) => state.drawerTab);
  const notes = useAlertStore((state) => state.drawerNotes);

  const assignees = useAlertStore((state) => state.assignees);
  const assigneesLoading = useAlertStore((state) => state.assigneesLoading);
  const assigneesLoaded = useAlertStore((state) => state.assigneesLoaded);
  const assigneesError = useAlertStore((state) => state.assigneesError);

  const auditEvents = useAlertStore((state) => state.auditEvents);
  const auditTotal = useAlertStore((state) => state.auditTotal);
  const auditPage = useAlertStore((state) => state.auditPage);
  const auditPageSize = useAlertStore((state) => state.auditPageSize);
  const auditLoading = useAlertStore((state) => state.auditLoading);
  const auditError = useAlertStore((state) => state.auditError);
  const setAuditPage = useAlertStore((state) => state.setAuditPage);

  const mutationPending = useAlertStore((state) => state.mutationPending);
  const mutationError = useAlertStore((state) => state.mutationError);
  const mutationSuccess = useAlertStore((state) => state.mutationSuccess);

  const loadAlertDetail = useAlertStore((state) => state.loadAlertDetail);
  const clearAlertDetail = useAlertStore((state) => state.clearAlertDetail);
  const closeDetailDrawer = useAlertStore((state) => state.closeDetailDrawer);
  const setDrawerTab = useAlertStore((state) => state.setDrawerTab);
  const setDrawerNotes = useAlertStore((state) => state.setDrawerNotes);
  const loadAssignees = useAlertStore((state) => state.loadAssignees);
  const loadAlertAudit = useAlertStore((state) => state.loadAlertAudit);
  const assignAlert = useAlertStore((state) => state.assignAlert);
  const unassignAlert = useAlertStore((state) => state.unassignAlert);
  const updateAlertLifecycle = useAlertStore(
    (state) => state.updateAlertLifecycle
  );
  const saveNotes = useAlertStore((state) => state.saveNotes);
  const clearMutationFeedback = useAlertStore(
    (state) => state.clearMutationFeedback
  );

  const [assigneeChoice, setAssigneeChoice] = useState("");

  useEffect(() => {
    if (!selectedAlertId) {
      clearAlertDetail();
      return;
    }
    void loadAlertDetail(selectedAlertId);
    void loadAlertAudit(selectedAlertId);
  }, [selectedAlertId, loadAlertDetail, loadAlertAudit, clearAlertDetail]);

  useEffect(() => {
    if (!selectedAlertId) return;
    // `assigneesLoaded` (not the list length) guards the request: a tenant
    // without assignable colleagues would otherwise retrigger the fetch
    // forever.
    if (!assigneesLoaded && !assigneesLoading) {
      void loadAssignees();
    }
  }, [selectedAlertId, assigneesLoaded, assigneesLoading, loadAssignees]);

  useEffect(() => {
    setAssigneeChoice(alert?.assigned_to ?? "");
  }, [alert?.assigned_to]);

  if (!selectedAlertId) return null;

  const enrichmentSummary = alert?.enrichment_summary ?? null;
  const hasEnrichment =
    Boolean(enrichmentSummary) && Object.keys(enrichmentSummary ?? {}).length > 0;

  /**
   * The drawer only ever renders a detail that belongs to the alert that is
   * currently selected. A detail object left over from another alert -- or
   * from another principal -- is not rendered at all, and an error state
   * replaces it instead of being shown next to stale content.
   */
  const detailMatchesSelection = Boolean(
    alert && selectedAlertId && alert.id === selectedAlertId
  );
  const showDetail = detailMatchesSelection && !error;

  const auditPageCount = Math.max(1, Math.ceil(auditTotal / auditPageSize));
  const auditFirst = auditEvents.length > 0 ? (auditPage - 1) * auditPageSize + 1 : 0;
  const auditLast = auditFirst + auditEvents.length - 1;

  const handleAssign = async () => {
    if (!assigneeChoice) return;
    await assignAlert(assigneeChoice);
  };

  return (
    <div className="fixed inset-0 z-50 flex justify-end">
      <div
        className="absolute inset-0"
        style={{ background: "rgba(4, 6, 9, 0.72)" }}
        onClick={closeDetailDrawer}
      />
      <aside
        className="relative h-full w-full max-w-[520px] overflow-hidden"
        style={{
          background: "var(--bg-1)",
          borderLeft: "1px solid var(--bd-2)",
        }}
        data-testid="alert-drawer"
      >
        <div className="dp-hdr">
          <div className="dp-top">
            <div className="dp-title" data-testid="drawer-title">
              {showDetail && alert ? alert.title : "Alert detail"}
            </div>
            <button
              type="button"
              className="dp-close"
              aria-label="Close detail"
              data-testid="drawer-close"
              onClick={closeDetailDrawer}
            >
              <i className="ti ti-x" />
            </button>
          </div>
          <div className="dp-meta">
            {showDetail && alert && (
              <>
                <span className={`sev-pill ${alert.severity.toUpperCase()}`}>
                  {alert.severity}
                </span>
                <span className="dp-id mono">{alert.id}</span>
                <span className="state-pill st-ACKNOWLEDGED">
                  {alert.lifecycle_state.replace(/_/g, " ")}
                </span>
              </>
            )}
          </div>
        </div>

        <div className="dp-body">
          {loading && (
            <div className="dp-empty" data-testid="drawer-loading">
              <i className="ti ti-loader-2" />
              <div className="dp-empty-t">Loading alert…</div>
            </div>
          )}
          {error && (
            <div className="dp-empty" data-testid="drawer-error">
              <i className="ti ti-alert-triangle" />
              <div className="dp-empty-t">Could not load the alert</div>
              <div className="dp-empty-s">{error}</div>
              <button
                type="button"
                className="notes-save-btn"
                data-testid="drawer-retry"
                onClick={() => void loadAlertDetail(selectedAlertId)}
              >
                <i className="ti ti-refresh" /> Retry
              </button>
            </div>
          )}

          {showDetail && alert && (
            <>
              <div className="dp-sec">
                <div className="dp-sec-lbl">Overview</div>
                <div className="kv-grid">
                  <div className="kv">
                    <div className="k">Source</div>
                    <div className="v">{alert.source}</div>
                  </div>
                  <div className="kv">
                    <div className="k">Status</div>
                    <div className="v">{alert.status}</div>
                  </div>
                  <div className="kv">
                    <div className="k">Detected</div>
                    <div className="v mono">
                      {formatTimestamp(alert.detected_at)}
                    </div>
                  </div>
                  <div className="kv">
                    <div className="k">Occurrences</div>
                    <div className="v mono">{alert.duplicate_count}</div>
                  </div>
                  <div className="kv">
                    <div className="k">Closed at</div>
                    <div className="v mono">
                      {alert.closed_at ? formatTimestamp(alert.closed_at) : "—"}
                    </div>
                  </div>
                  <div className="kv">
                    <div className="k">Fingerprint</div>
                    <div className="v mono">{alert.fingerprint}</div>
                  </div>
                </div>
                {alert.description && (
                  <div
                    style={{
                      marginTop: "10px",
                      fontSize: "11px",
                      color: "var(--t-2)",
                      lineHeight: 1.5,
                    }}
                  >
                    {alert.description}
                  </div>
                )}
              </div>

              <div className="dp-sec">
                <div className="dp-sec-lbl">Assignment</div>
                <div className="kv-grid">
                  <div className="kv">
                    <div className="k">Assignee</div>
                    <div className="v" data-testid="current-assignee">
                      {alert.assigned_to_email ??
                        (alert.assigned_to ? "Unknown assignee" : "Unassigned")}
                    </div>
                  </div>
                  <div className="kv">
                    <div className="k">Assigned at</div>
                    <div className="v mono">
                      {alert.assigned_at
                        ? formatTimestamp(alert.assigned_at)
                        : "—"}
                    </div>
                  </div>
                </div>
                {canMutate ? (
                  <div style={{ marginTop: "10px" }}>
                    <select
                      data-testid="assignee-select"
                      aria-label="Select assignee"
                      value={assigneeChoice}
                      onChange={(event) => setAssigneeChoice(event.target.value)}
                      style={{
                        width: "100%",
                        background: "var(--bg-2)",
                        color: "var(--t-1)",
                        border: "1px solid var(--bd-2)",
                        borderRadius: "6px",
                        padding: "6px 8px",
                        fontSize: "11px",
                      }}
                    >
                      <option value="">— select assignee —</option>
                      {assignees.map((assignee) => (
                        <option key={assignee.id} value={assignee.id}>
                          {assignee.email} ({assignee.role})
                        </option>
                      ))}
                    </select>
                    <div
                      style={{
                        display: "flex",
                        gap: "8px",
                        marginTop: "8px",
                        alignItems: "center",
                      }}
                    >
                      <button
                        type="button"
                        className="notes-save-btn"
                        data-testid="assign-button"
                        disabled={mutationPending || !assigneeChoice}
                        onClick={() => void handleAssign()}
                      >
                        <i className="ti ti-user-plus" /> Assign
                      </button>
                      <button
                        type="button"
                        className="notes-save-btn"
                        data-testid="unassign-button"
                        disabled={mutationPending || !alert.assigned_to}
                        onClick={() => void unassignAlert()}
                      >
                        <i className="ti ti-user-off" /> Unassign
                      </button>
                      {assigneesLoading && (
                        <span className="dp-empty-s" data-testid="assignees-loading">
                          Loading assignees…
                        </span>
                      )}
                      {assigneesError && (
                        <>
                          <span className="dp-empty-s" data-testid="assignees-error">
                            {assigneesError}
                          </span>
                          <button
                            type="button"
                            className="notes-save-btn"
                            data-testid="assignees-retry"
                            disabled={assigneesLoading}
                            onClick={() => void loadAssignees()}
                          >
                            <i className="ti ti-refresh" /> Retry
                          </button>
                        </>
                      )}
                    </div>
                  </div>
                ) : (
                  <div className="dp-empty-s" data-testid="readonly-notice">
                    Read-only access — assignment is disabled.
                  </div>
                )}
              </div>

              <div className="dp-sec">
                <div className="dp-sec-lbl">Lifecycle</div>
                <div className="filter-chips">
                  {LIFECYCLE_STATES.map((state) => (
                    <button
                      key={state}
                      type="button"
                      data-testid={`lifecycle-${state}`}
                      className={`chip ${alert.lifecycle_state === state ? "active" : ""}`}
                      disabled={!canMutate || mutationPending}
                      onClick={() => void updateAlertLifecycle(state)}
                    >
                      {state.replace(/_/g, " ")}
                    </button>
                  ))}
                </div>
                {!canMutate && (
                  <div className="dp-empty-s" data-testid="readonly-lifecycle">
                    Read-only access — lifecycle changes are disabled.
                  </div>
                )}
              </div>

              <div className="dp-sec">
                <div className="dp-sec-lbl">Analyst Notes</div>
                <textarea
                  className="notes-ta"
                  data-testid="notes-input"
                  placeholder="Add investigation notes, hypothesis, findings…"
                  value={notes}
                  disabled={!canMutate}
                  onChange={(event) => setDrawerNotes(event.target.value)}
                />
                <div className="notes-save">
                  <button
                    type="button"
                    className="notes-save-btn"
                    data-testid="save-notes"
                    disabled={!canMutate || mutationPending}
                    onClick={() => void saveNotes(notes)}
                  >
                    <i className="ti ti-device-floppy" /> Save Note
                  </button>
                </div>
              </div>

              <div className="dp-sec">
                <div className="dp-sec-lbl">Indicators of Compromise</div>
                {alert.iocs && alert.iocs.length > 0 ? (
                  <table className="ioc-tbl">
                    <tbody>
                      {alert.iocs.map((ioc) => (
                        <tr key={ioc.id}>
                          <td className="ioc-type">{ioc.ioc_type}</td>
                          <td className="ioc-val">{ioc.ioc_value}</td>
                          <td className="ioc-conf">{ioc.confidence}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                ) : (
                  <div className="dp-empty-s">No indicators recorded.</div>
                )}
              </div>

              <div className="dp-sec">
                <div className="dp-sec-lbl">Enrichment</div>
                {hasEnrichment ? (
                  <pre
                    className="mono"
                    style={{
                      whiteSpace: "pre-wrap",
                      fontSize: "10px",
                      color: "var(--t-2)",
                    }}
                  >
                    {JSON.stringify(enrichmentSummary, null, 2)}
                  </pre>
                ) : (
                  <div className="dp-empty-s" data-testid="no-enrichment">
                    No enrichment data available.
                  </div>
                )}
              </div>

              <div className="dp-sec">
                <div className="flex gap-3 border-b border-[var(--bd-2)] pb-3">
                  {(["normalized", "raw", "audit"] as const).map((entry) => (
                    <button
                      key={entry}
                      type="button"
                      data-testid={`drawer-tab-${entry}`}
                      className={`dp-sec-lbl ${tab === entry ? "active" : ""}`}
                      onClick={() => setDrawerTab(entry)}
                    >
                      {entry}
                    </button>
                  ))}
                </div>

                {tab === "audit" ? (
                  <div className="tl-list" data-testid="audit-timeline">
                    {auditLoading && (
                      <div className="dp-empty-s">Loading audit history…</div>
                    )}
                    {auditError && (
                      <div className="dp-empty-s" data-testid="audit-error">
                        {auditError}
                      </div>
                    )}
                    {!auditLoading && !auditError && auditEvents.length === 0 && (
                      <div className="dp-empty-s" data-testid="audit-empty">
                        No workflow events recorded yet.
                      </div>
                    )}
                    {auditEvents.map((event) => (
                      <div className="tl-row" key={event.id}>
                        <div className="tl-time mono">
                          {formatTimestamp(event.created_at)}
                        </div>
                        <div className="tl-dot active" />
                        <div className="tl-text">
                          <strong>{AUDIT_LABELS[event.action] ?? event.action}</strong>
                          <div className="dp-empty-s">
                            {describeEvent(event)}
                            {event.actor_email ? ` — ${event.actor_email}` : ""}
                          </div>
                        </div>
                      </div>
                    ))}
                    {!auditLoading && !auditError && auditTotal > 0 && (
                      <div
                        className="dp-empty-s"
                        data-testid="audit-range"
                      >
                        Showing {auditFirst}–{auditLast} of {auditTotal} recorded
                        events (page {auditPage} of {auditPageCount})
                      </div>
                    )}
                    {!auditLoading && !auditError && auditTotal > auditPageSize && (
                      <div
                        style={{ display: "flex", gap: "8px", marginTop: "6px" }}
                      >
                        <button
                          type="button"
                          className="pg-b"
                          data-testid="audit-prev"
                          disabled={auditPage <= 1}
                          onClick={() => setAuditPage(auditPage - 1)}
                        >
                          <i className="ti ti-chevron-left" /> Newer
                        </button>
                        <button
                          type="button"
                          className="pg-b"
                          data-testid="audit-next"
                          disabled={auditPage >= auditPageCount}
                          onClick={() => setAuditPage(auditPage + 1)}
                        >
                          Older <i className="ti ti-chevron-right" />
                        </button>
                      </div>
                    )}
                  </div>
                ) : (
                  <pre
                    className="mono"
                    style={{
                      whiteSpace: "pre-wrap",
                      fontSize: "10px",
                      color: "var(--t-2)",
                    }}
                  >
                    {JSON.stringify(
                      tab === "normalized"
                        ? alert.normalized_payload
                        : alert.raw_payload ?? {},
                      null,
                      2,
                    )}
                  </pre>
                )}
              </div>
            </>
          )}

          {mutationSuccess && (
            <div className="dp-empty-s" data-testid="mutation-success">
              {mutationSuccess}
            </div>
          )}
          {mutationError && (
            <div className="dp-empty-s" data-testid="mutation-error">
              {mutationError}
            </div>
          )}
          {mutationSuccess || mutationError ? (
            <button
              type="button"
              className="notes-save-btn"
              data-testid="dismiss-feedback"
              onClick={clearMutationFeedback}
            >
              Dismiss
            </button>
          ) : null}
        </div>
      </aside>
    </div>
  );
}
