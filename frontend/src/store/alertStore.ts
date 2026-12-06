import { create } from "zustand";

import {
  fetchAlert,
  fetchAlertAssignees,
  fetchAlertAudit,
  fetchAlertEnrichment,
  fetchAlerts,
  updateAlertWorkflow,
} from "../api/alerts";
import type { AlertWorkflowUpdate } from "../api/alerts";
import type {
  AlertDetail,
  AlertSummary,
  Assignee,
  AuditEvent,
  EnrichmentResult,
} from "../types/alert";

import {
  getPrincipalGeneration,
  registerTenantScopedReset,
} from "./tenantScope";
import type { Severity } from "./types";

export type FeedStatus = "NOMINAL" | "WARNING" | "CRITICAL";
export type ActiveRail = "ALL_STATIONS" | "CRITICAL_ONLY" | "NOMINAL_ONLY";

export interface FeedItem {
  id: string;
  type: string;
  origin: string;
  message: string;
  delta: string;
  status: FeedStatus;
  timestamp: string;
}

export interface ActiveFilters {
  sevFilter: "ALL" | Severity;
  stateFilter: string;
  searchQuery: string;
  activeRail: ActiveRail;
}

export interface AlertStoreState {
  alerts: AlertSummary[];

  selectedAlertId: string | null;
  selectedEntity: FeedItem | null;
  selectedRows: Set<string>;

  sevFilter: "ALL" | Severity;
  stateFilter: string;
  searchQuery: string;
  activeRail: ActiveRail;

  sortKey: "severity" | "id" | "entity" | "detected";
  sortDir: 1 | -1;

  alertDetail: AlertDetail | null;
  alertDetailEnrichment: EnrichmentResult[];
  detailLoading: boolean;
  detailError: string | null;
  drawerTab: "normalized" | "raw" | "audit";
  drawerNotes: string;
  copilotOpen: boolean;
  setCopilotOpen: (open: boolean) => void;

  // --- analyst queue (server-paginated, server-filtered) ------------------
  queueItems: AlertSummary[];
  queueTotal: number;
  queuePage: number;
  queuePageSize: number;
  queueSeverity: string;
  queueLifecycle: string;
  queueLoading: boolean;
  queueError: string | null;

  // --- assignment --------------------------------------------------------
  assignees: Assignee[];
  assigneesLoading: boolean;
  assigneesLoaded: boolean;
  assigneesError: string | null;

  // --- audit history -----------------------------------------------------
  auditEvents: AuditEvent[];
  auditTotal: number;
  auditPage: number;
  auditPageSize: number;
  auditLoading: boolean;
  auditError: string | null;

  // --- mutation feedback -------------------------------------------------
  mutationPending: boolean;
  mutationError: string | null;
  mutationSuccess: string | null;

  /**
   * The principal generation the current state belongs to.
   *
   * It changes whenever the authenticated principal changes. Views that
   * load principal-scoped data can watch it to reload when the identity
   * changed -- the queue, for example, is empty after a principal change
   * and has to be fetched again for the new principal.
   */
  principalGeneration: number;

  setAlerts: (alerts: AlertSummary[]) => void;
  addAlert: (alert: AlertSummary, maxQueueSize?: number) => void;
  addAlertsBatch: (alerts: AlertSummary[], maxQueueSize?: number) => void;
  clearAlerts: () => void;

  setSelectedAlertId: (id: string | null) => void;
  setSelectedEntity: (entity: FeedItem | null) => void;
  clearSelectedEntity: () => void;
  toggleSelectedRow: (id: string) => void;
  setSelectedRows: (rows: Set<string>) => void;
  clearSelectedRows: () => void;

  setSevFilter: (filter: "ALL" | Severity) => void;
  setStateFilter: (filter: string) => void;
  setSearchQuery: (query: string) => void;
  setActiveRail: (rail: ActiveRail) => void;
  setActiveFilters: (filters: Partial<ActiveFilters>) => void;
  resetFilters: () => void;

  setSortKey: (key: "severity" | "id" | "entity" | "detected") => void;
  setSortDir: (dir: 1 | -1) => void;

  setDrawerTab: (tab: "normalized" | "raw" | "audit") => void;
  setDrawerNotes: (notes: string) => void;
  loadAlertDetail: (id: string) => Promise<void>;
  clearAlertDetail: () => void;
  updateAlertLifecycle: (state: string) => Promise<void>;
  saveDrawerNotes: () => Promise<void>;
  closeDetailDrawer: () => void;

  loadAlertQueue: () => Promise<void>;
  setQueuePage: (page: number) => void;
  setQueueSeverity: (severity: string) => void;
  setQueueLifecycle: (lifecycle: string) => void;

  loadAssignees: () => Promise<void>;
  loadAlertAudit: (alertId: string, page?: number) => Promise<void>;
  setAuditPage: (page: number) => void;

  assignAlert: (assigneeId: string) => Promise<boolean>;
  unassignAlert: () => Promise<boolean>;
  saveNotes: (notes: string) => Promise<boolean>;
  clearMutationFeedback: () => void;

  /**
   * Shared mutation path for the workflow PATCH. Keeps the drawer in sync
   * with the server response, refreshes the affected queue row and only
   * reports success once the API confirmed the change.
   */
  applyWorkflowUpdate: (
    body: AlertWorkflowUpdate,
    successMessage: string
  ) => Promise<boolean>;
}

const DEFAULT_FILTERS: ActiveFilters = {
  sevFilter: "ALL",
  stateFilter: "",
  searchQuery: "",
  activeRail: "ALL_STATIONS",
};

/** How many audit events one audit page holds. */
const AUDIT_PAGE_SIZE = 50;

export const selectActiveFilters = (state: AlertStoreState): ActiveFilters => ({
  sevFilter: state.sevFilter,
  stateFilter: state.stateFilter,
  searchQuery: state.searchQuery,
  activeRail: state.activeRail,
});

/**
 * Request counters.
 *
 * Two independent guards protect the store:
 *
 * 1. a per-resource counter, so a superseded request for the *same*
 *    resource (a second detail request for another alert) is discarded;
 * 2. the **principal generation** (see ``store/tenantScope``), so a
 *    response that belongs to a principal that no longer exists -- the
 *    previous tenant, the previous user, an unauthenticated session --
 *    can never repopulate the store, even when it resolves long after
 *    the identity change.
 */
let queueRequestSeq = 0;
let detailRequestSeq = 0;
let auditRequestSeq = 0;
let assigneeRequestSeq = 0;
let mutationRequestSeq = 0;

/** The mutation whose "pending" flag is currently owned by the store. */
let activeMutationSeq = 0;

/**
 * Everything in this store that belongs to one authenticated principal.
 *
 * It is dropped as a whole when the principal changes: the alert list and
 * the websocket cache, the selection, the detail with its raw/normalized
 * payloads, the analyst notes, the enrichment, the audit events and their
 * pagination, the assignee list with its loading flags, the queue rows,
 * counts, filters and pagination, and the mutation feedback.
 */
const TENANT_SCOPED_DEFAULTS: Partial<AlertStoreState> = {
  alerts: [],
  selectedAlertId: null,
  selectedEntity: null,
  sevFilter: DEFAULT_FILTERS.sevFilter,
  stateFilter: DEFAULT_FILTERS.stateFilter,
  searchQuery: DEFAULT_FILTERS.searchQuery,
  activeRail: DEFAULT_FILTERS.activeRail,
  sortKey: "detected",
  sortDir: -1,
  alertDetail: null,
  alertDetailEnrichment: [],
  detailLoading: false,
  detailError: null,
  drawerTab: "normalized",
  drawerNotes: "",
  copilotOpen: false,
  queueItems: [],
  queueTotal: 0,
  queuePage: 1,
  queuePageSize: 25,
  queueSeverity: "",
  queueLifecycle: "",
  queueLoading: false,
  queueError: null,
  assignees: [],
  assigneesLoading: false,
  assigneesLoaded: false,
  assigneesError: null,
  auditEvents: [],
  auditTotal: 0,
  auditPage: 1,
  auditPageSize: AUDIT_PAGE_SIZE,
  auditLoading: false,
  auditError: null,
  mutationPending: false,
  mutationError: null,
  mutationSuccess: null,
  principalGeneration: getPrincipalGeneration(),
};

export const useAlertStore = create<AlertStoreState>((set, get) => ({
  alerts: [],

  selectedAlertId: null,
  selectedEntity: null,
  selectedRows: new Set(),

  ...DEFAULT_FILTERS,

  sortKey: "detected",
  sortDir: -1,

  alertDetail: null,
  alertDetailEnrichment: [],
  detailLoading: false,
  detailError: null,
  drawerTab: "normalized",
  drawerNotes: "",
  copilotOpen: false,

  queueItems: [],
  queueTotal: 0,
  queuePage: 1,
  queuePageSize: 25,
  queueSeverity: "",
  queueLifecycle: "",
  queueLoading: false,
  queueError: null,

  assignees: [],
  assigneesLoading: false,
  assigneesLoaded: false,
  assigneesError: null,

  auditEvents: [],
  auditTotal: 0,
  auditPage: 1,
  auditPageSize: AUDIT_PAGE_SIZE,
  auditLoading: false,
  auditError: null,

  mutationPending: false,
  mutationError: null,
  mutationSuccess: null,

  principalGeneration: getPrincipalGeneration(),

  setAlerts: (alerts) => set({ alerts }),

  addAlert: (alert, maxQueueSize = 250) =>
    set((state) => {
      const filtered = state.alerts.filter((item) => item.id !== alert.id);
      return {
        alerts: [alert, ...filtered].slice(0, maxQueueSize),
      };
    }),

  addAlertsBatch: (incoming, maxQueueSize = 250) =>
    set((state) => {
      const byId = new Map(state.alerts.map((a) => [a.id, a]));
      for (const alert of incoming) {
        byId.set(alert.id, alert);
      }
      const merged = Array.from(byId.values()).sort((a, b) =>
        b.detected_at.localeCompare(a.detected_at)
      );
      return { alerts: merged.slice(0, maxQueueSize) };
    }),

  clearAlerts: () => set({ alerts: [] }),

  setSelectedAlertId: (id) => set({ selectedAlertId: id }),

  setSelectedEntity: (entity) => set({ selectedEntity: entity }),

  clearSelectedEntity: () => set({ selectedEntity: null }),

  toggleSelectedRow: (id) =>
    set((state) => {
      const newRows = new Set(state.selectedRows);
      if (newRows.has(id)) {
        newRows.delete(id);
      } else {
        newRows.add(id);
      }
      return { selectedRows: newRows };
    }),

  setSelectedRows: (rows) => set({ selectedRows: rows }),

  clearSelectedRows: () => set({ selectedRows: new Set() }),

  setSevFilter: (filter) => set({ sevFilter: filter }),

  setStateFilter: (filter) => set({ stateFilter: filter }),

  setSearchQuery: (query) => set({ searchQuery: query }),

  setActiveRail: (rail) => set({ activeRail: rail }),

  setActiveFilters: (filters) =>
    set((state) => ({
      sevFilter: filters.sevFilter ?? state.sevFilter,
      stateFilter: filters.stateFilter ?? state.stateFilter,
      searchQuery: filters.searchQuery ?? state.searchQuery,
      activeRail: filters.activeRail ?? state.activeRail,
    })),

  resetFilters: () => set({ ...DEFAULT_FILTERS }),

  setSortKey: (key) => set({ sortKey: key }),

  setSortDir: (dir) => set({ sortDir: dir }),

  setDrawerTab: (tab) => set({ drawerTab: tab }),

  setDrawerNotes: (notes) => set({ drawerNotes: notes }),

  setCopilotOpen: (open) => set({ copilotOpen: open }),

  loadAlertDetail: async (id) => {
    const seq = ++detailRequestSeq;
    const generation = getPrincipalGeneration();
    // The previous alert's data is dropped before the request starts: a
    // loading state must never show content that belongs to another alert
    // or to another principal.
    set({
      alertDetail: null,
      alertDetailEnrichment: [],
      drawerNotes: "",
      detailLoading: true,
      detailError: null,
    });
    try {
      const [alert, enrichment] = await Promise.all([
        fetchAlert(id),
        fetchAlertEnrichment(id),
      ]);
      if (seq !== detailRequestSeq) return;
      // The principal changed while the request was in flight.
      if (generation !== getPrincipalGeneration()) return;
      // The selection changed while the request was in flight.
      if (get().selectedAlertId !== id) return;
      // The server answered about a different alert.
      if (alert.id !== id) return;
      set({
        alertDetail: alert,
        alertDetailEnrichment: enrichment,
        drawerNotes: alert.analyst_notes || "",
        detailLoading: false,
        detailError: null,
      });
    } catch (err) {
      if (seq !== detailRequestSeq) return;
      if (generation !== getPrincipalGeneration()) return;
      // A failed load must not leave the previous alert's content on
      // screen: it would be presented as the current, successful result.
      set({
        alertDetail: null,
        alertDetailEnrichment: [],
        drawerNotes: "",
        detailError: err instanceof Error ? err.message : "Error",
        detailLoading: false,
      });
    }
  },

  clearAlertDetail: () =>
    set({
      alertDetail: null,
      alertDetailEnrichment: [],
      detailLoading: false,
      detailError: null,
      drawerTab: "normalized",
      drawerNotes: "",
      auditEvents: [],
      auditTotal: 0,
      auditPage: 1,
      auditError: null,
      copilotOpen: false,
    }),

  loadAlertQueue: async () => {
    const seq = ++queueRequestSeq;
    const generation = getPrincipalGeneration();
    const { queuePage, queuePageSize, queueSeverity, queueLifecycle } = get();
    set({ queueLoading: true, queueError: null });
    try {
      const response = await fetchAlerts({
        page: queuePage,
        page_size: queuePageSize,
        ...(queueSeverity ? { severity: queueSeverity } : {}),
        ...(queueLifecycle ? { lifecycle_state: queueLifecycle } : {}),
      });
      if (seq !== queueRequestSeq) return;
      if (generation !== getPrincipalGeneration()) return;
      set({
        queueItems: response.items,
        queueTotal: response.total,
        queuePage: response.page,
        queuePageSize: response.page_size,
        queueLoading: false,
        queueError: null,
      });
    } catch (err) {
      if (seq !== queueRequestSeq) return;
      if (generation !== getPrincipalGeneration()) return;
      set({
        queueError:
          err instanceof Error ? err.message : "Failed to load alerts",
        queueLoading: false,
      });
    }
  },

  setQueuePage: (page) => {
    const { queueTotal, queuePageSize } = get();
    const maxPage = Math.max(1, Math.ceil(queueTotal / queuePageSize));
    const next = Math.min(Math.max(1, page), maxPage);
    if (next === get().queuePage) return;
    set({ queuePage: next });
    void get().loadAlertQueue();
  },

  setQueueSeverity: (severity) => {
    set({ queueSeverity: severity, queuePage: 1 });
    void get().loadAlertQueue();
  },

  setQueueLifecycle: (lifecycle) => {
    set({ queueLifecycle: lifecycle, queuePage: 1 });
    void get().loadAlertQueue();
  },

  loadAssignees: async () => {
    const seq = ++assigneeRequestSeq;
    const generation = getPrincipalGeneration();
    set({ assigneesLoading: true, assigneesError: null });
    try {
      const response = await fetchAlertAssignees();
      if (seq !== assigneeRequestSeq) return;
      // The assignee list is a cache of *other* principals of the tenant;
      // it must never survive an identity change.
      if (generation !== getPrincipalGeneration()) return;
      set({
        assignees: response.items,
        assigneesLoading: false,
        assigneesLoaded: true,
        assigneesError: null,
      });
    } catch (err) {
      if (seq !== assigneeRequestSeq) return;
      if (generation !== getPrincipalGeneration()) return;
      set({
        assigneesError:
          err instanceof Error ? err.message : "Failed to load assignees",
        assigneesLoading: false,
        // A finished attempt (successful or not) must not retrigger the
        // fetch automatically; the drawer offers an explicit retry.
        assigneesLoaded: true,
      });
    }
  },

  loadAlertAudit: async (alertId, page = 1) => {
    const seq = ++auditRequestSeq;
    const generation = getPrincipalGeneration();
    set({ auditLoading: true, auditError: null });
    try {
      const response = await fetchAlertAudit(alertId, {
        page,
        page_size: AUDIT_PAGE_SIZE,
      });
      if (seq !== auditRequestSeq) return;
      if (generation !== getPrincipalGeneration()) return;
      if (get().selectedAlertId !== alertId) return;
      set({
        auditEvents: response.items,
        auditTotal: response.total,
        auditPage: response.page,
        auditPageSize: response.page_size,
        auditLoading: false,
        auditError: null,
      });
    } catch (err) {
      if (seq !== auditRequestSeq) return;
      if (generation !== getPrincipalGeneration()) return;
      if (get().selectedAlertId !== alertId) return;
      set({
        auditEvents: [],
        auditError:
          err instanceof Error ? err.message : "Failed to load audit history",
        auditLoading: false,
      });
    }
  },

  setAuditPage: (page) => {
    const { auditTotal, auditPageSize, selectedAlertId } = get();
    const maxPage = Math.max(1, Math.ceil(auditTotal / auditPageSize));
    const next = Math.min(Math.max(1, page), maxPage);
    if (next === get().auditPage) return;
    set({ auditPage: next });
    if (!selectedAlertId) return;
    void get().loadAlertAudit(selectedAlertId, next);
  },

  assignAlert: async (assigneeId) => {
    const { selectedAlertId } = get();
    if (!selectedAlertId) return false;
    return await get().applyWorkflowUpdate(
      { assigned_to: assigneeId },
      "Alert assigned"
    );
  },

  unassignAlert: async () => {
    const { selectedAlertId } = get();
    if (!selectedAlertId) return false;
    return await get().applyWorkflowUpdate(
      { assigned_to: null },
      "Alert unassigned"
    );
  },

  updateAlertLifecycle: async (lifecycleState) => {
    await get().applyWorkflowUpdate(
      { lifecycle_state: lifecycleState },
      `Lifecycle set to ${lifecycleState.replace(/_/g, " ")}`
    );
  },

  saveDrawerNotes: async () => {
    await get().saveNotes(get().drawerNotes);
  },

  saveNotes: async (notes) => {
    return await get().applyWorkflowUpdate(
      { analyst_notes: notes },
      "Analyst notes saved"
    );
  },

  clearMutationFeedback: () =>
    set({ mutationError: null, mutationSuccess: null }),

  closeDetailDrawer: () => {
    get().clearAlertDetail();
    set({ selectedAlertId: null });
  },

  /**
   * Shared mutation path: performs the PATCH, keeps the drawer in sync with
   * the server response, refreshes the queue row and only reports success
   * once the API has confirmed the change.
   *
   * A response that arrives after the principal or the selection changed is
   * ignored completely. The server may well have applied the mutation under
   * the identity that submitted it -- that is correct and is audited as
   * such -- but the *current* principal's UI must not be rewritten by a
   * response that belongs to somebody else, and no success message may be
   * shown for it.
   */
  applyWorkflowUpdate: async (
    body: AlertWorkflowUpdate,
    successMessage: string
  ) => {
    const { selectedAlertId } = get();
    if (!selectedAlertId) return false;
    if (get().mutationPending) return false;

    const alertId = selectedAlertId;
    const seq = ++mutationRequestSeq;
    activeMutationSeq = seq;
    const generation = getPrincipalGeneration();

    const isStale = () =>
      seq !== mutationRequestSeq ||
      generation !== getPrincipalGeneration() ||
      get().selectedAlertId !== alertId;

    set({ mutationPending: true, mutationError: null, mutationSuccess: null });
    try {
      const updated = await updateAlertWorkflow(alertId, body);
      if (isStale()) {
        // Release the pending flag, but only if no newer mutation owns it.
        if (activeMutationSeq === seq) {
          activeMutationSeq = 0;
          set({ mutationPending: false });
        }
        return false;
      }
      set({
        alertDetail: updated,
        drawerNotes:
          body.analyst_notes !== undefined
            ? body.analyst_notes || ""
            : updated.analyst_notes || "",
        mutationPending: false,
        mutationError: null,
        mutationSuccess: successMessage,
      });
      // The queue row must show the new state, not the pre-mutation one.
      await get().loadAlertQueue();
      // The audit trail changed with the alert.
      void get().loadAlertAudit(alertId);
      return true;
    } catch (err) {
      if (isStale()) {
        if (activeMutationSeq === seq) {
          activeMutationSeq = 0;
          set({ mutationPending: false });
        }
        return false;
      }
      set({
        mutationPending: false,
        mutationSuccess: null,
        mutationError:
          err instanceof Error ? err.message : "Workflow update failed",
      });
      return false;
    }
  },
}));

/**
 * Principal transition handler.
 *
 * Registered with the principal registry, so the authentication layer can
 * announce an identity change without knowing that this store exists.
 * Everything tenant-scoped is dropped and every in-flight request is
 * invalidated in one synchronous step, *before* the new principal can
 * render.
 */
registerTenantScopedReset(() => {
  // Invalidate every in-flight request: their responses belong to a
  // principal that no longer exists.
  queueRequestSeq += 1;
  detailRequestSeq += 1;
  auditRequestSeq += 1;
  assigneeRequestSeq += 1;
  mutationRequestSeq += 1;
  activeMutationSeq = 0;

  useAlertStore.setState(() => ({
    ...TENANT_SCOPED_DEFAULTS,
    selectedRows: new Set<string>(),
    principalGeneration: getPrincipalGeneration(),
  }));
});
