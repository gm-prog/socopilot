import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
} from "react";
import {
  broadcastAuthIntent,
  fetchProfile,
  getAuthTabOrigin,
  getStoredAccessToken,
  handleSessionExpired,
  isRefreshOutcomeConsumable,
  loginRequest,
  logoutRequest,
  publishAccessToken,
  refreshAccessToken,
  revokeAccessToken,
  subscribeToAuthEvents,
} from "../api/auth";
import {
  beginAuthOperation,
  beginCrossTabOperation,
  beginCrossTabSupersede,
  captureAuthOperation,
  isAuthOperationCurrent,
  isCrossTabOperationCurrent,
  type AuthOperation,
} from "../api/authOperation";
import type { AuthOrderKey } from "../api/authOrder";
import {
  clearAuthCredential,
  getAuthCredential,
  setAuthCredential,
  tokenBelongsToPrincipal,
} from "../api/authCredential";
import { principalKey, setPrincipal } from "../store/tenantScope";
import type { PrincipalIdentity } from "../store/tenantScope";

export interface UserProfile {
  id: string;
  email: string;
  role: string;
  tenant_id: string;
}

export type AuthStatus = "loading" | "authenticated" | "unauthenticated";

export interface AuthContextType {
  user: UserProfile | null;
  token: string | null;
  status: AuthStatus;
  isAuthenticated: boolean;
  login: (email: string, password: string) => Promise<void>;
  logout: () => Promise<void>;
  refreshSession: () => Promise<string | null>;
}

/**
 * Exported so components that need the caller's role (for example to hide
 * mutation controls for `readonly` users) can read it without the
 * `useAuth()` hook, which throws when no provider is mounted.
 */
export const AuthContext = createContext<AuthContextType | undefined>(undefined);

/**
 * The cache identity of an authenticated user.
 *
 * The tenant and the user id decide *whose* data the tenant-scoped
 * caches belong to; the role is part of the identity because it decides
 * which controls may be offered. A different user of the same tenant is a
 * different principal, so their caches are not inherited.
 */
const principalOf = (user: UserProfile | null): PrincipalIdentity | null =>
  user
    ? { tenantId: user.tenant_id, userId: user.id, role: user.role }
    : null;

/** The published authentication state of the tab. */
interface AuthState {
  token: string | null;
  user: UserProfile | null;
  status: AuthStatus;
}

export const AuthProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [user, setUser] = useState<UserProfile | null>(null);
  const [token, setToken] = useState<string | null>(
    () => getAuthCredential()?.token ?? null,
  );
  const [status, setStatus] = useState<AuthStatus>("loading");
  const mountedRef = useRef(true);

  /**
   * The state of the tab as it is *now*.
   *
   * A callback that resumes after an `await` has to see what the session
   * looks like at that moment, not what it looked like when the callback
   * was created -- the render that created the callback may be several
   * operations old.  Every mutation of the session goes through
   * `applyAuthState`, `applyTokenOnly` or `updateStatus`, so this ref
   * always mirrors the published state.
   */
  const stateRef = useRef<AuthState>({ token, user, status });

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  /**
   * The single identity-transition path.
   *
   * Every change of the authenticated identity -- login, logout, session
   * restoration, a cross-tab logout, a refreshed profile -- goes through
   * here, so the tenant-scoped stores can be reset in exactly one place.
   *
   * The reset happens **synchronously**, before React can render the new
   * principal's protected content: `setPrincipal` drops every tenant-scoped
   * cache and invalidates every in-flight request. It is deliberately *not*
   * an effect, because an effect would run only after the new principal had
   * already been rendered.
   *
   * `setPrincipal` is a no-op when the principal did not change, so a
   * normal token refresh for the same user keeps the analyst workspace
   * (no flicker, no lost queue).
   *
   * The credential of the tab follows the identity: the token that this tab
   * may send is the token it has verified for the principal it acts as.  A
   * transition therefore revokes the previous credential in the same
   * synchronous step in which the principal changes.
   *
   * The optional `operation` is the guard: an operation that has been
   * superseded must not publish an identity.  It is checked here, at the
   * single place where the identity becomes visible, so that no call site
   * can forget it.
   */
  const applyAuthState = useCallback(
    (
      nextToken: string | null,
      nextUser: UserProfile | null,
      nextStatus: AuthStatus,
      operation?: AuthOperation,
    ) => {
      if (operation && !isAuthOperationCurrent(operation)) {
        return;
      }

      const nextPrincipal = principalOf(nextUser);
      if (nextToken && nextPrincipal) {
        setAuthCredential(nextToken, nextPrincipal);
      } else {
        clearAuthCredential();
      }

      stateRef.current = { token: nextToken, user: nextUser, status: nextStatus };
      // The principal transition is announced even when the provider is
      // already unmounted: tenant-scoped state must never outlive the
      // identity it belongs to.
      setPrincipal(nextPrincipal);
      if (!mountedRef.current) return;
      setToken(nextToken);
      setUser(nextUser);
      setStatus(nextStatus);
    },
    [],
  );

  /**
   * Adopt a token without touching the principal.
   *
   * A token renewal keeps the identity: the tenant-scoped caches must stay.
   * The guard is the same as in `applyAuthState`.
   */
  const applyTokenOnly = useCallback(
    (nextToken: string | null, operation?: AuthOperation) => {
      if (operation && !isAuthOperationCurrent(operation)) {
        return;
      }

      stateRef.current = { ...stateRef.current, token: nextToken };
      if (!mountedRef.current) return;
      setToken(nextToken);
    },
    [],
  );

  /** Publish the loading state without touching the identity. */
  const updateStatus = useCallback((nextStatus: AuthStatus) => {
    stateRef.current = { ...stateRef.current, status: nextStatus };
    setStatus(nextStatus);
  }, []);

  /**
   * Fetch the profile of a token. It does **not** change any state: the
   * caller decides what the profile means (a new principal, the same
   * principal, or no principal at all).
   */
  const resolveProfile = useCallback(
    async (accessToken: string): Promise<UserProfile | null> => fetchProfile(accessToken),
    [],
  );

  const login = useCallback(async (email: string, password: string) => {
    const operation = beginAuthOperation("login");
    updateStatus("loading");

    // Another tab has to learn that a newer authentication operation
    // exists, so that a response it already has in flight is not published
    // afterwards. The message carries no credential and establishes no
    // identity.
    broadcastAuthIntent();

    // The previous principal's tenant-scoped state is dropped *before* the
    // new identity is resolved: the previous tenant's data must not stay
    // on screen while the next user's profile is loading.
    setPrincipal(null);

    let accessToken: string;
    try {
      accessToken = await loginRequest(email, password);
    } catch (err) {
      // The credentials were rejected. The session stays closed, but the
      // "loading" state must not survive the failure.
      applyAuthState(null, null, "unauthenticated", operation);
      throw err;
    }

    // The profile is verified **before** the access token is published and
    // before the principal is established. An identity that was never
    // verified must not become visible -- neither in this tab nor in the
    // other tabs.
    const profile = await resolveProfile(accessToken);

    if (!isAuthOperationCurrent(operation)) {
      // A newer intent won while this login was in flight: this login must
      // not publish a token, a principal or a state change.
      return;
    }

    if (!profile) {
      revokeAccessToken(operation);
      applyAuthState(null, null, "unauthenticated", operation);
      throw new Error("Failed to load authenticated identity");
    }

    const principal = principalOf(profile);
    if (!principal) {
      applyAuthState(null, null, "unauthenticated", operation);
      throw new Error("Failed to load authenticated identity");
    }

    if (!publishAccessToken(accessToken, principal, operation, "login")) {
      return;
    }

    applyAuthState(accessToken, profile, "authenticated", operation);
  }, [applyAuthState, resolveProfile, updateStatus]);

  const logout = useCallback(async () => {
    const operation = beginAuthOperation("logout");

    // The local logout happens *now*: the token is revoked, the
    // tenant-scoped state is dropped and the session is closed
    // synchronously, without waiting for the network. The server call
    // below can never restore local state -- this operation is the newest
    // intent, and nothing that happens afterwards is allowed to publish.
    revokeAccessToken(operation);
    applyAuthState(null, null, "unauthenticated", operation);

    try {
      await logoutRequest();
    } catch {
      // swallow network problems: the local session is already closed
    }
  }, [applyAuthState]);

  const refreshSession = useCallback(async (): Promise<string | null> => {
    // A refresh does not declare a new intent: it renews the token of the
    // session that is already established.  Two concurrent refreshes of the
    // same principal must therefore not supersede each other -- they share
    // one request and both receive its result.  A refresh that was started
    // before a newer intent (a login, a logout, a cross-tab identity
    // change) is still rejected by the guard below.
    const operation = captureAuthOperation("refresh");
    const previousStatus = stateRef.current.status;
    updateStatus("loading");

    // The principal is read from the ref, not from the closure: the
    // closure may describe an identity that has already been replaced.
    const currentUser = stateRef.current.user;
    const principal = principalOf(currentUser);
    const outcome = await refreshAccessToken(principal);

    if (!isAuthOperationCurrent(operation)) {
      // A newer intent won. The session may well be alive -- the newer
      // intent may have been a login or a refresh -- so this is *not* a
      // failure: report the current session instead of logging the user
      // out.
      const current = stateRef.current;
      return current.status === "authenticated" ? current.token : null;
    }

    if (!isRefreshOutcomeConsumable(outcome, principal, operation)) {
      // The refresh belonged to another principal or to a superseded
      // operation. Its token is not this tab's token, and its "unauthorized"
      // verdict says nothing about the session of this tab.
      updateStatus(previousStatus === "authenticated" ? "authenticated" : "unauthenticated");
      return null;
    }

    if (!outcome.token) {
      if (outcome.unauthorized) {
        handleSessionExpired(operation);
      }
      applyAuthState(null, null, "unauthenticated", operation);
      return null;
    }

    if (!currentUser) {
      // The session is being restored from storage: this establishes the
      // principal for the first time.
      const profile = await resolveProfile(outcome.token);
      if (!isAuthOperationCurrent(operation)) return null;
      if (!profile) {
        applyAuthState(null, null, "unauthenticated", operation);
        return null;
      }
      const restored = principalOf(profile);
      if (!restored) {
        applyAuthState(null, null, "unauthenticated", operation);
        return null;
      }
      if (!publishAccessToken(outcome.token, restored, operation, "token_update")) return null;
      applyAuthState(outcome.token, profile, "authenticated", operation);
      return outcome.token;
    }

    // Same principal, new token: the tenant-scoped caches stay. A refresh
    // must not clear the analyst queue.
    //
    // The refreshed token has to belong to the principal this tab acts as.
    // The refresh cookie is shared by the whole origin, so the refreshed
    // token may belong to a principal that took over in another tab; such
    // a token must not be adopted here.
    if (!principal || !tokenBelongsToPrincipal(outcome.token, principal)) {
      updateStatus(previousStatus === "authenticated" ? "authenticated" : "unauthenticated");
      return null;
    }

    if (!publishAccessToken(outcome.token, principal, operation, "token_update")) return null;
    applyTokenOnly(outcome.token, operation);
    updateStatus("authenticated");
    setPrincipal(principal);
    return outcome.token;
  }, [applyAuthState, applyTokenOnly, resolveProfile, updateStatus]);

  const restoreSession = useCallback(async () => {
    const operation = beginAuthOperation("restore");
    updateStatus("loading");

    // The canonical token is a *candidate*: it may only be used after it
    // has been verified against the backend. Until then this tab has no
    // credential, and no request may carry a token.
    const candidate = getStoredAccessToken();

    if (candidate) {
      const profile = await resolveProfile(candidate);
      if (!isAuthOperationCurrent(operation)) return;
      if (profile) {
        if (getStoredAccessToken() !== candidate) {
          // The canonical token was replaced while the profile was loaded:
          // the profile belongs to a token that is no longer the current
          // one. The refresh below establishes the current identity.
        } else {
          applyAuthState(candidate, profile, "authenticated", operation);
          return;
        }
      }
    }

    const outcome = await refreshAccessToken(null);
    if (!isAuthOperationCurrent(operation)) return;

    if (outcome.token && isRefreshOutcomeConsumable(outcome, null, operation)) {
      const profile = await resolveProfile(outcome.token);
      if (!isAuthOperationCurrent(operation)) return;
      if (profile) {
        const restored = principalOf(profile);
        if (restored && publishAccessToken(outcome.token, restored, operation, "token_update")) {
          applyAuthState(outcome.token, profile, "authenticated", operation);
          return;
        }
      }
    }

    applyAuthState(null, null, "unauthenticated", operation);
  }, [applyAuthState, resolveProfile, updateStatus]);

  useEffect(() => {
    restoreSession();
  }, [restoreSession]);

  useEffect(() => {
    const unsubscribe = subscribeToAuthEvents((message) => {
      if (message.origin === getAuthTabOrigin()) {
        // This tab's own message. The operation that produced it is
        // running here, so there is nothing to reconcile: only the token
        // itself may need to be adopted (a renewal that the API layer
        // performed).
        if (message.action === "logout" || message.action === "intent") return;
        applyTokenOnly(getAuthCredential()?.token ?? null, captureAuthOperation("cross-tab"));
        return;
      }

      // The position of the message in the total order of the origin. It
      // is what makes a local operation and a foreign message comparable.
      const order: AuthOrderKey = {
        sequence: message.sequence,
        origin: message.origin,
      };

      if (message.action === "logout") {
        // A logout in another tab: the tenant-scoped state is dropped
        // immediately, exactly as for a local logout.
        const operation = beginCrossTabSupersede("cross-tab", order);
        applyAuthState(null, null, "unauthenticated", operation);
        return;
      }

      if (message.action === "intent") {
        // Another tab started an authentication operation. Whatever this
        // tab was doing is superseded, and the state is re-derived from the
        // canonical storage so that the tab never stays in the "loading"
        // state. The message carries no credential: the identity is always
        // read from the storage and verified against the backend.
        const operation = beginCrossTabSupersede("cross-tab", order);
        const candidate = getStoredAccessToken();
        if (!candidate) {
          applyAuthState(null, null, "unauthenticated", operation);
          return;
        }
        void (async () => {
          const profile = await resolveProfile(candidate);
          // The cross-tab epoch, not only the local generation: a newer
          // cross-tab event that arrived while the profile was loaded has
          // advanced the epoch, and this verification belongs to an event
          // that has been replaced.
          if (!isCrossTabOperationCurrent(operation)) return;
          if (getStoredAccessToken() !== candidate) {
            // The candidate was replaced while the profile was loaded. The
            // profile belongs to a token that is no longer the canonical
            // one, so it must not be published. The canonical token that
            // replaced it is verified instead, so that this tab does not
            // stay in the "loading" state.
            const current = getStoredAccessToken();
            if (!current) {
              applyAuthState(null, null, "unauthenticated", operation);
              return;
            }
            const currentProfile = await resolveProfile(current);
            if (!isCrossTabOperationCurrent(operation)) return;
            if (getStoredAccessToken() !== current) return;
            if (!currentProfile) {
              applyAuthState(null, null, "unauthenticated", operation);
              return;
            }
            applyAuthState(current, currentProfile, "authenticated", operation);
            return;
          }
          if (!profile) {
            applyAuthState(null, null, "unauthenticated", operation);
            return;
          }
          applyAuthState(candidate, profile, "authenticated", operation);
        })();
        return;
      }

      // "login" or "token_update": a token was committed in another tab.
      // The message carries no credential -- the canonical state in the
      // storage is read instead, and the identity is verified against the
      // backend before it is published.
      const operation = beginCrossTabOperation("cross-tab", order);
      const candidate = getStoredAccessToken();

      if (!candidate) {
        const closed = beginCrossTabSupersede("cross-tab", order);
        applyAuthState(null, null, "unauthenticated", closed);
        return;
      }

      if (candidate === stateRef.current.token && stateRef.current.status === "authenticated") {
        // The canonical token is the one this tab already uses: nothing
        // changed.
        return;
      }

      void (async () => {
        const profile = await resolveProfile(candidate);
        if (!isCrossTabOperationCurrent(operation)) return;
        if (getStoredAccessToken() !== candidate) {
          // The candidate was replaced while the profile was loaded. The
          // profile belongs to a token that is no longer the canonical one,
          // so it must not be published: the newer event reconciles this
          // tab instead.
          return;
        }
        if (!profile) {
          const closed = beginCrossTabSupersede("cross-tab", order);
          applyAuthState(null, null, "unauthenticated", closed);
          return;
        }

        const currentPrincipal = principalOf(stateRef.current.user);
        const nextPrincipal = principalOf(profile);
        const identityChanged =
          !currentPrincipal ||
          !nextPrincipal ||
          principalKey(currentPrincipal) !== principalKey(nextPrincipal);

        if (identityChanged) {
          // A different identity: it supersedes whatever this tab was
          // doing.
          const changed = beginCrossTabSupersede("cross-tab", order);
          applyAuthState(candidate, profile, "authenticated", changed);
          return;
        }

        // The same identity with a new token: the tenant-scoped caches
        // stay, exactly as for a local renewal.
        applyAuthState(candidate, profile, "authenticated", operation);
      })();
    });

    return unsubscribe;
  }, [applyAuthState, applyTokenOnly, resolveProfile]);

  return (
    <AuthContext.Provider
      value={{
        user,
        token,
        status,
        isAuthenticated: status === "authenticated",
        login,
        logout,
        refreshSession,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
};

export const useAuth = () => {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used within AuthProvider");
  return ctx;
};

export default AuthContext;
