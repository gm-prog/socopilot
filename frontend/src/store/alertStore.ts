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
  auditLoading: boolean;
  auditError: string | null;

  // --- mutation feedback -------------------------------------------------
  mutationPending: boolean;
  mutationError: string | null;
  mutationSuccess: string | null;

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
  loadAlertAudit: (alertId: string) => Promise<void>;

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

export const selectActiveFilters = (state: AlertStoreState): ActiveFilters => ({
  sevFilter: state.sevFilter,
  stateFilter: state.stateFilter,
  searchQuery: state.searchQuery,
  activeRail: state.activeRail,
});

/**
 * Monotonic request counters. A response that belongs to a superseded
 * request is discarded instead of overwriting fresher state.
 */
let queueRequestSeq = 0;
let detailRequestSeq = 0;
let auditRequestSeq = 0;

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
  auditLoading: false,
  auditError: null,

  mutationPending: false,
  mutationError: null,
  mutationSuccess: null,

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
    const current = get().alertDetail;
    if (!current || current.id !== id) {
      // Never show the previous alert's data while another one loads.
      set({ alertDetail: null, detailLoading: true, detailError: null });
    } else {
      set({ detailLoading: true, detailError: null });
    }
    try {
      const [alert, enrichment] = await Promise.all([
        fetchAlert(id),
        fetchAlertEnrichment(id),
      ]);
      if (seq !== detailRequestSeq) return;
      set({
        alertDetail: alert,
        alertDetailEnrichment: enrichment,
        drawerNotes: alert.analyst_notes || "",
        detailLoading: false,
      });
    } catch (err) {
      if (seq !== detailRequestSeq) return;
      set({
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
      auditError: null,
      copilotOpen: false,
    }),

  loadAlertQueue: async () => {
    const seq = ++queueRequestSeq;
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
    set({ assigneesLoading: true, assigneesError: null });
    try {
      const response = await fetchAlertAssignees();
      set({
        assignees: response.items,
        assigneesLoading: false,
        assigneesLoaded: true,
        assigneesError: null,
      });
    } catch (err) {
      set({
        assigneesError:
          err instanceof Error ? err.message : "Failed to load assignees",
        assigneesLoading: false,
        assigneesLoaded: true,
      });
    }
  },

  loadAlertAudit: async (alertId) => {
    const seq = ++auditRequestSeq;
    set({ auditLoading: true, auditError: null });
    try {
      const response = await fetchAlertAudit(alertId, { page_size: 100 });
      if (seq !== auditRequestSeq) return;
      set({
        auditEvents: response.items,
        auditTotal: response.total,
        auditLoading: false,
        auditError: null,
      });
    } catch (err) {
      if (seq !== auditRequestSeq) return;
      set({
        auditError:
          err instanceof Error ? err.message : "Failed to load audit history",
        auditLoading: false,
      });
    }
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
   */
  applyWorkflowUpdate: async (
    body: AlertWorkflowUpdate,
    successMessage: string
  ) => {
    const { selectedAlertId } = get();
    if (!selectedAlertId) return false;
    if (get().mutationPending) return false;

    set({ mutationPending: true, mutationError: null, mutationSuccess: null });
    try {
      const updated = await updateAlertWorkflow(selectedAlertId, body);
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
      void get().loadAlertAudit(selectedAlertId);
      return true;
    } catch (err) {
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
