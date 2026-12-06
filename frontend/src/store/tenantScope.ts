/**
 * Principal-scoped state lifecycle.
 *
 * Why this module exists
 * ----------------------
 * The alert workspace (queue, detail drawer, assignee list, audit trail) is
 * global Zustand state.  A global store survives a logout, so without an
 * explicit lifecycle the next authenticated user of the same browser can
 * inherit the previous user's tenant data: the selected alert id, the
 * loaded detail, the analyst notes, the raw payload and the cached
 * assignee list are all still there.
 *
 * The backend tenant boundary is not enough: it answers "404" for a
 * foreign alert, but the *frontend* would still be holding -- and could
 * still render -- the previous tenant's data.
 *
 * This module is the single place where an identity transition is
 * announced.  It owns:
 *
 * * the identity of the current principal (``tenant_id`` + user id +
 *   role);
 * * a monotonic **principal generation** that every asynchronous store
 *   operation captures when it starts and re-checks when it resolves, so a
 *   response that belongs to a superseded principal can never repopulate
 *   the store;
 * * a registry of resetters, so a store can clear its tenant-scoped state
 *   without the authentication layer knowing anything about that store.
 *
 * Dependency direction
 * --------------------
 * `AuthContext` imports **this** module, never the Zustand store, and
 * `alertStore` imports **this** module too.  There is therefore no import
 * edge between the authentication context and the store in either
 * direction, which makes a circular dependency impossible by construction.
 */

/** The identity a tenant-scoped cache belongs to. */
export interface PrincipalIdentity {
  /** Tenant the principal belongs to. */
  tenantId: string;
  /** Stable id of the authenticated user. */
  userId: string;
  /**
   * Role of the principal. It is part of the cache identity because it
   * decides which controls may be offered: a cache built for an `analyst`
   * must not be reused for a `readonly` user of the same tenant.
   */
  role: string;
}

/**
 * Stable cache key for a principal.
 *
 * The separator is a character that cannot appear in a UUID or a role
 * name, so two different identities can never produce the same key.
 */
export function principalKey(principal: PrincipalIdentity): string {
  return `${principal.tenantId}\u0000${principal.userId}\u0000${principal.role}`;
}

/** Resets the tenant-scoped state of one store. */
export type TenantScopedResetter = (principal: PrincipalIdentity | null) => void;

const resetters = new Set<TenantScopedResetter>();

let currentPrincipal: PrincipalIdentity | null = null;
let currentGeneration = 0;

/** The principal the tenant-scoped state currently belongs to. */
export function getPrincipal(): PrincipalIdentity | null {
  return currentPrincipal;
}

/**
 * The current principal generation.
 *
 * Every asynchronous store operation captures this value when it starts
 * and compares it again when it resolves.  A mismatch means the principal
 * changed while the request was in flight and the response must be
 * discarded.
 */
export function getPrincipalGeneration(): number {
  return currentGeneration;
}

/**
 * Register a store's tenant-scoped reset handler.
 *
 * Returns an unsubscribe function. Registration happens at module load of
 * the owning store, so the handler is in place before the first identity
 * transition can happen.
 */
export function registerTenantScopedReset(
  resetter: TenantScopedResetter
): () => void {
  resetters.add(resetter);
  return () => {
    resetters.delete(resetter);
  };
}

/**
 * Announce a principal transition.
 *
 * This is the *only* entry point for identity changes:
 *
 * * ``null`` means "nobody is authenticated any more" -- every
 *   tenant-scoped cache is dropped immediately;
 * * a principal that equals the current one is a **no-op**: a normal
 *   token refresh keeps the same principal and must not clear the analyst
 *   workspace (that would make the UI flicker on every refresh);
 * * a different principal (a different user in the same tenant, or a
 *   different tenant) drops every tenant-scoped cache and bumps the
 *   generation, which invalidates every in-flight request.
 */
export function setPrincipal(principal: PrincipalIdentity | null): void {
  const nextKey = principal ? principalKey(principal) : null;
  const currentKey = currentPrincipal ? principalKey(currentPrincipal) : null;
  if (nextKey === currentKey) return;

  currentPrincipal = principal;
  currentGeneration += 1;
  for (const resetter of resetters) {
    resetter(principal);
  }
}

/**
 * Test-only helper: forget the current principal without touching any
 * store. Used to isolate test cases from each other.
 */
export function __resetPrincipalForTests(): void {
  currentPrincipal = null;
  currentGeneration = 0;
}
