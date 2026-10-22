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

  // A NEW_ALERT envelope carries the alert in `data`; a bare payload is
  // already an AlertSummary. Given the literal frame type above, the
  // branch below is unreachable today, but it keeps this honest if
  // another frame type is ever added to the union: an unrecognised frame
  // is not an alert.
  if ("type" in payload && payload.type === "NEW_ALERT") {
    return payload.data;
  }

  if ("type" in payload) {
    return null;
  }

  return payload;
}
