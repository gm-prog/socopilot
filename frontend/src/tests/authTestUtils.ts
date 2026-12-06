import { vi } from "vitest";
export function createJwt(payload: Record<string, unknown>): string {
    const encode = (value: string) => window.btoa(value).replace(/=+$/, "");
    const header = encode(JSON.stringify({ alg: "HS256", typ: "JWT" }));
    const body = encode(JSON.stringify(payload));
    return `${header}.${body}.signature`;
}

/**
 * The identity an access token is issued for.
 *
 * The backend issues access tokens with the claims `sub` (the user id),
 * `tenant_id` and `role` (see `backend/app/core/security.py`).  A test
 * token that carries these claims can be *bound* to a principal, which is
 * what the authentication layer uses to keep the token of one principal out
 * of the request path of another one.
 */
export interface TestPrincipal {
    id: string;
    tenant_id: string;
    role: string;
}

/**
 * Mint an access token for a principal.
 *
 * @param marker an arbitrary marker that makes the token unique.  It is
 * stored in the `jti` claim, which the authentication layer does not use.
 */
export function createAccessToken(
    principal: TestPrincipal,
    options: { expiresInSeconds?: number; marker?: string } = {},
): string {
    return createJwt({
        exp: Math.floor(Date.now() / 1000) + (options.expiresInSeconds ?? 3600),
        sub: principal.id,
        tenant_id: principal.tenant_id,
        role: principal.role,
        type: "access",
        ...(options.marker ? { jti: options.marker } : {}),
    });
}

export function createExpiringJwt(
    secondsFromNow: number,
    principal: TestPrincipal = { id: "user-1", tenant_id: "tenant-1", role: "analyst" },
): string {
    return createAccessToken(principal, { expiresInSeconds: secondsFromNow });
}

export interface FetchRouteDefinition {
    matcher: (url: string, init: RequestInit | undefined) => boolean;
    handler: (url: string, init: RequestInit | undefined) => Promise<Response>;
}

export function createFetchMock(routes: FetchRouteDefinition[]) {
    return vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url =
            typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
        const route = routes.find((routeDef) => routeDef.matcher(url, init));
        if (!route) {
            throw new Error(`Unexpected fetch call to ${url}`);
        }
        return route.handler(url, init);
    });
}

export async function flushPromises(): Promise<void> {
    await Promise.resolve();
    await Promise.resolve();
}

/**
 * A promise whose settlement the test controls.
 *
 * The authentication lifecycle is asynchronous, so a deterministic test
 * has to be able to decide *when* a response arrives.  A deferred promise
 * is the barrier: the test starts the operation, waits for the request to
 * be sent, performs the competing action and only then releases the
 * response.
 */
export interface Deferred<T> {
    promise: Promise<T>;
    resolve: (value: T) => void;
    reject: (reason: unknown) => void;
}

export function createDeferred<T>(): Deferred<T> {
    let resolve!: (value: T) => void;
    let reject!: (reason: unknown) => void;
    const promise = new Promise<T>((res, rej) => {
        resolve = res;
        reject = rej;
    });
    return { promise, resolve, reject };
}

export function waitForStateChanges(): Promise<void> {
    return new Promise((resolve) => queueMicrotask(resolve));
}
