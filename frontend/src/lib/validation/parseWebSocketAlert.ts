import { WebSocketAlertPayloadSchema } from "../../schemas/alert";
import type { AlertSummary } from "../../types/alert";
import { reportValidationError } from "./reportValidationError";
import { useValidationStore } from "../../store/validationStore";

export function parseWebSocketAlertFrame(raw: string): AlertSummary | null {
  if (typeof raw !== "string" || raw.trim() === "") {
    return null;
  }

  let json: unknown;
  try {
    json = JSON.parse(raw);
  } catch {
    useValidationStore.getState().incrementDroppedPackets();
    reportValidationError({
      source: "websocket",
      message: "Malformed JSON in WebSocket frame",
      rawPreview: raw.slice(0, 200),
    });
    return null;
  }

  if (!json || typeof json !== "object") {
    useValidationStore.getState().incrementDroppedPackets();
    reportValidationError({
      source: "websocket",
      message: "WebSocket frame payload was not a JSON object",
      rawPreview: raw.slice(0, 200),
    });
    return null;
  }

  const frameResult = WebSocketAlertPayloadSchema.safeParse(json);
  if (!frameResult.success) {
    useValidationStore.getState().incrementDroppedPackets();
    reportValidationError({
      source: "websocket",
      message: "WebSocket frame failed schema validation",
      issues: frameResult.error.issues,
      rawPreview: raw.slice(0, 200),
    });
    return null;
  }

  const payload = frameResult.data;

  // Only the NEW_ALERT frame variant carries the alert under `data`; bare
  // AlertSummary payloads are returned as-is.
  if ("data" in payload) {
    return payload.data;
  }

  return payload;
}
