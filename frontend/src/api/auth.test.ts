import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
    fetchWithAuth,
    getAuthSequence,
    getStoredAccessToken,
    isJwtExpired,
    isRefreshOutcomeConsumable,
    publishAccessToken,
    refreshAccessToken,
    revokeAccessToken,
    subscribeToAuthEvents,
} from "./auth";
import {
    beginAuthOperation,
    captureAuthOperation,
    __resetAuthOperationsForTests,
} from "./authOperation";
import { __resetAuthOrderForTests } from "./authOrder";
import {
    __resetAuthCredentialForTests,
    setAuthCredential,
} from "./authCredential";
import { __resetPrincipalForTests, principalKey, setPrincipal } from "../store/tenantScope";
import { createAccessToken } from "../tests/authTestUtils";

const PRINCIPAL = {
    tenantId: "tenant-a",
    userId: "user-a",
    role: "analyst",
};

const PROFILE = {
    id: "user-a",
    email: "analyst-a@tenant-a.example",
    role: "analyst",
    tenant_id: "tenant-a",
};

const OTHER_PRINCIPAL = {
    tenantId: "tenant-b",
    userId: "user-b",
    role: "analyst",
};

describe("auth client", () => {
    beforeEach(() => {
        localStorage.clear();
        sessionStorage.clear();
        __resetAuthOperationsForTests();
        __resetAuthOrderForTests();
        __resetAuthCredentialForTests();
        __resetPrincipalForTests();
    });

    afterEach(() => {
        vi.unstubAllGlobals();
    });

    it("stores and reads an access token", () => {
        const published = publishAccessToken(
            "token-123",
            PRINCIPAL,
            captureAuthOperation("login"),
            "login",
        );
        expect(published).toBe(true);
        expect(getStoredAccessToken()).toBe("token-123");
    });

    it("clears stored token and emits logout events", () => {
        const listener = vi.fn();
        const unsubscribe = subscribeToAuthEvents(listener);

        publishAccessToken("token-abc", PRINCIPAL, captureAuthOperation("login"), "login");
        const revoked = revokeAccessToken(captureAuthOperation("logout"));

        expect(revoked).toBe(true);
        expect(getStoredAccessToken()).toBeNull();
        expect(listener).toHaveBeenCalled();
        const messages = listener.mock.calls.map((call) => call[0]);
        expect(messages.map((message) => message.action)).toContain("logout");

        unsubscribe();
    });

    it("returns true for an expired JWT", () => {
        const expiredToken = `header.${btoa(JSON.stringify({ exp: Math.floor(Date.now() / 1000) - 10 }))}.signature`;
        expect(isJwtExpired(expiredToken)).toBe(true);
    });

    it("returns false for a valid JWT", () => {
        const validToken = `header.${btoa(JSON.stringify({ exp: Math.floor(Date.now() / 1000) + 3600 }))}.signature`;
        expect(isJwtExpired(validToken)).toBe(false);
    });

    // -----------------------------------------------------------------------
    // M4.1.2: the token has one controlled owner and every publication is
    // bound to an authentication operation.
    // -----------------------------------------------------------------------

    it("does not publish or revoke a token for a superseded operation", () => {
        const stale = captureAuthOperation("login");
        // A newer intent supersedes the operation above.
        beginAuthOperation("logout");

        expect(publishAccessToken("token-stale", PRINCIPAL, stale, "login")).toBe(false);
        expect(getStoredAccessToken()).toBeNull();

        const current = captureAuthOperation("login");
        expect(publishAccessToken("token-current", PRINCIPAL, current, "login")).toBe(true);
        expect(getStoredAccessToken()).toBe("token-current");

        const staleRevoke = captureAuthOperation("logout");
        beginAuthOperation("login");
        expect(revokeAccessToken(staleRevoke)).toBe(false);
        expect(getStoredAccessToken()).toBe("token-current");
    });

    it("broadcasts messages without any credential", () => {
        const listener = vi.fn();
        const unsubscribe = subscribeToAuthEvents(listener);

        publishAccessToken("super-secret-token", PRINCIPAL, captureAuthOperation("login"), "login");

        expect(listener).toHaveBeenCalledTimes(1);
        const message = listener.mock.calls[0][0];
        expect(message.action).toBe("login");
        expect(JSON.stringify(message)).not.toContain("super-secret-token");
        expect(Object.keys(message).sort()).toEqual(
            expect.arrayContaining(["action", "sequence", "origin", "timestamp"]),
        );
        expect(Object.keys(message)).not.toContain("token");
        expect(Object.keys(message)).not.toContain("access_token");

        unsubscribe();
    });

    it("drops a cross-tab message that is older than the newest one handled", () => {
        const listener = vi.fn();
        const unsubscribe = subscribeToAuthEvents(listener);

        const sequence = getAuthSequence() + 1;
        const stale = {
            action: "login",
            sequence: sequence - 1,
            origin: "another-tab",
            timestamp: Date.now(),
        };
        const fresh = {
            action: "login",
            sequence,
            origin: "another-tab",
            timestamp: Date.now(),
        };

        window.dispatchEvent(
            new CustomEvent("socopilot-auth-event", { detail: fresh }),
        );
        window.dispatchEvent(
            new CustomEvent("socopilot-auth-event", { detail: stale }),
        );

        expect(listener).toHaveBeenCalledTimes(1);
        expect(listener.mock.calls[0][0].sequence).toBe(sequence);

        unsubscribe();
    });

    // -----------------------------------------------------------------------
    // M4.1.3: cross-tab token isolation and deterministic ordering.
    // -----------------------------------------------------------------------

    it("sends the credential of this tab and never the canonical token of another tab", async () => {
        const calls: Array<Record<string, string>> = [];
        vi.stubGlobal(
            "fetch",
            vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
                calls.push({ ...((init?.headers ?? {}) as Record<string, string>) });
                return new Response(JSON.stringify({ items: [] }), { status: 200 });
            }),
        );

        // Another tab published a token into the shared storage. It is a
        // candidate, not a credential of this tab.
        localStorage.setItem("socopilot_access_token", "token-of-another-tab");

        // This tab verified its own identity and holds its own credential.
        const ownToken = createAccessToken(PROFILE);
        setPrincipal(PRINCIPAL);
        setAuthCredential(ownToken, PRINCIPAL);

        await fetchWithAuth("/api/v1/alerts");

        expect(calls).toHaveLength(1);
        expect(calls[0].Authorization).toBe(`Bearer ${ownToken}`);
        expect(calls[0].Authorization).not.toContain("token-of-another-tab");
    });

    it("drops a duplicate delivery of the same message", () => {
        const listener = vi.fn();
        const unsubscribe = subscribeToAuthEvents(listener);

        const message = {
            action: "login",
            sequence: getAuthSequence() + 1,
            origin: "another-tab",
            timestamp: Date.now(),
        };

        window.dispatchEvent(new CustomEvent("socopilot-auth-event", { detail: message }));
        window.dispatchEvent(new CustomEvent("socopilot-auth-event", { detail: message }));

        expect(listener).toHaveBeenCalledTimes(1);

        unsubscribe();
    });

    it("orders two messages with the same counter by their origin, not by their arrival", () => {
        const listener = vi.fn();
        const unsubscribe = subscribeToAuthEvents(listener);

        const base = getAuthSequence() + 1;
        const alpha = {
            action: "login",
            sequence: base,
            origin: "tab-alpha",
            timestamp: Date.now(),
        };
        const omega = {
            action: "login",
            sequence: base,
            origin: "tab-omega",
            timestamp: Date.now(),
        };

        const lastAppliedOrigin = () =>
            listener.mock.calls[listener.mock.calls.length - 1][0].origin;

        // The tie-break is a pure function of the two messages: the origin
        // decides, not the arrival time.  Both delivery orders therefore
        // end with the same message in effect.
        window.dispatchEvent(new CustomEvent("socopilot-auth-event", { detail: alpha }));
        window.dispatchEvent(new CustomEvent("socopilot-auth-event", { detail: omega }));
        expect(lastAppliedOrigin()).toBe("tab-omega");

        listener.mockClear();

        const alphaAgain = { ...alpha, sequence: base + 1 };
        const omegaAgain = { ...omega, sequence: base + 1 };
        window.dispatchEvent(new CustomEvent("socopilot-auth-event", { detail: omegaAgain }));
        window.dispatchEvent(new CustomEvent("socopilot-auth-event", { detail: alphaAgain }));
        expect(lastAppliedOrigin()).toBe("tab-omega");

        unsubscribe();
    });

    it("does not send the credential of a previous identity", async () => {
        const calls: Array<Record<string, string>> = [];
        vi.stubGlobal(
            "fetch",
            vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
                calls.push({ ...((init?.headers ?? {}) as Record<string, string>) });
                return new Response(JSON.stringify({ items: [] }), { status: 200 });
            }),
        );

        const ownToken = createAccessToken(PROFILE);
        setPrincipal(PRINCIPAL);
        setAuthCredential(ownToken, PRINCIPAL);

        // The tab acts as another principal now: the credential it verified
        // for the previous identity may not be sent any more.
        setPrincipal(OTHER_PRINCIPAL);

        await fetchWithAuth("/api/v1/alerts");

        expect(calls).toHaveLength(1);
        expect(calls[0].Authorization).toBeUndefined();
    });

    it("does not share a refresh flight between two principals", async () => {
        const fetchMock = vi
            .fn()
            .mockResolvedValueOnce(
                new Response(JSON.stringify({ access_token: "token-a" }), { status: 200 }),
            )
            .mockResolvedValueOnce(
                new Response(JSON.stringify({ access_token: "token-b" }), { status: 200 }),
            );
        vi.stubGlobal("fetch", fetchMock);

        // Two principals refresh at the same time.  The second one must not
        // join the flight of the first one: it would receive the token of
        // somebody else.
        const [outcomeA, outcomeB] = await Promise.all([
            refreshAccessToken(PRINCIPAL),
            refreshAccessToken(OTHER_PRINCIPAL),
        ]);

        expect(fetchMock).toHaveBeenCalledTimes(2);
        expect(outcomeA.scopePrincipal).toBe(principalKey(PRINCIPAL));
        expect(outcomeB.scopePrincipal).toBe(principalKey(OTHER_PRINCIPAL));
        expect(outcomeA.token).toBe("token-a");
        expect(outcomeB.token).toBe("token-b");
    });

    it("does not let another principal consume the outcome of a refresh", async () => {
        vi.stubGlobal(
            "fetch",
            vi.fn().mockResolvedValue(
                new Response(JSON.stringify({ access_token: "refreshed-token" }), { status: 200 }),
            ),
        );

        const outcome = await refreshAccessToken(PRINCIPAL);

        // The outcome carries the principal it was started for.
        expect(outcome.scopePrincipal).toBe(principalKey(PRINCIPAL));

        const operation = captureAuthOperation("refresh");
        expect(isRefreshOutcomeConsumable(outcome, PRINCIPAL, operation)).toBe(true);
        expect(isRefreshOutcomeConsumable(outcome, OTHER_PRINCIPAL, operation)).toBe(false);
    });

    it("removes only the SOCoPilot-owned state when the session expires", async () => {
        const locationDescriptor = Object.getOwnPropertyDescriptor(window, "location");
        const locationMock = { href: "/dashboard" };
        Object.defineProperty(window, "location", {
            configurable: true,
            value: locationMock,
        });

        // State of other applications that share the origin.
        localStorage.setItem("other-app-setting", "1");
        sessionStorage.setItem("other-app-session", "1");

        // State that SOCoPilot owns.
        localStorage.setItem("socopilot_access_token", createAccessToken(PROFILE));
        localStorage.setItem("socopilot_auth_broadcast", "{}");
        localStorage.setItem("socopilot_auth_sequence", "7");

        vi.stubGlobal(
            "fetch",
            vi.fn().mockResolvedValue(new Response(null, { status: 401, statusText: "Unauthorized" }))
        );

        await fetchWithAuth("/api/v1/auth/refresh", {}, { retry: false });

        expect(localStorage.getItem("socopilot_access_token")).toBeNull();
        expect(localStorage.getItem("socopilot_auth_broadcast")).toBeNull();
        // The sequence counter is ordering metadata, not a credential: it
        // survives the expiry, because a tab that is loaded afterwards has
        // to be able to allocate a sequence that is not older than the
        // high-water mark of the tabs that are already running.
        expect(localStorage.getItem("socopilot_auth_sequence")).toBe("7");
        expect(localStorage.getItem("other-app-setting")).toBe("1");
        expect(sessionStorage.getItem("other-app-session")).toBe("1");
        expect(locationMock.href).toBe("/login");

        if (locationDescriptor) {
            Object.defineProperty(window, "location", locationDescriptor);
        }
    });
});
