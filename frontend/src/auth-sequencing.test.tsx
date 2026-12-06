/**
 * M4.1.2 -- authentication operation sequencing.
 *
 * The authentication lifecycle is asynchronous.  A login, a session
 * restoration, a token refresh, a logout and a cross-tab event all start a
 * request and finish later, and several of them can be in flight at the
 * same time.  These tests drive the real `AuthProvider` and the real API
 * client -- only `global.fetch` is replaced -- and use deferred promises as
 * deterministic barriers, so that the exact order of the competing
 * operations is decided by the test and not by the event loop.
 *
 * Every scenario names the defect it pins down:
 *
 *   A  a session restoration that resolves after a logout must not
 *      resurrect the session;
 *   B  a token refresh that resolves after a logout must not publish a
 *      token and must not re-authenticate;
 *   C  when two logins overlap, the newer one wins even if the older
 *      response arrives last;
 *   D  a login that fails after a newer login succeeded must not log the
 *      newer session out;
 *   E  the local logout must not wait for the server request;
 *   F  a request of a superseded identity must not be retried with the
 *      token of a newer identity;
 *   G  a cross-tab profile response that was superseded must not publish
 *      an identity;
 *   G2 a superseded cross-tab message must not publish an outdated token;
 *   G3 a cross-tab identity change supersedes the in-flight work of the
 *      tab that receives it;
 *   H  a refresh of the same principal must keep the tenant-scoped state;
 *   I  concurrent refresh callers share a single refresh request;
 *   J  a same-tab message must not re-verify the identity, and a message
 *      must never carry a credential;
 *   K  a login publishes the access token only after the profile has been
 *      verified.
 */

import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import React from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AuthProvider, useAuth } from "./context/AuthContext";
import type { AuthContextType } from "./context/AuthContext";
import { fetchWithAuth, getStoredAccessToken } from "./api/auth";
import { useAlertStore } from "./store/alertStore";
import {
    __resetPrincipalForTests,
    getPrincipal,
    getPrincipalGeneration,
} from "./store/tenantScope";
import {
    createAccessToken,
    createDeferred,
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

/**
 * Mint an access token for a principal.
 *
 * The token carries the claims the backend issues (`sub`, `tenant_id`,
 * `role`), so that the authentication layer can bind it to the identity it
 * was verified for.  The marker keeps the tokens of a test distinguishable.
 */
function tokenFor(
    marker: string,
    profile: { id: string; tenant_id: string; role: string } = PROFILE_A,
): string {
    return createAccessToken(profile, { marker });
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

/** The `Authorization` header value the API layer sends for a token. */
function bearerToken(token: string): string {
    return `Bearer ${token}`;
}

/**
 * A barrier for the profile requests of one bearer token.
 *
 * The gate resolves with the *body* and the route builds a fresh response
 * for every consumer, so that a response that is requested twice (the old
 * cross-tab handler verified the identity a second time) cannot be read
 * twice.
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
 * changed and the order in which it changed.  The sequence is taken from
 * the shared counter so that the message is ordered against the messages
 * this tab publishes itself.
 */
function foreignMessage(
    action: string,
    extra: Record<string, unknown> = {},
): StorageEvent {
    const raw = window.localStorage.getItem(AUTH_SEQUENCE_KEY);
    const current = raw ? Number.parseInt(raw, 10) : 0;
    const sequence = (Number.isFinite(current) ? current : 0) + 1;
    window.localStorage.setItem(AUTH_SEQUENCE_KEY, String(sequence));
    const message = {
        action,
        sequence,
        origin: "another-tab",
        timestamp: Date.now(),
        ...extra,
    };
    return new StorageEvent("storage", {
        key: AUTH_BROADCAST_KEY,
        newValue: JSON.stringify(message),
        storageArea: window.localStorage,
    });
}

function dispatchForeign(action: string, extra: Record<string, unknown> = {}) {
    act(() => {
        window.dispatchEvent(foreignMessage(action, extra));
    });
}

/** The route set of a tab that has no session at all. */
function noSessionRoutes(): Route[] {
    return [
        {
            matcher: (url) => url.endsWith("/api/v1/auth/refresh"),
            handler: () => jsonResponse({ detail: "no refresh available" }),
        },
    ];
}

// ---------------------------------------------------------------------------

describe("M4.1.2 authentication operation sequencing", () => {
    beforeEach(() => {
        routes = noSessionRoutes();
        fetchCalls = [];
        authApi = null;
        window.localStorage.clear();
        window.sessionStorage.clear();
        __resetPrincipalForTests();
        useAlertStore.setState({ selectedAlertId: null });
        installFetch();
    });

    afterEach(() => {
        cleanup();
        vi.restoreAllMocks();
    });

    // -----------------------------------------------------------------------
    it("A: a restoration that resolves after a logout does not resurrect the session", async () => {
        const profile = createDeferred<Response>();
        routes = [
            { matcher: (url) => url.endsWith("/api/v1/auth/me"), handler: () => profile.promise },
            { matcher: (url) => url.endsWith("/api/v1/auth/logout"), handler: () => jsonResponse({}) },
        ];
        window.localStorage.setItem(ACCESS_TOKEN_KEY, tokenFor("restored"));
        installFetch();

        renderProvider();
        await flush();

        // The restoration is waiting for the profile of the stored token.
        expect(callsTo("/api/v1/auth/me")).toHaveLength(1);

        await act(async () => {
            await authApi!.logout();
        });
        expect(status()).toBe("unauthenticated");

        // The stale profile arrives after the logout.
        await act(async () => {
            profile.resolve(jsonResponse(PROFILE_A));
            await flush();
        });

        expect(status()).toBe("unauthenticated");
        expect(screen.getByTestId("email").textContent).toBe("");
        expect(getStoredAccessToken()).toBeNull();
    });

    // -----------------------------------------------------------------------
    it("B: a refresh that resolves after a logout publishes no token and re-authenticates nobody", async () => {
        const refresh = createDeferred<Response>();
        let refreshCalls = 0;
        routes = [
            {
                matcher: (url) => url.endsWith("/api/v1/auth/refresh"),
                handler: () => {
                    refreshCalls += 1;
                    return refresh.promise;
                },
            },
            { matcher: (url) => url.endsWith("/api/v1/auth/me"), handler: () => jsonResponse(PROFILE_A) },
            { matcher: (url) => url.endsWith("/api/v1/auth/logout"), handler: () => jsonResponse({}) },
        ];
        window.localStorage.setItem(ACCESS_TOKEN_KEY, tokenFor("initial"));
        installFetch();

        renderProvider();
        await waitFor(() => expect(status()).toBe("authenticated"));

        // A refresh is in flight.
        startOperation(() => authApi!.refreshSession());
        await flush();
        expect(refreshCalls).toBe(1);

        // The user logs out while the refresh is in flight.
        await act(async () => {
            await authApi!.logout();
        });
        expect(status()).toBe("unauthenticated");
        expect(getStoredAccessToken()).toBeNull();

        // The stale refresh resolves.
        await act(async () => {
            refresh.resolve(jsonResponse({ access_token: tokenFor("stale-refresh") }));
            await flush();
        });

        expect(status()).toBe("unauthenticated");
        expect(getStoredAccessToken()).toBeNull();
        expect(screen.getByTestId("email").textContent).toBe("");
    });

    // -----------------------------------------------------------------------
    it("C: when two logins overlap the newer one wins, even if the older response arrives last", async () => {
        const loginA: Deferred<Response> = createDeferred<Response>();
        const loginB: Deferred<Response> = createDeferred<Response>();
        const profiles = new ProfileGate();
        const tokenA = tokenFor("login-a", PROFILE_A);
        const tokenB = tokenFor("login-b", PROFILE_B);

        routes = [
            {
                matcher: (url) => url.endsWith("/api/v1/auth/login"),
                handler: (_url, call) =>
                    (call.body ?? "").includes("analyst-a@") ? loginA.promise : loginB.promise,
            },
            profiles.route(),
            {
                matcher: (url) => url.endsWith("/api/v1/auth/refresh"),
                handler: () => jsonResponse({ detail: "no refresh available" }),
            },
        ];
        installFetch();

        renderProvider();
        await flush();

        startOperation(() => authApi!.login("analyst-a@tenant-a.example", "Password123!"));
        await flush();
        startOperation(() => authApi!.login("analyst-b@tenant-b.example", "Password123!"));
        await flush();
        expect(callsTo("/api/v1/auth/login")).toHaveLength(2);

        // The newer login completes first.
        await act(async () => {
            loginB.resolve(jsonResponse({ access_token: tokenB }));
            await flush();
        });
        await act(async () => {
            profiles.gateFor(bearerToken(tokenB)).resolve(PROFILE_B);
            await flush();
        });
        expect(status()).toBe("authenticated");
        expect(screen.getByTestId("email").textContent).toBe(PROFILE_B.email);

        // The older login completes afterwards.
        await act(async () => {
            loginA.resolve(jsonResponse({ access_token: tokenA }));
            await flush();
        });
        await act(async () => {
            profiles.gateFor(bearerToken(tokenA)).resolve(PROFILE_A);
            await flush();
        });

        // The newer login is still the published one.
        expect(screen.getByTestId("email").textContent).toBe(PROFILE_B.email);
        expect(screen.getByTestId("token").textContent).toBe(tokenB);
        expect(getStoredAccessToken()).toBe(tokenB);
    });

    // -----------------------------------------------------------------------
    it("D: a login that fails after a newer login succeeded does not log the newer session out", async () => {
        const loginA: Deferred<Response> = createDeferred<Response>();
        const loginB: Deferred<Response> = createDeferred<Response>();
        const profiles = new ProfileGate();
        const tokenA = tokenFor("login-a", PROFILE_A);
        const tokenB = tokenFor("login-b", PROFILE_B);

        routes = [
            {
                matcher: (url) => url.endsWith("/api/v1/auth/login"),
                handler: (_url, call) =>
                    (call.body ?? "").includes("analyst-a@") ? loginA.promise : loginB.promise,
            },
            profiles.route(),
            {
                matcher: (url) => url.endsWith("/api/v1/auth/refresh"),
                handler: () => jsonResponse({ detail: "no refresh available" }),
            },
        ];
        installFetch();

        renderProvider();
        await flush();

        startOperation(() => authApi!.login("analyst-a@tenant-a.example", "Password123!"));
        await flush();
        startOperation(() => authApi!.login("analyst-b@tenant-b.example", "Password123!"));
        await flush();

        // The newer login succeeds.
        await act(async () => {
            loginB.resolve(jsonResponse({ access_token: tokenB }));
            await flush();
        });
        await act(async () => {
            profiles.gateFor(bearerToken(tokenB)).resolve(PROFILE_B);
            await flush();
        });
        expect(status()).toBe("authenticated");
        expect(screen.getByTestId("email").textContent).toBe(PROFILE_B.email);

        // The older login fails: its profile cannot be verified.
        await act(async () => {
            loginA.resolve(jsonResponse({ access_token: tokenA }));
            await flush();
        });
        await act(async () => {
            profiles.gateFor(bearerToken(tokenA)).resolve({ detail: "Unauthorized" });
            await flush();
        });

        // The newer session is untouched.
        expect(status()).toBe("authenticated");
        expect(screen.getByTestId("email").textContent).toBe(PROFILE_B.email);
        expect(getStoredAccessToken()).toBe(tokenB);
    });

    // -----------------------------------------------------------------------
    it("E: the local logout does not wait for the server request", async () => {
        const logout = createDeferred<Response>();
        routes = [
            { matcher: (url) => url.endsWith("/api/v1/auth/me"), handler: () => jsonResponse(PROFILE_A) },
            { matcher: (url) => url.endsWith("/api/v1/auth/logout"), handler: () => logout.promise },
        ];
        window.localStorage.setItem(ACCESS_TOKEN_KEY, tokenFor("initial"));
        installFetch();

        renderProvider();
        await waitFor(() => expect(status()).toBe("authenticated"));

        // The logout request never settles: the local session must be
        // closed anyway.
        act(() => {
            void authApi!.logout();
        });

        expect(status()).toBe("unauthenticated");
        expect(getStoredAccessToken()).toBeNull();
        expect(getPrincipal()).toBeNull();

        await act(async () => {
            logout.resolve(jsonResponse({}));
            await flush();
        });
        expect(status()).toBe("unauthenticated");
    });

    // -----------------------------------------------------------------------
    it("F: a request of a superseded identity is not retried with a newer identity's token", async () => {
        const alert = createDeferred<Response>();
        const refresh = createDeferred<Response>();
        routes = [
            { matcher: (url) => url.endsWith("/api/v1/alerts"), handler: () => alert.promise },
            { matcher: (url) => url.endsWith("/api/v1/auth/refresh"), handler: () => refresh.promise },
            {
                matcher: (url) => url.endsWith("/api/v1/auth/login"),
                handler: () => jsonResponse({ access_token: tokenFor("login-b", PROFILE_B) }),
            },
            { matcher: (url) => url.endsWith("/api/v1/auth/me"), handler: () => jsonResponse(PROFILE_B) },
        ];
        installFetch();

        renderProvider();
        await flush();

        const pending = fetchWithAuth("/api/v1/alerts");
        await flush();
        expect(callsTo("/api/v1/alerts")).toHaveLength(1);

        // The request is answered with 401; the retry needs a new token.
        await act(async () => {
            alert.resolve(jsonResponse({ detail: "Unauthorized" }, 401));
            await flush();
        });

        // Meanwhile another principal signs in.
        await act(async () => {
            await authApi!.login("analyst-b@tenant-b.example", "Password123!");
        });
        expect(screen.getByTestId("email").textContent).toBe(PROFILE_B.email);

        // The refresh of the superseded request resolves.
        await act(async () => {
            refresh.resolve(jsonResponse({ access_token: tokenFor("refreshed", PROFILE_B) }));
            await flush();
        });

        const response = await pending;
        expect(response.status).toBe(401);
        // The request was not replayed -- neither with the newer principal's
        // token nor at all.
        expect(callsTo("/api/v1/alerts")).toHaveLength(1);
    });

    // -----------------------------------------------------------------------
    it("G: a superseded cross-tab profile response does not publish an identity", async () => {
        const profiles = new OrderedProfileGate();

        routes = [
            profiles.route(),
            {
                matcher: (url) => url.endsWith("/api/v1/auth/refresh"),
                handler: () => jsonResponse({ detail: "no refresh available" }),
            },
        ];
        installFetch();

        renderProvider();
        await waitFor(() => expect(status()).toBe("unauthenticated"));

        // Another tab publishes a token.
        window.localStorage.setItem(ACCESS_TOKEN_KEY, tokenFor("canonical"));
        dispatchForeign("login");
        await flush();
        expect(callsTo("/api/v1/auth/me")).toHaveLength(1);

        // A newer message from the same tab arrives before the first
        // profile response.
        dispatchForeign("login");
        await flush();
        expect(callsTo("/api/v1/auth/me")).toHaveLength(2);

        // The newer message wins.
        await act(async () => {
            profiles.gates[1].resolve(PROFILE_B);
            await flush();
        });
        expect(status()).toBe("authenticated");
        expect(screen.getByTestId("email").textContent).toBe(PROFILE_B.email);

        // The superseded response arrives afterwards.
        await act(async () => {
            profiles.gates[0].resolve(PROFILE_A);
            await flush();
        });

        expect(status()).toBe("authenticated");
        expect(screen.getByTestId("email").textContent).toBe(PROFILE_B.email);
    });

    // -----------------------------------------------------------------------
    it("G2: a superseded cross-tab message cannot publish an outdated token", async () => {
        const token1 = tokenFor("cross-tab-1");
        const token2 = tokenFor("cross-tab-2");
        const token3 = tokenFor("cross-tab-3");
        const profiles = new OrderedProfileGate();

        routes = [
            profiles.route(),
            {
                matcher: (url) => url.endsWith("/api/v1/auth/refresh"),
                handler: () => jsonResponse({ detail: "no refresh available" }),
            },
        ];
        window.localStorage.setItem(ACCESS_TOKEN_KEY, token1);
        installFetch();

        renderProvider();
        await flush();
        await act(async () => {
            profiles.gates[0].resolve(PROFILE_A);
            await flush();
        });
        expect(status()).toBe("authenticated");
        expect(screen.getByTestId("token").textContent).toBe(token1);

        // Another tab renews the token twice.
        window.localStorage.setItem(ACCESS_TOKEN_KEY, token2);
        dispatchForeign("token_update");
        await flush();
        window.localStorage.setItem(ACCESS_TOKEN_KEY, token3);
        dispatchForeign("token_update");
        await flush();
        expect(callsTo("/api/v1/auth/me")).toHaveLength(3);

        // The newer message wins.
        await act(async () => {
            profiles.gates[2].resolve(PROFILE_A);
            await flush();
        });
        expect(screen.getByTestId("token").textContent).toBe(token3);

        // The superseded message arrives afterwards. It must not publish
        // the token that was current when it was sent.
        await act(async () => {
            profiles.gates[1].resolve(PROFILE_A);
            await flush();
        });
        expect(screen.getByTestId("token").textContent).toBe(token3);
        expect(getStoredAccessToken()).toBe(token3);
    });

    // -----------------------------------------------------------------------
    it("G3: a cross-tab identity change supersedes the in-flight work of this tab", async () => {
        const profiles = new OrderedProfileGate();

        routes = [
            profiles.route(),
            {
                matcher: (url) => url.endsWith("/api/v1/auth/refresh"),
                handler: () => jsonResponse({ detail: "no refresh available" }),
            },
        ];
        window.localStorage.setItem(ACCESS_TOKEN_KEY, tokenFor("local-restoration"));
        installFetch();

        renderProvider();
        await flush();

        // The restoration of this tab is in flight.
        expect(callsTo("/api/v1/auth/me")).toHaveLength(1);

        // Another tab establishes a different identity.
        window.localStorage.setItem(ACCESS_TOKEN_KEY, tokenFor("foreign"));
        dispatchForeign("login");
        await flush();
        expect(callsTo("/api/v1/auth/me")).toHaveLength(2);

        // The foreign identity is verified first.
        await act(async () => {
            profiles.gates[1].resolve(PROFILE_B);
            await flush();
        });
        expect(screen.getByTestId("email").textContent).toBe(PROFILE_B.email);

        // The local restoration answers afterwards: it belongs to a
        // superseded identity and must not publish it.
        await act(async () => {
            profiles.gates[0].resolve(PROFILE_A);
            await flush();
        });
        expect(screen.getByTestId("email").textContent).toBe(PROFILE_B.email);
        expect(status()).toBe("authenticated");
    });

    // -----------------------------------------------------------------------
    it("K: a login publishes the access token only after the profile is verified", async () => {
        const profiles = new ProfileGate();
        const token = tokenFor("unverified");
        routes = [
            {
                matcher: (url) => url.endsWith("/api/v1/auth/login"),
                handler: () => jsonResponse({ access_token: token }),
            },
            profiles.route(),
            {
                matcher: (url) => url.endsWith("/api/v1/auth/refresh"),
                handler: () => jsonResponse({ detail: "no refresh available" }),
            },
        ];
        installFetch();

        renderProvider();
        await flush();

        startOperation(() => authApi!.login("analyst-a@tenant-a.example", "Password123!"));
        await flush();

        // The credentials were accepted, but the identity is not verified
        // yet: the token must not be visible -- neither in the storage nor
        // in the other tabs.
        expect(callsTo("/api/v1/auth/login")).toHaveLength(1);
        expect(getStoredAccessToken()).toBeNull();
        expect(status()).not.toBe("authenticated");

        // The profile is verified: only now does the token become visible.
        await act(async () => {
            profiles.gateFor(bearerToken(token)).resolve(PROFILE_A);
            await flush();
        });
        expect(getStoredAccessToken()).toBe(token);
        expect(status()).toBe("authenticated");
    });

    // -----------------------------------------------------------------------
    it("H: a refresh of the same principal keeps the tenant-scoped state", async () => {
        routes = [
            {
                matcher: (url) => url.endsWith("/api/v1/auth/login"),
                handler: () => jsonResponse({ access_token: tokenFor("login-a") }),
            },
            { matcher: (url) => url.endsWith("/api/v1/auth/me"), handler: () => jsonResponse(PROFILE_A) },
            {
                matcher: (url) => url.endsWith("/api/v1/auth/refresh"),
                handler: () => jsonResponse({ access_token: tokenFor("refreshed") }),
            },
        ];
        installFetch();

        renderProvider();
        await flush();

        await act(async () => {
            await authApi!.login("analyst-a@tenant-a.example", "Password123!");
        });
        expect(status()).toBe("authenticated");

        act(() => {
            useAlertStore.setState({ selectedAlertId: "11111111-1111-4111-8111-111111111111" });
        });
        const generation = getPrincipalGeneration();

        await act(async () => {
            await authApi!.refreshSession();
        });

        // The principal did not change: the workspace survives.
        expect(status()).toBe("authenticated");
        expect(screen.getByTestId("email").textContent).toBe(PROFILE_A.email);
        expect(getPrincipalGeneration()).toBe(generation);
        expect(useAlertStore.getState().selectedAlertId).toBe("11111111-1111-4111-8111-111111111111");
    });

    // -----------------------------------------------------------------------
    it("I: concurrent refresh callers share a single refresh request", async () => {
        let refreshCalls = 0;
        routes = [
            {
                matcher: (url) => url.endsWith("/api/v1/auth/refresh"),
                handler: () => {
                    refreshCalls += 1;
                    return jsonResponse({ access_token: tokenFor("refreshed") });
                },
            },
            {
                matcher: (url) => url.endsWith("/api/v1/alerts"),
                handler: () => jsonResponse({ detail: "Unauthorized" }, 401),
            },
        ];
        installFetch();

        const first = fetchWithAuth("/api/v1/alerts");
        const second = fetchWithAuth("/api/v1/alerts");
        await act(async () => {
            await Promise.all([first, second]);
        });

        // One refresh request: the two callers shared it.
        expect(refreshCalls).toBe(1);
        // Neither caller replayed its request with the refreshed token.
        // The callers act as nobody, and a token whose identity was never
        // verified may not be used for a request (M4.1.4).
        expect(callsTo("/api/v1/alerts")).toHaveLength(2);
    });

    // -----------------------------------------------------------------------
    it("J: a same-tab message does not re-verify the identity and carries no credential", async () => {
        const canonical = tokenFor("canonical");
        let refreshCalls = 0;
        routes = [
            {
                matcher: (url) => url.endsWith("/api/v1/auth/login"),
                handler: () => jsonResponse({ access_token: tokenFor("login-a") }),
            },
            { matcher: (url) => url.endsWith("/api/v1/auth/me"), handler: () => jsonResponse(PROFILE_A) },
            {
                matcher: (url) => url.endsWith("/api/v1/auth/refresh"),
                handler: () => {
                    refreshCalls += 1;
                    // The restoration on mount has no session to renew; the
                    // later renewal does.
                    return refreshCalls === 1
                        ? jsonResponse({ detail: "no refresh available" })
                        : jsonResponse({ access_token: tokenFor("refreshed") });
                },
            },
        ];
        installFetch();

        renderProvider();
        await flush();

        await act(async () => {
            await authApi!.login("analyst-a@tenant-a.example", "Password123!");
        });
        const profileCalls = callsTo("/api/v1/auth/me").length;
        expect(profileCalls).toBe(1);

        // The renewal that this tab performs itself must not make the tab
        // verify its own identity again.
        await act(async () => {
            await authApi!.refreshSession();
        });
        expect(callsTo("/api/v1/auth/me")).toHaveLength(profileCalls);
        expect(status()).toBe("authenticated");

        // A message of another tab never carries a credential: the identity
        // is read from the canonical storage, never from the message.
        window.localStorage.setItem(ACCESS_TOKEN_KEY, canonical);
        dispatchForeign("login", { access_token: "attacker-supplied-token" });
        await waitFor(() =>
            expect(screen.getByTestId("token").textContent).toBe(canonical),
        );
        expect(screen.getByTestId("token").textContent).not.toBe("attacker-supplied-token");
        expect(getStoredAccessToken()).toBe(canonical);
    });
});
