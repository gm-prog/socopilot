/**
 * M4.1.3 -- cross-tab token isolation and refresh-flight isolation.
 *
 * M4.1.2 ordered the authentication *operations* of a tab.  It did not
 * isolate the *credential* they act with:
 *
 * * the access token lived in a single `localStorage` entry that every tab
 *   read, so a tab sent the token of another tab while it was still
 *   verifying whose identity that token belonged to;
 * * the refresh request was a single module-level promise, so a refresh
 *   that was still in flight when another principal took over could be
 *   joined -- and consumed -- by the new principal;
 * * the sequence that ordered the cross-tab messages was allocated with a
 *   read-modify-write cycle on shared storage, so two messages could carry
 *   the same number and the receiver decided their order by arrival time;
 * * an expired session wiped the whole storage of the origin, including the
 *   state of every other application that runs on it.
 *
 * The tests below drive the real `AuthProvider` and the real API client --
 * only `global.fetch` is replaced -- and use deferred promises as
 * deterministic barriers, so that the exact order of the competing
 * operations is decided by the test and not by the event loop.
 *
 * Every scenario names the defect it pins down:
 *
 *   A  a receiving tab must not use another tab's shared access token
 *      before it verified the incoming identity;
 *   B  a refresh that is still in flight when another principal takes over
 *      must not be consumed by the new principal -- neither its token nor
 *      its "unauthorized" verdict;
 *   C  a request must not be replayed with the token of another principal;
 *   D  two cross-tab messages that carry the same counter must be ordered
 *      deterministically, not by their arrival time;
 *   E  a duplicate delivery of a cross-tab message must be applied once;
 *   F  a delayed cross-tab message that is older than the newest handled
 *      one must be dropped;
 *   G  a local intent and a foreign intent that overlap must resolve to a
 *      single, deterministic identity;
 *   H  an expired session must remove the SOCoPilot-owned state only.
 */

import { act, cleanup, render, screen } from "@testing-library/react";
import React from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AuthProvider, useAuth } from "./context/AuthContext";
import type { AuthContextType } from "./context/AuthContext";
import { fetchWithAuth, getAuthSequence, getStoredAccessToken } from "./api/auth";
import { __resetAuthOperationsForTests } from "./api/authOperation";
import { __resetPrincipalForTests, getPrincipal } from "./store/tenantScope";
import {
    createDeferred,
    createJwt,
    flushPromises,
    type Deferred,
} from "./tests/authTestUtils";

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

/**
 * An access token that is bound to a principal.
 *
 * The backend issues access tokens with the claims `sub` (the user id),
 * `tenant_id` and `role` (see `backend/app/core/security.py`).  The marker
 * makes the tokens of a test distinguishable without changing the identity
 * they belong to.
 */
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
    body: string | undefined;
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
        const call: FetchCall = {
            url,
            headers: { ...headers },
            body: typeof init?.body === "string" ? init.body : undefined,
        };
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

/**
 * A barrier for the profile requests of one bearer token.
 *
 * The gate resolves with the *body* and the route builds a fresh response
 * for every consumer, so that a response that is requested twice cannot be
 * read twice.
 */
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

/**
 * Let every pending continuation of the mocked fetch settle.
 *
 * A macrotask boundary drains the whole microtask queue, so the awaited
 * `response.json()` of the mock is finished as well.
 */
async function flush(): Promise<void> {
    for (let round = 0; round < 3; round += 1) {
        await new Promise((resolve) => setTimeout(resolve, 0));
    }
    await flushPromises();
}

let authApi: AuthContextType | null = null;

function AuthCapture() {
    const auth = useAuth();
    authApi = auth;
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

/**
 * Start an operation without waiting for it.
 *
 * The synchronous part of the operation (the request is sent, the status
 * changes) happens inside `act`, so React flushes it; the rest of the
 * operation continues in the background and is released by the test
 * through the deferred promise it waits for.
 */
function startOperation(action: () => Promise<unknown>): Promise<unknown> {
    let result: Promise<unknown> = Promise.resolve();
    act(() => {
        result = action();
    });
    return result;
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

/** A route set for a tab that has no session at all. */
function noSessionRoutes(): Route[] {
    return [
        {
            matcher: (url) => url.endsWith("/api/v1/auth/refresh"),
            handler: () => jsonResponse({ detail: "no refresh available" }),
        },
    ];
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

// ---------------------------------------------------------------------------

describe("M4.1.3 cross-tab token and refresh isolation", () => {
    beforeEach(() => {
        routes = noSessionRoutes();
        fetchCalls = [];
        authApi = null;
        window.localStorage.clear();
        window.sessionStorage.clear();
        __resetAuthOperationsForTests();
        __resetPrincipalForTests();
        installFetch();
    });

    afterEach(() => {
        cleanup();
        vi.restoreAllMocks();
    });

    // -----------------------------------------------------------------------
    it("A: a receiving tab does not use another tab's shared token before it verified the identity", async () => {
        const tokenA = tokenFor(PROFILE_A, "tab-a");
        const tokenB = tokenFor(PROFILE_B, "tab-b");
        const profiles = new ProfileGate();

        routes = [
            profiles.route(),
            { matcher: (url) => url.endsWith("/api/v1/alerts"), handler: () => jsonResponse({ items: [] }) },
            {
                matcher: (url) => url.endsWith("/api/v1/auth/refresh"),
                handler: () => jsonResponse({ detail: "no refresh available" }),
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
        expect(screen.getByTestId("token").textContent).toBe(tokenA);

        // Another tab logs in as a different user: it publishes its token
        // and tells this tab that something changed.
        window.localStorage.setItem(ACCESS_TOKEN_KEY, tokenB);
        dispatchForeign("login");
        await flush();

        // The identity of the other tab is being verified -- and is not
        // verified yet.
        expect(callsTo("/api/v1/auth/me")).toHaveLength(2);

        // This tab makes a request while the verification is in flight.
        await act(async () => {
            await fetchWithAuth("/api/v1/alerts");
        });

        const request = callsTo("/api/v1/alerts")[0];
        expect(request.headers.Authorization).toBe(`Bearer ${tokenA}`);
        expect(request.headers.Authorization).not.toContain(tokenB);

        // The identity of this tab did not change behind its back.
        expect(getPrincipal()?.userId).toBe(USER_A);
        expect(screen.getByTestId("email").textContent).toBe(PROFILE_A.email);
    });

    // -----------------------------------------------------------------------
    it("B: a refresh that is in flight when another principal takes over is not consumed by the new principal", async () => {
        const tokenA = tokenFor(PROFILE_A, "tab-a");
        const tokenB = tokenFor(PROFILE_B, "tab-b");
        const refreshedA = tokenFor(PROFILE_A, "refreshed-a");
        const refreshedB = tokenFor(PROFILE_B, "refreshed-b");
        const profiles = new ProfileGate();

        // The first refresh is held back; every later refresh answers at
        // once with the token of the principal that is now in charge.
        const firstRefresh = createDeferred<Response>();
        let refreshCalls = 0;

        routes = [
            {
                matcher: (url) => url.endsWith("/api/v1/auth/login"),
                handler: () => jsonResponse({ access_token: tokenB }),
            },
            profiles.route(),
            {
                matcher: (url) => url.endsWith("/api/v1/auth/refresh"),
                handler: () => {
                    refreshCalls += 1;
                    return refreshCalls === 1
                        ? firstRefresh.promise
                        : jsonResponse({ access_token: refreshedB });
                },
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

        // The refresh of the first principal is in flight.
        startOperation(() => authApi!.refreshSession());
        await flush();
        expect(refreshCalls).toBe(1);

        // Another principal takes over while the refresh is in flight.
        startOperation(() => authApi!.login("analyst-b@tenant-b.example", "Password123!"));
        await flush();
        await act(async () => {
            profiles.gateFor(`Bearer ${tokenB}`).resolve(PROFILE_B);
            await flush();
        });
        expect(screen.getByTestId("email").textContent).toBe(PROFILE_B.email);

        // The new principal refreshes as well.
        startOperation(() => authApi!.refreshSession());
        await flush();

        // The stale refresh resolves with the token of the *old* principal.
        await act(async () => {
            firstRefresh.resolve(jsonResponse({ access_token: refreshedA }));
            await flush();
        });

        // The token of the old principal must not be published: the tab
        // acts as the new principal.
        expect(getStoredAccessToken()).toBe(refreshedB);
        expect(screen.getByTestId("token").textContent).toBe(refreshedB);
        expect(getPrincipal()?.userId).toBe(USER_B);
    });

    // -----------------------------------------------------------------------
    it("B2: the unauthorized verdict of a stale refresh does not expire the session of the new principal", async () => {
        const tokenA = tokenFor(PROFILE_A, "tab-a");
        const tokenB = tokenFor(PROFILE_B, "tab-b");
        const refreshedB = tokenFor(PROFILE_B, "refreshed-b");
        const profiles = new ProfileGate();
        const locationMock = mockLocation();

        const firstRefresh = createDeferred<Response>();
        let refreshCalls = 0;

        routes = [
            {
                matcher: (url) => url.endsWith("/api/v1/auth/login"),
                handler: () => jsonResponse({ access_token: tokenB }),
            },
            profiles.route(),
            {
                matcher: (url) => url.endsWith("/api/v1/auth/refresh"),
                handler: () => {
                    refreshCalls += 1;
                    return refreshCalls === 1
                        ? firstRefresh.promise
                        : jsonResponse({ access_token: refreshedB });
                },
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

        startOperation(() => authApi!.refreshSession());
        await flush();
        expect(refreshCalls).toBe(1);

        startOperation(() => authApi!.login("analyst-b@tenant-b.example", "Password123!"));
        await flush();
        await act(async () => {
            profiles.gateFor(`Bearer ${tokenB}`).resolve(PROFILE_B);
            await flush();
        });
        expect(screen.getByTestId("email").textContent).toBe(PROFILE_B.email);

        // The new principal refreshes as well.
        startOperation(() => authApi!.refreshSession());
        await flush();

        // The stale refresh of the old principal is rejected as well.
        await act(async () => {
            firstRefresh.resolve(jsonResponse({ detail: "no refresh available" }, 401));
            await flush();
        });

        // The verdict of the stale refresh says nothing about the session
        // of the new principal: it must not be expired.
        expect(status()).toBe("authenticated");
        expect(screen.getByTestId("email").textContent).toBe(PROFILE_B.email);
        expect(getStoredAccessToken()).toBe(refreshedB);
        expect(locationMock.href).toBe("/dashboard");
    });

    // -----------------------------------------------------------------------
    it("C: a request is not replayed with the token of another principal", async () => {
        const tokenA = tokenFor(PROFILE_A, "tab-a");
        const tokenB = tokenFor(PROFILE_B, "tab-b");
        const profiles = new ProfileGate();

        routes = [
            profiles.route(),
            {
                matcher: (url) => url.endsWith("/api/v1/alerts"),
                handler: () => jsonResponse({ detail: "Unauthorized" }, 401),
            },
            {
                // The shared refresh cookie now belongs to another
                // principal: the refreshed token is *its* token.
                matcher: (url) => url.endsWith("/api/v1/auth/refresh"),
                handler: () => jsonResponse({ access_token: tokenB }),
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

        await act(async () => {
            const response = await fetchWithAuth("/api/v1/alerts");
            expect(response.status).toBe(401);
        });

        // The request was not replayed with the token of the other
        // principal.
        expect(callsTo("/api/v1/alerts")).toHaveLength(1);
        expect(getStoredAccessToken()).toBe(tokenA);
        expect(getPrincipal()?.userId).toBe(USER_A);
    });

    // -----------------------------------------------------------------------
    it("D: two cross-tab messages with the same counter resolve deterministically", async () => {
        const tokenA = tokenFor(PROFILE_A, "tab-a");

        /**
         * Deliver a "login" and a "logout" that carry the same counter, and
         * report the state the tab ends up in.
         */
        async function run(first: "login" | "logout"): Promise<string> {
            const localProfile = new ProfileGate();
            window.localStorage.removeItem(ACCESS_TOKEN_KEY);
            __resetAuthOperationsForTests();
            routes = [
                localProfile.route(),
                {
                    matcher: (url) => url.endsWith("/api/v1/auth/refresh"),
                    handler: () => jsonResponse({ detail: "no refresh available" }),
                },
            ];
            window.localStorage.setItem(ACCESS_TOKEN_KEY, tokenA);
            installFetch();

            renderProvider();
            await flush();
            await act(async () => {
                localProfile.gateFor(`Bearer ${tokenA}`).resolve(PROFILE_A);
                await flush();
            });
            expect(status()).toBe("authenticated");

            // Both messages carry the same counter; only their origin
            // differs.
            const sequence = getAuthSequence() + 10;
            const login = { action: "login", sequence, origin: "tab-alpha" };
            const logout = { action: "logout", sequence, origin: "tab-omega" };

            if (first === "login") {
                dispatchForeign(login.action, { sequence: login.sequence, origin: login.origin });
                dispatchForeign(logout.action, { sequence: logout.sequence, origin: logout.origin });
            } else {
                dispatchForeign(logout.action, { sequence: logout.sequence, origin: logout.origin });
                dispatchForeign(login.action, { sequence: login.sequence, origin: login.origin });
            }
            await flush();
            await act(async () => {
                localProfile.gateFor(`Bearer ${tokenA}`).resolve(PROFILE_A);
                await flush();
            });

            const result = status();
            cleanup();
            return result;
        }

        const loginFirst = await run("login");
        const logoutFirst = await run("logout");

        // The order in which the two messages arrive does not decide which
        // one wins: the origin breaks the tie.
        expect(loginFirst).toBe(logoutFirst);
        expect(loginFirst).toBe("unauthenticated");
    });

    // -----------------------------------------------------------------------
    it("E: a duplicate delivery of a cross-tab message is applied once", async () => {
        const tokenA = tokenFor(PROFILE_A, "tab-a");
        const tokenB = tokenFor(PROFILE_B, "tab-b");
        const profiles = new ProfileGate();

        routes = [
            profiles.route(),
            {
                matcher: (url) => url.endsWith("/api/v1/auth/refresh"),
                handler: () => jsonResponse({ detail: "no refresh available" }),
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
        expect(callsTo("/api/v1/auth/me")).toHaveLength(1);

        // Another tab publishes a new identity; the same message is
        // delivered twice.
        window.localStorage.setItem(ACCESS_TOKEN_KEY, tokenB);
        const message = foreignMessage("login");
        act(() => {
            window.dispatchEvent(message);
        });
        act(() => {
            window.dispatchEvent(message);
        });
        await flush();

        // The identity is verified once, not twice.
        expect(callsTo("/api/v1/auth/me")).toHaveLength(2);
    });

    // -----------------------------------------------------------------------
    it("F: a delayed cross-tab message that is older than the newest one is dropped", async () => {
        const tokenA = tokenFor(PROFILE_A, "tab-a");
        const tokenB = tokenFor(PROFILE_B, "tab-b");
        const tokenC = tokenFor(PROFILE_B, "tab-c");
        const profiles = new OrderedProfileGate();

        routes = [
            profiles.route(),
            {
                matcher: (url) => url.endsWith("/api/v1/auth/refresh"),
                handler: () => jsonResponse({ detail: "no refresh available" }),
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
        expect(callsTo("/api/v1/auth/me")).toHaveLength(1);

        // A newer message is handled first.
        const newer = getAuthSequence() + 10;
        window.localStorage.setItem(ACCESS_TOKEN_KEY, tokenC);
        dispatchForeign("login", { sequence: newer, origin: "tab-new" });
        await flush();
        await act(async () => {
            profiles.gates[profiles.gates.length - 1].resolve(PROFILE_B);
            await flush();
        });
        expect(callsTo("/api/v1/auth/me")).toHaveLength(2);
        expect(screen.getByTestId("token").textContent).toBe(tokenC);

        // The delayed, older message arrives afterwards.
        window.localStorage.setItem(ACCESS_TOKEN_KEY, tokenB);
        dispatchForeign("login", { sequence: newer - 1, origin: "tab-old" });
        await flush();

        // It must not be applied: it describes an operation that a newer
        // one has replaced.
        expect(callsTo("/api/v1/auth/me")).toHaveLength(2);
        expect(screen.getByTestId("token").textContent).toBe(tokenC);
    });

    // -----------------------------------------------------------------------
    it("G: a local intent and a foreign intent that overlap resolve to one deterministic identity", async () => {
        const tokenA1 = tokenFor(PROFILE_A, "tab-a-1");
        const tokenA2 = tokenFor(PROFILE_A, "tab-a-2");
        const tokenB = tokenFor(PROFILE_B, "tab-b");

        /**
         * Run the race between a local login and a foreign login and report
         * the identity the tab ends up with.
         *
         * The foreign message is *newer* than the local intent: it was
         * created after the local login had started.  Whichever way the two
         * responses arrive, the outcome has to be the same.
         */
        async function run(localFirst: boolean): Promise<string> {
            const localLogin = createDeferred<Response>();
            const profiles = new ProfileGate();

            window.localStorage.removeItem(ACCESS_TOKEN_KEY);
            __resetAuthOperationsForTests();
            routes = [
                {
                    matcher: (url) => url.endsWith("/api/v1/auth/login"),
                    handler: () => localLogin.promise,
                },
                profiles.route(),
                {
                    matcher: (url) => url.endsWith("/api/v1/auth/refresh"),
                    handler: () => jsonResponse({ detail: "no refresh available" }),
                },
            ];
            window.localStorage.setItem(ACCESS_TOKEN_KEY, tokenA1);
            installFetch();

            renderProvider();
            await flush();
            await act(async () => {
                profiles.gateFor(`Bearer ${tokenA1}`).resolve(PROFILE_A);
                await flush();
            });
            expect(status()).toBe("authenticated");

            // The local intent: this tab logs in as another user.
            startOperation(() => authApi!.login("analyst-b@tenant-b.example", "Password123!"));
            await flush();

            // The foreign intent: another tab publishes a renewed token of
            // the identity this tab already acts as.
            window.localStorage.setItem(ACCESS_TOKEN_KEY, tokenA2);
            dispatchForeign("login", { sequence: getAuthSequence() + 10, origin: "tab-foreign" });
            await flush();

            if (localFirst) {
                // The local login completes first.
                await act(async () => {
                    localLogin.resolve(jsonResponse({ access_token: tokenB }));
                    await flush();
                });
                await act(async () => {
                    profiles.gateFor(`Bearer ${tokenB}`).resolve(PROFILE_B);
                    await flush();
                });
                await act(async () => {
                    profiles.gateFor(`Bearer ${tokenA2}`).resolve(PROFILE_A);
                    await flush();
                });
            } else {
                // The foreign verification completes first.
                await act(async () => {
                    profiles.gateFor(`Bearer ${tokenA2}`).resolve(PROFILE_A);
                    await flush();
                });
                await act(async () => {
                    localLogin.resolve(jsonResponse({ access_token: tokenB }));
                    await flush();
                });
                await act(async () => {
                    profiles.gateFor(`Bearer ${tokenB}`).resolve(PROFILE_B);
                    await flush();
                });
            }

            const result = screen.getByTestId("email").textContent ?? "";
            cleanup();
            return result;
        }

        const localFirst = await run(true);
        const foreignFirst = await run(false);

        // The two races are concurrent: the tab must not end up with two
        // different identities, and the order in which the responses arrive
        // must not decide the outcome.
        expect(localFirst).toBe(foreignFirst);
        expect(foreignFirst).toBe(PROFILE_A.email);
    });

    // -----------------------------------------------------------------------
    it("H: an expired session removes the SOCoPilot-owned state only", async () => {
        const tokenA = tokenFor(PROFILE_A, "tab-a");
        const profiles = new ProfileGate();
        const locationMock = mockLocation();

        routes = [
            profiles.route(),
            {
                matcher: (url) => url.endsWith("/api/v1/alerts"),
                handler: () => jsonResponse({ detail: "Unauthorized" }, 401),
            },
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
            profiles.gateFor(`Bearer ${tokenA}`).resolve(PROFILE_A);
            await flush();
        });
        expect(status()).toBe("authenticated");

        // The state of other applications that share the origin.
        window.localStorage.setItem("another-app-setting", "keep-me");
        window.sessionStorage.setItem("another-app-session", "keep-me");

        await act(async () => {
            const response = await fetchWithAuth("/api/v1/alerts");
            expect(response.status).toBe(401);
        });

        // The authentication state of SOCoPilot is gone...
        expect(window.localStorage.getItem(ACCESS_TOKEN_KEY)).toBeNull();
        expect(window.localStorage.getItem(AUTH_BROADCAST_KEY)).toBeNull();
        // ... except the ordering metadata: the sequence counter is not a
        // credential, and removing it would let a tab that is loaded
        // afterwards allocate a sequence that is older than the high-water
        // mark of the tabs that are already running.
        expect(window.localStorage.getItem(AUTH_SEQUENCE_KEY)).not.toBeNull();
        // ... the state of the other applications is not.
        expect(window.localStorage.getItem("another-app-setting")).toBe("keep-me");
        expect(window.sessionStorage.getItem("another-app-session")).toBe("keep-me");
        expect(locationMock.href).toBe("/login");
    });
});
