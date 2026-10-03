import { create } from 'zustand';

interface UIStore {
  copilotOpen: boolean;
  /** Alert the Copilot should answer about, if one is selected. */
  copilotAlertId: string | null;
  setCopilotOpen: (open: boolean) => void;
  setCopilotAlertId: (alertId: string | null) => void;
}

export const useUIStore = create<UIStore>((set) => ({
  copilotOpen: false,
  copilotAlertId: null,
  setCopilotOpen: (open) => set({ copilotOpen: open }),
  setCopilotAlertId: (alertId) => set({ copilotAlertId: alertId }),
}));
