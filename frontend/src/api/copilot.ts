import { apiUrl } from "../config/api";
import { fetchWithAuth } from "./auth";

export type CopilotAnswer =
  | { status: "ok"; answer: string; model: string }
  | { status: "unavailable"; detail: string; model: string }
  | { status: "timeout"; detail: string; model: string };

/**
 * Ask the SOC Copilot. A 503 (Ollama down or the model not pulled) and a 504
 * (Ollama reachable but too slow) are normal, expected outcomes and are
 * surfaced as `unavailable` / `timeout` rather than thrown, so the UI can say
 * "the model is not answering" instead of inventing a reply.
 */
export async function askCopilot(
  question: string,
  alertId?: string | null
): Promise<CopilotAnswer> {
  const response = await fetchWithAuth(apiUrl("/api/v1/copilot/ask"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ question, alert_id: alertId ?? undefined }),
  });

  const body = (await response.json().catch(() => null)) as
    | { answer?: string; model?: string; detail?: string | { detail?: string; model?: string } }
    | null;

  if (response.ok) {
    return {
      status: "ok",
      answer: body?.answer ?? "",
      model: body?.model ?? "unknown",
    };
  }

  if (response.status === 503 || response.status === 504) {
    const nested = typeof body?.detail === "object" ? body.detail : null;
    return {
      status: response.status === 504 ? "timeout" : "unavailable",
      detail:
        nested?.detail ??
        (typeof body?.detail === "string" ? body.detail : null) ??
        (response.status === 504
          ? "The Copilot model did not answer in time."
          : "The Copilot model is not responding."),
      model: nested?.model ?? body?.model ?? "unknown",
    };
  }

  const message =
    (typeof body?.detail === "string" ? body.detail : null) ??
    `Copilot request failed with status ${response.status}`;
  throw new Error(message);
}
