/**
 * M4.1.4 -- the remaining auth isolation gaps.
 *
 * M4.1.3 made the credential tab-local, scoped the refresh flight to a
 * principal and ordered the cross-tab messages deterministically.  Three
 * gaps were left open, and this file pins them down:
 *
 *   A   an **anonymous** request must not replay a protected endpoint with
 *       the token that the origin-wide refresh cookie handed out.  A token
 *       that is not *stored* is not automatically safe to *use*: the
 *       request itself is the security boundary.  The session restoration
 *       may still refresh -- but it has to verify `/auth/me` before it
 *       adopts the resulting identity.
 *
 *   B   the ordering must survive a session expiry and a tab that is
 *       loaded afterwards.  The shared sequence counter is ordering
 *       metadata, not a credential: removing it lets a fresh tab allocate
 *       a sequence that is *older* than the high-water mark of the tabs
 *       that are already running, and their messages are then dropped as
 *       stale.
 *
 *   C   a stale asynchronous `intent` verification must not overwrite a
 *       newer cross-tab event, and a verified profile must not be applied
 *       when the canonical candidate has been replaced in the meantime.
 *
 * The tests drive the real `AuthProvider` and the real API client -- only
 * `global.fetch` is replaced -- and use deferred promises as deterministic
 * barriers, so that the exact order of the competing operations is decided
 * by the test and not by the event loop.
 *
 * The cross-tab behaviour is exercised with **simulations** of the shared
 * `localStorage` and of the cross-tab event: this is not real-browser
 * evidence.
 */

import { act, cleanup, render, screen } from "@testing-library/react";
import React from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AuthProvider, useAuth } from "./context/AuthContext";
import {
    fetchWithAuth,
    getAuthCredential,
    getAuthSequence,
    getStoredAccessToken,
    handleSessionExpired,
} from "./api/auth";
import { __resetAuthOperationsForTests, captureAuthOperation } from "./api/authOperation";
import { __resetAuthCredentialForTests } from "./api/authCredential";
import { __resetPrincipalForTests, getPrincipal } from "./store/tenantScope";
import { createDeferred, createJwt, flushPromises, type Deferred } from "./tests/authTestUtils";

// ---------------------------------------------------------------------------
// Test doubles
// ---------------------------------------------------------------------------

const ACCESS_TOKEN_KEY = "socopilot_access_token";
const AUTH_BROADCAST_KEY = "socopilot_auth_broadcast";
const AUTH_SEQUENCE_KEY = "socopilot_auth_sequence";

const TENANT_A = "aaaaaaaa-0000-4000-8000-00000000000a";
const TENANT_B = "bbbbbbbb-0000-4000-8000-00000000000b";
const USER_A = "aaaaaaaa-0000-4000-8000-0000000000aa";
const USER_B = "bbbbbbbb-0000-4000-8000-0000000000bb";

const PROFILE_A = {
    id: USER_A,
    email: "analyst-a@tenant-a.example",
    role: "analyst",
    tenant_id: TENANT_A,
};

const PROFILE_B = {
    id: USER_B,
    email: "analyst-b@tenant-b.example",
    role: "analyst",
    tenant_id: TENANT_B,
};

type Profile = typeof PROFILE_A;

/** An access token that is bound to a principal. */
function tokenFor(profile: Profile, marker: string): string {
    return createJwt({
        exp: Math.floor(Date.now() / 1000) + 3600,
        sub: profile.id,
        tenant_id: profile.tenant_id,
        role: profile.role,
        type: "access",
        jti: marker,
    });
}

function jsonResponse(body: unknown, status = 200): Response {
    return new Response(JSON.stringify(body), {
        status,
        headers: { "Content-Type": "application/json" },
    });
}

interface FetchCall {
    url: string;
    headers: Record<string, string>;
}

interface Route {
    matcher: (url: string) => boolean;
    handler: (url: string, call: FetchCall) => Response | Promise<Response>;
}

let routes: Route[] = [];
let fetchCalls: FetchCall[] = [];

function installFetch() {
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url =
            typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
        const headers = (init?.headers ?? {}) as Record<string, string>;
        const call: FetchCall = { url, headers: { ...headers } };
        fetchCalls.push(call);
        const route = routes.find((candidate) => candidate.matcher(url));
        if (!route) {
            throw new Error(`Unexpected fetch call to ${url}`);
        }
        return route.handler(url, call);
    }) as unknown as typeof fetch;
}

function callsTo(fragment: string): FetchCall[] {
    return fetchCalls.filter((call) => call.url.includes(fragment));
}

function bearerOf(call: FetchCall): string {
    return call.headers.Authorization ?? "";
}

/** A barrier for the profile requests of one bearer token. */
class ProfileGate {
    private readonly gates = new Map<string, Deferred<unknown>>();

    route(): Route {
        return {
            matcher: (url) => url.endsWith("/api/v1/auth/me"),
            handler: (_url, call) =>
                this.gateFor(bearerOf(call)).promise.then((body) => jsonResponse(body)),
        };
    }

    gateFor(token: string): Deferred<unknown> {
        let gate = this.gates.get(token);
        if (!gate) {
            gate = createDeferred<unknown>();
            this.gates.set(token, gate);
        }
        return gate;
    }
}

/** A barrier for the profile requests in the order they are sent. */
class OrderedProfileGate {
    readonly gates: Deferred<unknown>[] = [];

    route(): Route {
        return {
            matcher: (url) => url.endsWith("/api/v1/auth/me"),
            handler: () => {
                const gate = createDeferred<unknown>();
                this.gates.push(gate);
                return gate.promise.then((body) => jsonResponse(body));
            },
        };
    }
}

/** Let every pending continuation of the mocked fetch settle. */
async function flush(): Promise<void> {
    for (let round = 0; round < 3; round += 1) {
        await new Promise((resolve) => setTimeout(resolve, 0));
    }
    await flushPromises();
}

function AuthCapture() {
    const auth = useAuth();
    return (
        <div>
            <span data-testid="status">{auth.status}</span>
            <span data-testid="token">{auth.token ?? ""}</span>
            <span data-testid="email">{auth.user?.email ?? ""}</span>
        </div>
    );
}

function renderProvider() {
    return render(
        <AuthProvider>
            <AuthCapture />
        </AuthProvider>,
    );
}

function status(): string {
    return screen.getByTestId("status").textContent ?? "";
}

function renderedToken(): string {
    return screen.getByTestId("token").textContent ?? "";
}

/**
 * Build the message another tab would send.
 *
 * The message carries no credential -- only the fact that something
 * changed and the position of the event in the total order of the origin.
 */
function foreignMessage(
    action: string,
    options: { sequence?: number; origin?: string } = {},
): StorageEvent {
    let sequence = options.sequence;
    if (sequence === undefined) {
        const raw = window.localStorage.getItem(AUTH_SEQUENCE_KEY);
        const current = raw ? Number.parseInt(raw, 10) : 0;
        sequence = (Number.isFinite(current) ? current : 0) + 1;
        window.localStorage.setItem(AUTH_SEQUENCE_KEY, String(sequence));
    }
    const message = {
        action,
        sequence,
        origin: options.origin ?? "another-tab",
        timestamp: Date.now(),
    };
    return new StorageEvent("storage", {
        key: AUTH_BROADCAST_KEY,
        newValue: JSON.stringify(message),
        storageArea: window.localStorage,
    });
}

function dispatchForeign(action: string, options: { sequence?: number; origin?: string } = {}) {
    act(() => {
        window.dispatchEvent(foreignMessage(action, options));
    });
}

/** Replace `window.location` so that a redirect can be observed. */
function mockLocation(): { href: string } {
    const locationMock = { href: "/dashboard" };
    Object.defineProperty(window, "location", {
        configurable: true,
        value: locationMock,
    });
    return locationMock;
}

/** A route set for a tab that has no session at all. */
function noSessionRoutes(): Route[] {
    return [
        {
            matcher: (url) => url.endsWith("/api/v1/auth/refresh"),
            handler: () => jsonResponse({ detail: "no refresh available" }, 401),
        },
    ];
}

// ---------------------------------------------------------------------------

describe("M4.1.4 the remaining auth isolation gaps", () => {
    const locationDescriptor = Object.getOwnPropertyDescriptor(window, "location");

    beforeEach(() => {
        routes = noSessionRoutes();
        fetchCalls = [];
        window.localStorage.clear();
        window.sessionStorage.clear();
        __resetAuthOperationsForTests();
        __resetPrincipalForTests();
        __resetAuthCredentialForTests();
        installFetch();
    });

    afterEach(() => {
        cleanup();
        vi.restoreAllMocks();
        if (locationDescriptor) {
            Object.defineProperty(window, "location", locationDescriptor);
        }
    });

    // -----------------------------------------------------------------------
    // A -- the request boundary
    // -----------------------------------------------------------------------

    it("A: an anonymous request does not replay a protected endpoint with an unverified refreshed token", async () => {
        const tokenB = tokenFor(PROFILE_B, "tab-b");

        routes = [
            {
                matcher: (url) => url.endsWith("/api/v1/alerts"),
                handler: (_url, call) =>
                    // Without a credential the endpoint rejects the request;
                    // with *any* credential it answers with the data of
                    // whoever that credential belongs to.
                    call.headers.Authorization
                        ? jsonResponse({ items: ["b-secret"] })
                        : jsonResponse({ detail: "Unauthorized" }, 401),
            },
            {
                // The refresh cookie is shared by the whole origin: it
                // belongs to principal B.
                matcher: (url) => url.endsWith("/api/v1/auth/refresh"),
                handler: () => jsonResponse({ access_token: tokenB }),
            },
        ];
        installFetch();

        const response = await fetchWithAuth("/api/v1/alerts");

        // The protected endpoint was not replayed with B's token.
        expect(callsTo("/api/v1/alerts")).toHaveLength(1);
        expect(bearerOf(callsTo("/api/v1/alerts")[0])).toBe("");

        // The caller received the original 401, not a response of B.
        expect(response.status).toBe(401);

        // The token was not adopted as the credential of this tab.
        expect(getAuthCredential()).toBeNull();
        expect(getStoredAccessToken()).toBeNull();
        expect(getPrincipal()).toBeNull();
    });

    it("A3: a request of an authenticated principal is still retried with the refreshed token of that principal", async () => {
        const tokenA = tokenFor(PROFILE_A, "tab-a");
        const refreshedA = tokenFor(PROFILE_A, "refreshed-a");
        const profiles = new ProfileGate();

        routes = [
            profiles.route(),
            {
                matcher: (url) => url.endsWith("/api/v1/alerts"),
                handler: (_url, call) =>
                    call.headers.Authorization === `Bearer ${refreshedA}`
                        ? jsonResponse({ items: [] })
                        : jsonResponse({ detail: "Unauthorized" }, 401),
            },
            {
                matcher: (url) => url.endsWith("/api/v1/auth/refresh"),
                handler: () => jsonResponse({ access_token: refreshedA }),
            },
        ];
        window.localStorage.setItem(ACCESS_TOKEN_KEY, tokenA);
        installFetch();

        renderProvider();
        await flush();
        await act(async () => {
            profiles.gateFor(`Bearer ${tokenA}`).resolve(PROFILE_A);
            await flush();
        });
        expect(status()).toBe("authenticated");

        const response = await fetchWithAuth("/api/v1/alerts");

        // The request was retried -- with the refreshed token of the
        // principal this tab acts as.
        expect(callsTo("/api/v1/alerts")).toHaveLength(2);
        expect(bearerOf(callsTo("/api/v1/alerts")[1])).toBe(`Bearer ${refreshedA}`);
        expect(response.status).toBe(200);
        expect(getPrincipal()?.userId).toBe(USER_A);
    });

    it("A2: the session restoration verifies the refreshed identity before it adopts it", async () => {
        const tokenB = tokenFor(PROFILE_B, "tab-b");
        const profiles = new ProfileGate();

        routes = [
            profiles.route(),
            {
                matcher: (url) => url.endsWith("/api/v1/auth/refresh"),
                handler: () => jsonResponse({ access_token: tokenB }),
            },
        ];
        installFetch();

        renderProvider();
        await flush();

        // The identity was verified against the backend before it was
        // adopted -- the refresh alone does not establish an identity.
        expect(callsTo("/api/v1/auth/me")).toHaveLength(1);
        expect(bearerOf(callsTo("/api/v1/auth/me")[0])).toBe(`Bearer ${tokenB}`);

        await act(async () => {
            profiles.gateFor(`Bearer ${tokenB}`).resolve(PROFILE_B);
            await flush();
        });

        expect(status()).toBe("authenticated");
        expect(screen.getByTestId("email").textContent).toBe(PROFILE_B.email);
        expect(getAuthCredential()?.token).toBe(tokenB);
    });

    // -----------------------------------------------------------------------
    // B -- the ordering survives a session expiry and a newly loaded tab
    // -----------------------------------------------------------------------

    it("B1: the session expiry removes the credential and the broadcast state, but not the ordering metadata", async () => {
        mockLocation();

        window.localStorage.setItem(AUTH_SEQUENCE_KEY, "500");
        window.localStorage.setItem(ACCESS_TOKEN_KEY, tokenFor(PROFILE_A, "tab-a"));
        window.localStorage.setItem(AUTH_BROADCAST_KEY, "{}");

        handleSessionExpired(captureAuthOperation("logout"));

        // The credential and the broadcast state are gone.
        expect(window.localStorage.getItem(ACCESS_TOKEN_KEY)).toBeNull();
        expect(window.localStorage.getItem(AUTH_BROADCAST_KEY)).toBeNull();

        // The sequence counter is ordering metadata, not a credential: it
        // has to survive, otherwise a tab that is loaded afterwards
        // allocates a sequence that is older than the high-water mark of
        // the tabs that are already running.
        expect(window.localStorage.getItem(AUTH_SEQUENCE_KEY)).toBe("500");
    });

    it("B2: a tab that is loaded after a session expiry still converges with the running tabs", async () => {
        const tokenA = tokenFor(PROFILE_A, "tab-a");
        const tokenB = tokenFor(PROFILE_B, "tab-b");
        const profiles = new ProfileGate();

        routes = [
            profiles.route(),
            {
                matcher: (url) => url.endsWith("/api/v1/auth/refresh"),
                handler: () => jsonResponse({ detail: "no refresh available" }, 401),
            },
        ];

        // The origin has already reached a high sequence.
        window.localStorage.setItem(AUTH_SEQUENCE_KEY, "500");
        window.localStorage.setItem(ACCESS_TOKEN_KEY, tokenA);
        installFetch();

        // --- The running tab A.
        renderProvider();
        await flush();
        await act(async () => {
            profiles.gateFor(`Bearer ${tokenA}`).resolve(PROFILE_A);
            await flush();
        });
        expect(status()).toBe("authenticated");
        const runningSequence = getAuthSequence();
        expect(runningSequence).toBeGreaterThan(500);

        // --- The session of the origin expires.
        mockLocation();
        handleSessionExpired(captureAuthOperation("logout"));

        // --- The newly loaded tab B.  A fresh module context means a fresh
        //     module-level counter: the tab starts from zero and has to
        //     learn the position of the origin from the shared state.
        vi.resetModules();
        const tabB = await import("./api/auth");
        const tabBOperation = await import("./api/authOperation");

        act(() => {
            tabB.publishAccessToken(
                tokenB,
                { tenantId: TENANT_B, userId: USER_B, role: "analyst" },
                tabBOperation.beginAuthOperation("login"),
                "login",
            );
        });
        await flush();

        // The event of the new tab must not be dropped as stale.
        await act(async () => {
            profiles.gateFor(`Bearer ${tokenB}`).resolve(PROFILE_B);
            await flush();
        });

        expect(status()).toBe("authenticated");
        expect(screen.getByTestId("email").textContent).toBe(PROFILE_B.email);
        expect(getStoredAccessToken()).toBe(tokenB);
        expect(getAuthCredential()?.token).toBe(tokenB);

        // The new tab did not allocate a sequence that is older than the
        // high-water mark of the running tab.
        expect(tabB.getAuthSequence()).toBeGreaterThan(runningSequence);

        // --- A duplicate delivery and a genuinely older message are still
        //     rejected.
        const applied = callsTo("/api/v1/auth/me").filter(
            (call) => bearerOf(call) === `Bearer ${tokenB}`,
        ).length;
        expect(applied).toBe(1);

        const broadcast = window.localStorage.getItem(AUTH_BROADCAST_KEY);
        expect(broadcast).not.toBeNull();

        act(() => {
            window.dispatchEvent(
                new StorageEvent("storage", {
                    key: AUTH_BROADCAST_KEY,
                    newValue: broadcast,
                    storageArea: window.localStorage,
                }),
            );
            window.dispatchEvent(
                foreignMessage("login", { sequence: 1, origin: "tab-ancient" }),
            );
        });
        await flush();

        expect(
            callsTo("/api/v1/auth/me").filter(
                (call) => bearerOf(call) === `Bearer ${tokenB}`,
            ).length,
        ).toBe(applied);
        expect(screen.getByTestId("email").textContent).toBe(PROFILE_B.email);
    });

    // -----------------------------------------------------------------------
    // C -- the reconciliation boundary
    // -----------------------------------------------------------------------

    /**
     * Run the race between a stale `intent` verification and a newer
     * cross-tab event and report what the tab published.
     */
    async function runStaleIntent(resolveOlderFirst: boolean): Promise<{
        afterOlder: string;
        final: string;
    }> {
        const tokenA = tokenFor(PROFILE_A, "tab-a");
        const candidateA = tokenFor(PROFILE_A, "candidate-a");
        const candidateB = tokenFor(PROFILE_A, "candidate-b");
        const profiles = new OrderedProfileGate();

        routes = [
            profiles.route(),
            {
                matcher: (url) => url.endsWith("/api/v1/auth/refresh"),
                handler: () => jsonResponse({ detail: "no refresh available" }, 401),
            },
        ];
        window.localStorage.setItem(ACCESS_TOKEN_KEY, tokenA);
        installFetch();

        renderProvider();
        await flush();
        await act(async () => {
            profiles.gates[0].resolve(PROFILE_A);
            await flush();
        });
        expect(status()).toBe("authenticated");

        // 1. An `intent` arrives: it verifies the canonical candidate.
        window.localStorage.setItem(ACCESS_TOKEN_KEY, candidateA);
        dispatchForeign("intent", { sequence: getAuthSequence() + 10, origin: "tab-intent" });
        await flush();
        expect(profiles.gates.length).toBe(2);

        // 2. A newer cross-tab event updates the canonical candidate.
        window.localStorage.setItem(ACCESS_TOKEN_KEY, candidateB);
        dispatchForeign("token_update", {
            sequence: getAuthSequence() + 20,
            origin: "tab-renewal",
        });
        await flush();
        expect(profiles.gates.length).toBe(3);

        if (resolveOlderFirst) {
            await act(async () => {
                profiles.gates[1].resolve(PROFILE_A);
                await flush();
            });
            const afterOlder = renderedToken();
            await act(async () => {
                profiles.gates[2].resolve(PROFILE_A);
                await flush();
            });
            const final = renderedToken();
            cleanup();
            return { afterOlder, final };
        }

        await act(async () => {
            profiles.gates[2].resolve(PROFILE_A);
            await flush();
        });
        await act(async () => {
            profiles.gates[1].resolve(PROFILE_A);
            await flush();
        });
        const afterOlder = renderedToken();
        const final = renderedToken();
        cleanup();
        return { afterOlder, final };
    }

    it("C: a stale intent verification does not overwrite a newer cross-tab event", async () => {
        const candidateA = tokenFor(PROFILE_A, "candidate-a");
        const candidateB = tokenFor(PROFILE_A, "candidate-b");

        const olderFirst = await runStaleIntent(true);
        const newerFirst = await runStaleIntent(false);

        for (const run of [olderFirst, newerFirst]) {
            // The stale intent did not publish its own candidate.
            expect(run.afterOlder).not.toBe(candidateA);
            // The newest applicable event decides the final state, no
            // matter in which order the profile responses arrived.
            expect(run.final).toBe(candidateB);
        }
    });

    it("C3: an intent whose candidate was replaced in the meantime verifies the canonical candidate instead", async () => {
        const tokenA = tokenFor(PROFILE_A, "tab-a");
        const candidateX = tokenFor(PROFILE_A, "candidate-x");
        const candidateY = tokenFor(PROFILE_A, "candidate-y");
        const profiles = new OrderedProfileGate();

        routes = [
            profiles.route(),
            {
                matcher: (url) => url.endsWith("/api/v1/auth/refresh"),
                handler: () => jsonResponse({ detail: "no refresh available" }, 401),
            },
        ];
        window.localStorage.setItem(ACCESS_TOKEN_KEY, tokenA);
        installFetch();

        renderProvider();
        await flush();
        await act(async () => {
            profiles.gates[0].resolve(PROFILE_A);
            await flush();
        });
        expect(status()).toBe("authenticated");

        // An intent arrives and starts the verification of a candidate.
        window.localStorage.setItem(ACCESS_TOKEN_KEY, candidateX);
        dispatchForeign("intent", { sequence: getAuthSequence() + 10, origin: "tab-intent" });
        await flush();
        expect(profiles.gates.length).toBe(2);

        // Before the profile arrives, the canonical candidate is replaced --
        // without a newer cross-tab event.
        window.localStorage.setItem(ACCESS_TOKEN_KEY, candidateY);

        await act(async () => {
            profiles.gates[1].resolve(PROFILE_A);
            await flush();
        });

        // The stale candidate was not published...
        expect(renderedToken()).not.toBe(candidateX);
        expect(getAuthCredential()?.token).not.toBe(candidateX);

        // ... the canonical candidate was verified instead, so that the tab
        // does not stay in the "loading" state.
        expect(profiles.gates.length).toBe(3);
        await act(async () => {
            profiles.gates[2].resolve(PROFILE_A);
            await flush();
        });
        expect(renderedToken()).toBe(candidateY);
    });

    it("C4: an intent verification is rejected when a newer cross-tab event advanced the epoch", async () => {
        const tokenA = tokenFor(PROFILE_A, "tab-a");
        const candidateY = tokenFor(PROFILE_A, "candidate-y");
        const profiles = new OrderedProfileGate();

        routes = [
            profiles.route(),
            {
                matcher: (url) => url.endsWith("/api/v1/auth/refresh"),
                handler: () => jsonResponse({ detail: "no refresh available" }, 401),
            },
        ];
        window.localStorage.setItem(ACCESS_TOKEN_KEY, tokenA);
        installFetch();

        renderProvider();
        await flush();
        await act(async () => {
            profiles.gates[0].resolve(PROFILE_A);
            await flush();
        });
        expect(status()).toBe("authenticated");

        // Another tab published a token whose event has not been processed
        // yet: the canonical candidate differs from the token of this tab.
        window.localStorage.setItem(ACCESS_TOKEN_KEY, candidateY);

        // An `intent` arrives and starts the verification of that candidate.
        dispatchForeign("intent", { sequence: getAuthSequence() + 10, origin: "tab-intent" });
        await flush();
        expect(profiles.gates.length).toBe(2);

        // A newer cross-tab event arrives and advances the epoch. The
        // canonical candidate does not change, so the freshness of the
        // candidate cannot reject the stale verification -- the epoch has
        // to.
        dispatchForeign("token_update", {
            sequence: getAuthSequence() + 20,
            origin: "tab-renewal",
        });
        await flush();
        expect(profiles.gates.length).toBe(3);

        // The stale intent resolves first.
        await act(async () => {
            profiles.gates[1].resolve(PROFILE_A);
            await flush();
        });

        // The stale intent published nothing.
        expect(renderedToken()).toBe(tokenA);
        expect(getAuthCredential()?.token).toBe(tokenA);

        // The newer event decides the final state.
        await act(async () => {
            profiles.gates[2].resolve(PROFILE_A);
            await flush();
        });
        expect(renderedToken()).toBe(candidateY);
    });

    it("C2: a verified profile is not applied when the canonical candidate was replaced in the meantime", async () => {
        const tokenA = tokenFor(PROFILE_A, "tab-a");
        const candidateX = tokenFor(PROFILE_A, "candidate-x");
        const candidateY = tokenFor(PROFILE_A, "candidate-y");
        const profiles = new OrderedProfileGate();

        routes = [
            profiles.route(),
            {
                matcher: (url) => url.endsWith("/api/v1/auth/refresh"),
                handler: () => jsonResponse({ detail: "no refresh available" }, 401),
            },
        ];
        window.localStorage.setItem(ACCESS_TOKEN_KEY, tokenA);
        installFetch();

        renderProvider();
        await flush();
        await act(async () => {
            profiles.gates[0].resolve(PROFILE_A);
            await flush();
        });
        expect(status()).toBe("authenticated");

        // A cross-tab event starts the verification of a candidate.
        window.localStorage.setItem(ACCESS_TOKEN_KEY, candidateX);
        dispatchForeign("login", { sequence: getAuthSequence() + 10, origin: "tab-x" });
        await flush();
        expect(profiles.gates.length).toBe(2);

        // Before the profile arrives, a newer token is committed.
        window.localStorage.setItem(ACCESS_TOKEN_KEY, candidateY);

        await act(async () => {
            profiles.gates[1].resolve(PROFILE_A);
            await flush();
        });

        // The profile belongs to a token that is no longer the canonical
        // one: it must not be published.
        expect(renderedToken()).not.toBe(candidateX);
        expect(getAuthCredential()?.token).not.toBe(candidateX);
        expect(getStoredAccessToken()).toBe(candidateY);
    });
});
