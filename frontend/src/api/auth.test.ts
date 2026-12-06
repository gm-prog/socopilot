import { beforeEach, describe, expect, it, vi } from "vitest";
import {
    fetchWithAuth,
    getAuthSequence,
    getStoredAccessToken,
    isJwtExpired,
    publishAccessToken,
    revokeAccessToken,
    subscribeToAuthEvents,
} from "./auth";
import {
    beginAuthOperation,
    captureAuthOperation,
} from "./authOperation";

describe("auth client", () => {
    beforeEach(() => {
        localStorage.clear();
    });

    it("stores and reads an access token", () => {
        const published = publishAccessToken(
            "token-123",
            captureAuthOperation("login"),
            "login",
        );
        expect(published).toBe(true);
        expect(getStoredAccessToken()).toBe("token-123");
    });

    it("clears stored token and emits logout events", () => {
        const listener = vi.fn();
        const unsubscribe = subscribeToAuthEvents(listener);

        publishAccessToken("token-abc", captureAuthOperation("login"), "login");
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

    it("clears storage and redirects on a 401 from the refresh route", async () => {
        const locationMock = { href: "/dashboard" };
        Object.defineProperty(window, "location", {
            configurable: true,
            value: locationMock,
        });

        localStorage.setItem("keep-me", "1");
        sessionStorage.setItem("session-keep", "1");

        vi.stubGlobal(
            "fetch",
            vi.fn().mockResolvedValue(new Response(null, { status: 401, statusText: "Unauthorized" }))
        );

        await fetchWithAuth("/api/v1/auth/refresh", {}, { retry: false });

        expect(localStorage.length).toBe(0);
        expect(sessionStorage.length).toBe(0);
        expect(locationMock.href).toBe("/login");

        vi.unstubAllGlobals();
    });

    // -----------------------------------------------------------------------
    // M4.1.2: the token has one controlled owner and every publication is
    // bound to an authentication operation.
    // -----------------------------------------------------------------------

    it("does not publish or revoke a token for a superseded operation", () => {
        const stale = captureAuthOperation("login");
        // A newer intent supersedes the operation above.
        beginAuthOperation("logout");

        expect(publishAccessToken("token-stale", stale, "login")).toBe(false);
        expect(getStoredAccessToken()).toBeNull();

        const current = captureAuthOperation("login");
        expect(publishAccessToken("token-current", current, "login")).toBe(true);
        expect(getStoredAccessToken()).toBe("token-current");

        const staleRevoke = captureAuthOperation("logout");
        beginAuthOperation("login");
        expect(revokeAccessToken(staleRevoke)).toBe(false);
        expect(getStoredAccessToken()).toBe("token-current");
    });

    it("broadcasts messages without any credential", () => {
        const listener = vi.fn();
        const unsubscribe = subscribeToAuthEvents(listener);

        publishAccessToken("super-secret-token", captureAuthOperation("login"), "login");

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
});
