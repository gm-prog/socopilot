import { beforeEach, describe, expect, it, vi } from "vitest";
import {
    clearStoredAccessToken,
    fetchWithAuth,
    getStoredAccessToken,
    isJwtExpired,
    loginRequest,
    persistAccessToken,
    subscribeToAuthEvents,
} from "./auth";

describe("auth client", () => {
    beforeEach(() => {
        localStorage.clear();
    });

    it("stores and reads an access token", () => {
        persistAccessToken("token-123", "login");
        expect(getStoredAccessToken()).toBe("token-123");
    });

    it("clears stored token and emits logout events", () => {
        const listener = vi.fn();
        const unsubscribe = subscribeToAuthEvents(listener);

        persistAccessToken("token-abc", "login");
        clearStoredAccessToken();

        expect(getStoredAccessToken()).toBeNull();
        expect(listener).toHaveBeenCalled();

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
});

describe("loginRequest", () => {
    const makeResponse = (status: number, body: unknown) =>
        new Response(JSON.stringify(body), {
            status,
            headers: { "Content-Type": "application/json" },
        });

    it("sends the workspace name as tenant_name together with email and password", async () => {
        const fetchSpy = vi.fn().mockResolvedValue(makeResponse(200, { access_token: "token-1" }));
        vi.stubGlobal("fetch", fetchSpy);

        const token = await loginRequest("acme-soc", "user@example.com", "Password123!");

        expect(token).toBe("token-1");
        expect(fetchSpy).toHaveBeenCalledTimes(1);
        const [url, init] = fetchSpy.mock.calls[0];
        expect(String(url)).toContain("/api/v1/auth/login");
        expect(init.method).toBe("POST");
        expect(JSON.parse(init.body)).toEqual({
            tenant_name: "acme-soc",
            email: "user@example.com",
            password: "Password123!",
        });

        vi.unstubAllGlobals();
    });

    it("keeps authentication failures generic: unknown workspace/account and bad password share one message", async () => {
        // The API answers every credential/workspace/account failure with the
        // same 401 + "Invalid credentials"; the client must surface it as-is.
        const messages: string[] = [];
        for (const detail of ["Invalid credentials", "Invalid credentials", "Invalid credentials"]) {
            vi.stubGlobal(
                "fetch",
                vi.fn().mockResolvedValue(makeResponse(401, { detail })),
            );
            await loginRequest("acme-soc", "user@example.com", "Password123!").catch((err: Error) =>
                messages.push(err.message),
            );
            vi.unstubAllGlobals();
        }
        expect(messages).toEqual(["Invalid credentials", "Invalid credentials", "Invalid credentials"]);
        expect(new Set(messages).size).toBe(1);
    });

    it("collapses non-string validation details to the generic failure message", async () => {
        vi.stubGlobal(
            "fetch",
            vi.fn().mockResolvedValue(makeResponse(422, { detail: [{ msg: "field required" }] })),
        );
        await expect(loginRequest("acme-soc", "user@example.com", "Pass")).rejects.toThrow("Login failed");
        vi.unstubAllGlobals();
    });
});
