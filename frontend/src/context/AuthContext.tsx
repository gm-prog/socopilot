import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
} from "react";
import {
  fetchProfile,
  getStoredAccessToken,
  loginRequest,
  logoutRequest,
  persistAccessToken,
  refreshAccessToken,
  subscribeToAuthEvents,
  clearStoredAccessToken,
} from "../api/auth";
import { setPrincipal } from "../store/tenantScope";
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

export const AuthProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [user, setUser] = useState<UserProfile | null>(null);
  const [token, setToken] = useState<string | null>(getStoredAccessToken());
  const [status, setStatus] = useState<AuthStatus>("loading");
  const mountedRef = useRef(true);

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
   */
  const applyAuthState = useCallback(
    (nextToken: string | null, nextUser: UserProfile | null, nextStatus: AuthStatus) => {
      // The principal transition is announced even when the provider is
      // already unmounted: tenant-scoped state must never outlive the
      // identity it belongs to.
      setPrincipal(principalOf(nextUser));
      if (!mountedRef.current) return;
      setToken(nextToken);
      setUser(nextUser);
      setStatus(nextStatus);
    },
    [],
  );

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
    setStatus("loading");

    // The previous principal's tenant-scoped state is dropped *before* the
    // new identity is resolved: the previous tenant's data must not stay
    // on screen while the next user's profile is loading.
    setPrincipal(null);

    const accessToken = await loginRequest(email, password);
    persistAccessToken(accessToken, "login");

    const profile = await resolveProfile(accessToken);
    if (!profile) {
      clearStoredAccessToken();
      applyAuthState(null, null, "unauthenticated");
      throw new Error("Failed to load authenticated identity");
    }

    applyAuthState(accessToken, profile, "authenticated");
  }, [applyAuthState, resolveProfile]);

  const logout = useCallback(async () => {
    try {
      await logoutRequest();
    } catch {
      // swallow network problems and still clear local state
    }
    clearStoredAccessToken();
    applyAuthState(null, null, "unauthenticated");
  }, [applyAuthState]);

  const refreshSession = useCallback(async (): Promise<string | null> => {
    setStatus("loading");
    const accessToken = await refreshAccessToken();
    if (!accessToken) {
      applyAuthState(null, null, "unauthenticated");
      return null;
    }

    setToken(accessToken);
    setStatus("authenticated");

    if (!user) {
      // The session is being restored from storage: this establishes the
      // principal for the first time.
      const profile = await resolveProfile(accessToken);
      if (!profile) {
        applyAuthState(null, null, "unauthenticated");
        return null;
      }
      applyAuthState(accessToken, profile, "authenticated");
      return accessToken;
    }

    // Same principal, new token: the tenant-scoped caches stay. A refresh
    // must not clear the analyst queue.
    setPrincipal(principalOf(user));
    return accessToken;
  }, [applyAuthState, resolveProfile, user]);

  const restoreSession = useCallback(async () => {
    setStatus("loading");

    const storedToken = getStoredAccessToken();
    if (storedToken) {
      const profile = await resolveProfile(storedToken);
      if (profile) {
        applyAuthState(storedToken, profile, "authenticated");
        return;
      }

      const refreshedToken = await refreshAccessToken();
      if (refreshedToken) {
        const profileFromRefresh = await resolveProfile(refreshedToken);
        if (profileFromRefresh) {
          applyAuthState(refreshedToken, profileFromRefresh, "authenticated");
          return;
        }
      }
    } else {
      const refreshedToken = await refreshAccessToken();
      if (refreshedToken) {
        const profileFromRefresh = await resolveProfile(refreshedToken);
        if (profileFromRefresh) {
          applyAuthState(refreshedToken, profileFromRefresh, "authenticated");
          return;
        }
      }
    }

    applyAuthState(null, null, "unauthenticated");
  }, [applyAuthState, resolveProfile, refreshAccessToken]);

  useEffect(() => {
    restoreSession();
  }, [restoreSession]);

  useEffect(() => {
    const unsubscribe = subscribeToAuthEvents(async (message) => {
      if (message.action === "logout") {
        // A logout in another tab: the tenant-scoped state is dropped
        // immediately, exactly as for a local logout.
        applyAuthState(null, null, "unauthenticated");
        return;
      }

      const storedToken = getStoredAccessToken();
      if (!storedToken) {
        applyAuthState(null, null, "unauthenticated");
        return;
      }

      if (storedToken === token && user) {
        return;
      }

      const profile = await resolveProfile(storedToken);
      if (profile) {
        // A token refresh keeps the same principal, so this does not clear
        // the tenant-scoped state; a login of a different user does.
        applyAuthState(storedToken, profile, "authenticated");
      } else {
        const refreshedToken = await refreshAccessToken();
        if (refreshedToken) {
          const refreshedProfile = await resolveProfile(refreshedToken);
          if (refreshedProfile) {
            applyAuthState(refreshedToken, refreshedProfile, "authenticated");
            return;
          }
        }
        applyAuthState(null, null, "unauthenticated");
      }
    });

    return unsubscribe;
  }, [token, user, applyAuthState, resolveProfile]);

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
