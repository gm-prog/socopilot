/**
 * The tab-local credential vault.
 *
 * Why this module exists
 * ----------------------
 * The access token used to live in a single `localStorage` entry that every
 * tab of the origin read and wrote.  That made the *credential* of the
 * origin shared state: a tab that logged in as another user replaced the
 * token that every other tab was about to send, and the other tab sent it
 * before it had verified whose identity it belonged to.  The window between
 * "the other tab published a token" and "this tab verified it" is exactly
 * the window in which this tab acted as somebody else.
 *
 * The vault closes that window.  It holds **one** credential, and only the
 * credential of the identity this tab has *verified*:
 *
 * * the token is kept in the memory of this tab, never in a shared store;
 * * the token is bound to the principal it was verified for;
 * * a request may only use the credential while the tab still acts as that
 *   principal.
 *
 * The token of another tab is therefore never usable here: it would have to
 * be verified first (`GET /auth/me`), and the verification is what puts a
 * credential into this vault.
 *
 * The shared `localStorage` entry survives as the *canonical published
 * token*: it is how one tab learns that something changed and which token
 * the other tab committed.  It is a candidate, never a credential -- it is
 * read only by the paths that verify it against the backend, and it is
 * never sent to the backend before that verification succeeded.
 */

import { principalKey, type PrincipalIdentity } from "../store/tenantScope";

/**
 * The credential of this tab: a token and the principal it belongs to.
 *
 * The principal is the identity the token was *verified* for, either
 * through a profile response (`GET /auth/me`) or through a claim binding
 * against the principal the tab already acts as.
 */
export interface AuthCredential {
  readonly token: string;
  readonly principal: PrincipalIdentity;
}

let credential: AuthCredential | null = null;

/** The credential this tab has verified, or `null`. */
export function getAuthCredential(): AuthCredential | null {
  return credential;
}

/**
 * The token this tab may use for a request.
 *
 * The credential is only usable while the tab still acts as the principal
 * the token belongs to.  A principal transition therefore revokes the
 * credential implicitly: the request path stops sending it even before the
 * React state has been updated.
 *
 * @param principal the principal the tab currently acts as.
 */
export function getCredentialToken(principal: PrincipalIdentity | null): string | null {
  if (!credential) return null;
  if (!principal) return null;
  return principalKey(credential.principal) === principalKey(principal) ? credential.token : null;
}

/**
 * Put a verified credential into the vault.
 *
 * The vault has exactly one owner: the tab.  A credential of a principal
 * that is not the one the tab acts as is never stored -- the caller has to
 * establish the principal transition first.
 */
export function setAuthCredential(token: string, principal: PrincipalIdentity): void {
  credential = { token, principal };
}

/** Forget the credential of this tab. */
export function clearAuthCredential(): void {
  credential = null;
}

/**
 * Decode the payload of a JWT without verifying its signature.
 *
 * The signature cannot be checked in the browser, and it does not have to
 * be: the token was received from the backend over an authenticated
 * channel, so its claims are as trustworthy as the response body.  They are
 * used to *bind* a token to an identity, not to establish one -- the
 * identity is established by the backend through `GET /auth/me`.
 */
export function decodeJwtPayload(token: string): Record<string, unknown> | null {
  const parts = token.split(".");
  if (parts.length !== 3) return null;
  try {
    const payload = parts[1].replace(/-/g, "+").replace(/_/g, "/");
    const decoded = atob(payload);
    return JSON.parse(decoded) as Record<string, unknown>;
  } catch {
    return null;
  }
}

/**
 * The principal an access token was issued for.
 *
 * The backend issues access tokens with the claims `sub` (the user id),
 * `tenant_id` and `role` (see `backend/app/core/security.py`).  A token
 * whose claims are incomplete cannot be bound to a principal and is
 * therefore rejected by `tokenBelongsToPrincipal`.
 */
export function principalOfToken(token: string): PrincipalIdentity | null {
  const payload = decodeJwtPayload(token);
  if (!payload) return null;

  const userId = payload.sub;
  const tenantId = payload.tenant_id;
  const role = payload.role;
  if (
    typeof userId !== "string" ||
    typeof tenantId !== "string" ||
    typeof role !== "string"
  ) {
    return null;
  }

  return { tenantId, userId, role };
}

/**
 * Whether the token provably belongs to the given principal.
 *
 * This is the check that keeps a credential of one principal out of the
 * request path of another principal: a token that was refreshed from the
 * shared refresh cookie may belong to somebody else (the cookie is shared
 * by the whole origin), and such a token must not be sent, published or
 * replayed on behalf of the principal the tab acts as.
 *
 * The check fails closed: a token whose claims cannot be read does not
 * belong to anybody as far as this tab is concerned.
 */
export function tokenBelongsToPrincipal(
  token: string,
  principal: PrincipalIdentity | null,
): boolean {
  if (!principal) return false;
  const owner = principalOfToken(token);
  if (!owner) return false;
  return principalKey(owner) === principalKey(principal);
}

/**
 * Test-only helper: forget the credential so that a test file starts from a
 * known state.
 */
export function __resetAuthCredentialForTests(): void {
  credential = null;
}
