import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import Layout from "./Layout";
import { useUIStore } from "../store/useUIStore";

const PLACEHOLDER =
  "Ask Copilot to analyze signatures, correlations, or code structures...";

function jsonResponse(body: unknown, status = 200) {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  } as unknown as Response;
}

/** A fetch response the test resolves by hand, so "in flight" is observable. */
function pendingResponse() {
  let resolve!: (value: Response) => void;
  const promise = new Promise<Response>((r) => {
    resolve = r;
  });
  return { promise, resolve };
}

async function ask(question: string) {
  const input = screen.getByPlaceholderText(PLACEHOLDER);
  input.focus();
  // React controlled input: set value through the native setter.
  const setter = Object.getOwnPropertyDescriptor(
    window.HTMLInputElement.prototype,
    "value"
  )?.set;
  setter?.call(input, question);
  input.dispatchEvent(new Event("input", { bubbles: true }));

  // Click the submit button: React only sees form submissions raised through
  // the rendered control, not synthetic Event("submit") dispatches.
  screen.getByText("Send").click();
}

describe("Copilot chat", () => {
  beforeAll(() => {
    // jsdom has no layout engine; Layout scrolls the message log on update.
    Element.prototype.scrollIntoView = vi.fn();
  });

  beforeEach(() => {
    useUIStore.setState({ copilotOpen: true, copilotAlertId: null });
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    useUIStore.setState({ copilotOpen: false, copilotAlertId: null });
  });

  it("shows the model's answer rather than a canned reply", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo) => {
      const url = typeof input === "string" ? input : input.url;
      if (url.includes("/api/v1/copilot/ask")) {
        return jsonResponse({
          status: "ok",
          answer: "Isolate the host and rotate the credentials.",
          model: "mistral:7b-instruct",
        });
      }
      throw new Error(`Unexpected fetch call to ${url}`);
    });
    vi.stubGlobal("fetch", fetchMock);

    render(
      <MemoryRouter>
        <Layout>
          <div>page</div>
        </Layout>
      </MemoryRouter>
    );

    await ask("What should I do?");

    await waitFor(() =>
      expect(
        screen.getByText("Isolate the host and rotate the credentials.")
      ).toBeTruthy()
    );
  });

  it("reports an unavailable model instead of inventing an answer", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        jsonResponse(
          {
            detail: {
              status: "unavailable",
              detail: "Copilot model 'mistral:7b-instruct' is unavailable",
              model: "mistral:7b-instruct",
            },
          },
          503
        )
      )
    );

    render(
      <MemoryRouter>
        <Layout>
          <div>page</div>
        </Layout>
      </MemoryRouter>
    );

    await ask("Anything?");

    await waitFor(() =>
      expect(screen.getByText(/Copilot unavailable/)).toBeTruthy()
    );
  });

  it("sends the selected alert as context", async () => {
    const alertId = "11111111-1111-4111-8111-111111111111";
    useUIStore.setState({ copilotAlertId: alertId });

    const sentBodies: Record<string, unknown>[] = [];
    const fetchMock = vi.fn(async (input: RequestInfo, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.url;
      if (url.includes("/api/v1/copilot/ask")) {
        sentBodies.push(JSON.parse(String(init?.body ?? "{}")));
        return jsonResponse({ status: "ok", answer: "Context received.", model: "m" });
      }
      throw new Error(`Unexpected fetch call to ${url}`);
    });
    vi.stubGlobal("fetch", fetchMock);

    render(
      <MemoryRouter>
        <Layout>
          <div>page</div>
        </Layout>
      </MemoryRouter>
    );

    await ask("Summarise this alert");

    await waitFor(() => expect(screen.getByText("Context received.")).toBeTruthy());
    expect(sentBodies[0]?.alert_id).toBe(alertId);
  });

  it("shows the question immediately and sends exactly one authenticated request", async () => {
    const gate = pendingResponse();
    const sentBodies: Record<string, unknown>[] = [];
    const fetchMock = vi.fn(async (input: RequestInfo, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.url;
      if (url.includes("/api/v1/copilot/ask")) {
        sentBodies.push(JSON.parse(String(init?.body ?? "{}")));
        return gate.promise;
      }
      throw new Error(`Unexpected fetch call to ${url}`);
    });
    vi.stubGlobal("fetch", fetchMock);

    render(
      <MemoryRouter>
        <Layout>
          <div>page</div>
        </Layout>
      </MemoryRouter>
    );

    await ask("What is happening on this host?");

    // The user's own text is on screen before the model has answered.
    await waitFor(() =>
      expect(screen.getByText("What is happening on this host?")).toBeTruthy()
    );

    // One request, carrying the question, on the real endpoint.
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(String(fetchMock.mock.calls[0][0])).toContain("/api/v1/copilot/ask");
    expect(sentBodies[0]?.question).toBe("What is happening on this host?");

    gate.resolve(
      jsonResponse({
        status: "ok",
        answer: "Investigate the parent process.",
        model: "m",
      })
    );

    await waitFor(() =>
      expect(screen.getByText("Investigate the parent process.")).toBeTruthy()
    );
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("shows a waiting state and refuses a duplicate send while in flight", async () => {
    const gate = pendingResponse();
    const fetchMock = vi.fn(async () => gate.promise);
    vi.stubGlobal("fetch", fetchMock);

    render(
      <MemoryRouter>
        <Layout>
          <div>page</div>
        </Layout>
      </MemoryRouter>
    );

    await ask("Anything?");

    await waitFor(() =>
      expect(screen.getByText("Copilot is thinking…")).toBeTruthy()
    );

    // The submit control is disabled while the request is outstanding, so a
    // second click cannot start a second request.
    const sendButton = screen.getByText("Thinking").closest("button");
    expect(sendButton?.disabled).toBe(true);
    sendButton?.click();
    expect(fetchMock).toHaveBeenCalledTimes(1);

    gate.resolve(jsonResponse({ status: "ok", answer: "Done.", model: "m" }));

    await waitFor(() => expect(screen.getByText("Done.")).toBeTruthy());
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("shows a visible error when the request itself fails", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => jsonResponse({ detail: "Alert not found" }, 404))
    );

    render(
      <MemoryRouter>
        <Layout>
          <div>page</div>
        </Layout>
      </MemoryRouter>
    );

    await ask("Summarise this alert");

    await waitFor(() =>
      expect(screen.getByText(/Copilot request failed/)).toBeTruthy()
    );
    // The server's reason is shown, not swallowed into a generic message.
    expect(screen.getByText(/Alert not found/)).toBeTruthy();
  });

  it("reports a slow model as a timeout rather than an answer", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        jsonResponse(
          {
            detail: {
              status: "timeout",
              detail: "Copilot model 'mistral:7b-instruct' did not answer in time",
              model: "mistral:7b-instruct",
            },
          },
          504
        )
      )
    );

    render(
      <MemoryRouter>
        <Layout>
          <div>page</div>
        </Layout>
      </MemoryRouter>
    );

    await ask("Anything?");

    await waitFor(() =>
      expect(screen.getByText(/Copilot timed out/)).toBeTruthy()
    );
  });
});
