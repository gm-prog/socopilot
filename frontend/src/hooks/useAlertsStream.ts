import { useEffect, useMemo, useSyncExternalStore } from "react";

import { useAuth } from "../context/AuthContext";
import { fetchAlerts } from "../api/alerts";
import { websocketUrl } from "../config/api";
import { WebSocketManager } from "../lib/websocketManager";
import { AlertIngestBuffer } from "../lib/alertIngestBuffer";
import { parseWebSocketAlertFrame } from "../lib/validation/parseWebSocketAlert";

import { useAlertStore } from "../store/alertStore";
import { getPrincipalGeneration } from "../store/tenantScope";
import type { AlertSummary } from "../types/alert";

interface UseAlertsStreamOptions {
  maxQueueSize?: number;
  enabled?: boolean;
  /** Batch flush interval in ms (default 200) */
  flushIntervalMs?: number;
}

interface StreamState {
  isConnected: boolean;
  error: string | null;
  isLoading: boolean;
  reconnectAttempts: number;
  activeSocketCount: number;
}

interface StreamConsumerConfig {
  enabled: boolean;
  maxQueueSize: number;
  flushIntervalMs: number;
  token: string | null;
  isAuthenticated: boolean;
  refreshSession: () => Promise<boolean>;
  logout: () => Promise<void> | void;
  setAlerts: (alerts: AlertSummary[]) => void;
  addAlertsBatch: (batch: AlertSummary[], queueCap: number) => void;
}

type StreamListener = () => void;

/**
 * One in-flight historical-alert request.
 *
 * The record carries the principal generation the request belongs to, a
 * unique identity of the request itself and the request:
 *
 * * the **generation** decides who may join the request.  A caller for the
 *   same principal joins it -- several hook consumers, a re-render or an
 *   explicit `refetch()` must not send the same history twice.  A caller
 *   for a different principal does *not* join it: the new principal has to
 *   load its own history instead of waiting for the request of the
 *   principal it replaced.
 * * the **token** decides who may release the slot.  A request of an older
 *   principal may settle after a newer request has taken the slot over,
 *   and it must not release the slot of that newer request.
 */
interface AlertFetchFlight {
  /** The principal generation this request belongs to. */
  principalGeneration: number;
  /** The unique identity of this request. */
  token: symbol;
  /** The request itself. */
  promise: Promise<void>;
}

class AlertsStreamController {
  private listeners = new Set<StreamListener>();
  private state: StreamState = {
    isConnected: false,
    error: null,
    isLoading: true,
    reconnectAttempts: 0,
    activeSocketCount: 0,
  };

  private manager: WebSocketManager | null = null;
  private buffer: AlertIngestBuffer | null = null;
  private currentConfig: StreamConsumerConfig | null = null;
  private activeConsumers = new Map<number, StreamConsumerConfig>();
  private nextConsumerId = 0;
  private fetchInFlight: AlertFetchFlight | null = null;

  subscribe(listener: StreamListener) {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  }

  getSnapshot() {
    return this.state;
  }

  registerConsumer(config: StreamConsumerConfig) {
    const consumerId = this.nextConsumerId + 1;
    this.nextConsumerId = consumerId;
    this.activeConsumers.set(consumerId, config);
    this.sync();

    return () => {
      this.activeConsumers.delete(consumerId);
      this.sync();
    };
  }

  refreshHistoricalAlerts() {
    void this.fetchHistoricalAlerts();
  }

  private sync() {
    const config = this.getEffectiveConfig();

    if (!config || !config.enabled || !config.isAuthenticated || !config.token) {
      this.teardown();
      return;
    }

    if (this.currentConfig && this.isSameConfig(this.currentConfig, config)) {
      this.fetchHistoricalAlerts();
      return;
    }

    this.teardown();
    this.currentConfig = config;
    this.startStream(config);
    void this.fetchHistoricalAlerts();
  }

  private getEffectiveConfig() {
    const consumers = Array.from(this.activeConsumers.values());
    if (consumers.length === 0) {
      return null;
    }

    return (
      consumers.find(
        (consumer) => consumer.enabled && consumer.isAuthenticated && Boolean(consumer.token)
      ) ?? consumers[consumers.length - 1] ?? null
    );
  }

  private isSameConfig(a: StreamConsumerConfig, b: StreamConsumerConfig) {
    return (
      a.enabled === b.enabled &&
      a.maxQueueSize === b.maxQueueSize &&
      a.flushIntervalMs === b.flushIntervalMs &&
      a.token === b.token &&
      a.isAuthenticated === b.isAuthenticated
    );
  }

  private async fetchHistoricalAlerts() {
    const config = this.currentConfig ?? this.getEffectiveConfig();
    if (!config || !config.isAuthenticated || !config.token) {
      return;
    }

    // The principal this request belongs to. If the identity changes while
    // the request is in flight, its response must not repopulate the alert
    // cache of the new principal.
    const generation = getPrincipalGeneration();

    const running = this.fetchInFlight;
    if (running) {
      if (running.principalGeneration === generation) {
        // The same principal: share the request that is already running.
        return running.promise;
      }

      // A different principal: it loads its own history instead of
      // waiting for the request of the principal it replaced. The old
      // request keeps running -- it is not cancelled -- but its result
      // stays unusable (the generation checks below) and its finalization
      // may not release the slot of the new request.
    }

    this.updateState({ isLoading: true, error: null });

    const flight = this.startHistoricalFlight(generation, config);
    return flight.promise;
  }

  /**
   * Start the historical-alert request of one principal and install it as
   * the current flight.
   *
   * The body of the request runs in a microtask, so the flight record is
   * installed *before* the request can settle.  The finalization below
   * therefore always compares the identity of a request against a slot
   * that already holds a record -- a request that fails immediately cannot
   * release a slot that does not belong to it.
   */
  private startHistoricalFlight(
    generation: number,
    config: StreamConsumerConfig,
  ): AlertFetchFlight {
    const token = Symbol("historical-alert-fetch");

    const promise = Promise.resolve().then(async () => {
      try {
        const response = await fetchAlerts({
          page_size: config.maxQueueSize,
        });

        if (generation !== getPrincipalGeneration()) {
          // The principal changed: the response belongs to somebody else.
          return;
        }
        config.setAlerts(response.items);
        this.updateState({ error: null, isLoading: false });
      } catch (err: unknown) {
        if (generation !== getPrincipalGeneration()) {
          return;
        }
        const message =
          err instanceof Error ? err.message : "Initial alert fetch failed";
        config.setAlerts([]);
        this.updateState({
          error: `Initial alert fetch failed: ${message}`,
          isLoading: false,
        });
      } finally {
        // Only the request that owns the slot may release it. A request of
        // a superseded principal settles after the request of the current
        // principal has taken the slot over, and it must not erase it.
        if (this.fetchInFlight?.token === token) {
          this.fetchInFlight = null;
        }
      }
    });

    const flight: AlertFetchFlight = {
      principalGeneration: generation,
      token,
      promise,
    };
    this.fetchInFlight = flight;

    return flight;
  }

  private startStream(config: StreamConsumerConfig) {
    // The principal this stream belongs to. Frames that arrive after an
    // identity change are dropped instead of being flushed into the alert
    // cache of the new principal -- `dispose()` flushes whatever is still
    // buffered, and that flush happens *after* the logout.
    const generation = getPrincipalGeneration();
    const buffer = new AlertIngestBuffer({
      flushIntervalMs: config.flushIntervalMs,
      maxQueueSize: config.maxQueueSize,
      onFlush: (batch, queueCap) => {
        if (generation !== getPrincipalGeneration()) {
          return;
        }
        config.addAlertsBatch(batch, queueCap);
      },
    });
    buffer.start();
    this.buffer = buffer;

    const manager = new WebSocketManager({
      // The token travels ONLY as the "access_token" WebSocket subprotocol
      // (see createWebSocket protocols below) - never as a URL query
      // parameter, which reverse-proxy access logs would record.
      getUrl: () => websocketUrl("/ws/alerts"),
      getToken: () => config.token,
      createWebSocket: (url, protocols) => new WebSocket(url, protocols),
      onOpen: () => {
        this.updateState({
          isConnected: true,
          error: null,
          reconnectAttempts: 0,
          activeSocketCount: 1,
        });
      },
      onMessage: (event) => {
        const incomingData = parseWebSocketAlertFrame(event.data);
        if (!incomingData) {
          return;
        }
        buffer.enqueue(incomingData);
      },
      onError: () => {
        this.updateState({
          isConnected: false,
          error: "Alert stream connection error. Attempting reconnect...",
        });
      },
      onClose: () => {
        this.updateState({ isConnected: false, activeSocketCount: 0 });
      },
      onReconnectAttempt: (attempt, delayMs) => {
        this.updateState({
          reconnectAttempts: attempt,
          error: `Reconnect attempt ${attempt} in ${delayMs}ms`,
        });
      },
      onAuthFailure: async () => {
        const refreshed = await config.refreshSession();
        if (!refreshed) {
          await config.logout();
          return false;
        }
        return true;
      },
      initialBackoffMs: 500,
      maxBackoffMs: 25000,
      jitterMs: 100,
      maxReconnectAttempts: 8,
    });

    this.manager = manager;
    manager.start();
  }

  private teardown() {
    this.buffer?.dispose();
    this.buffer = null;
    this.manager?.dispose();
    this.manager = null;
    this.currentConfig = null;
    this.updateState({ isConnected: false, activeSocketCount: 0 });
  }

  private updateState(patch: Partial<StreamState>) {
    this.state = {
      ...this.state,
      ...patch,
    };
    this.listeners.forEach((listener) => listener());
  }
}

const alertsStreamController = new AlertsStreamController();

/** Backend /api/v1/alerts accepts page_size >= 1 and <= 200 (Query le=200). */
export const MAX_ALERT_PAGE_SIZE = 200;

export const useAlertsStream = (options: UseAlertsStreamOptions = {}) => {
  const normalizedOptions = useMemo(
    () => ({
      // The queue size doubles as the initial history page_size; exceeding
      // the backend cap would make the default request fail with 422.
      maxQueueSize: Math.min(
        Math.max(options.maxQueueSize ?? MAX_ALERT_PAGE_SIZE, 1),
        MAX_ALERT_PAGE_SIZE,
      ),
      enabled: options.enabled ?? true,
      flushIntervalMs: options.flushIntervalMs ?? 200,
    }),
    [options.maxQueueSize, options.enabled, options.flushIntervalMs]
  );

  const { token, isAuthenticated, refreshSession, logout } = useAuth();
  const setAlerts = useAlertStore((state) => state.setAlerts);
  const addAlertsBatch = useAlertStore((state) => state.addAlertsBatch);

  const streamState = useSyncExternalStore(
    alertsStreamController.subscribe.bind(alertsStreamController),
    alertsStreamController.getSnapshot.bind(alertsStreamController),
    alertsStreamController.getSnapshot.bind(alertsStreamController)
  );

  useEffect(() => {
    const unsubscribe = alertsStreamController.registerConsumer({
      enabled: normalizedOptions.enabled,
      maxQueueSize: normalizedOptions.maxQueueSize,
      flushIntervalMs: normalizedOptions.flushIntervalMs,
      token,
      isAuthenticated,
      // AuthContext.refreshSession resolves to the new token string or null;
      // the stream only needs a success boolean.
      refreshSession: async () => (await refreshSession()) !== null,
      logout,
      setAlerts,
      addAlertsBatch,
    });

    return unsubscribe;
  }, [
    normalizedOptions.enabled,
    normalizedOptions.maxQueueSize,
    normalizedOptions.flushIntervalMs,
    token,
    isAuthenticated,
    refreshSession,
    logout,
    setAlerts,
    addAlertsBatch,
  ]);

  return {
    isConnected: streamState.isConnected,
    error: streamState.error,
    isLoading: streamState.isLoading,
    reconnectAttempts: streamState.reconnectAttempts,
    activeSocketCount: streamState.activeSocketCount,
    refetch: () => alertsStreamController.refreshHistoricalAlerts(),
  };
};
