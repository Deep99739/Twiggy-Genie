import { createContext, type ReactNode, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { ApiError, api, setUnauthorizedHandler } from "./api";
import { takeAsk } from "./ask";
import { clearLog, sessionStore } from "./status-lines";
import type { Me } from "./types";

export interface Auth {
  user: Me | null;
  loading: boolean;
  /** They chose to log out, so whoever logs in next does not go back to this page. */
  loggedOut: boolean;
  /** The login page has been reached: pages asked for from now on are remembered again. */
  settleLogout(): void;
  /** Re-read the signed-in account from /api/auth/me. */
  refresh(): Promise<void>;
  /** End the session server-side and forget the account here. Throws, still signed in,
   * when the server could not be told. */
  logout(): Promise<void>;
  /** The browser is signed in as someone else now (another tab did it): forget this
   * account here and load the page again as theirs. */
  startOver(): void;
}

const AuthContext = createContext<Auth | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<Me | null>(null);
  const [loading, setLoading] = useState(true);
  const [loggedOut, setLoggedOut] = useState(false);
  const userId = useRef<string | null>(null);
  userId.current = user?.user_id ?? null;

  /** Forget this account's per-tab display state. */
  const forget = useCallback(() => {
    if (userId.current) clearLog(sessionStore(), userId.current);
    takeAsk(sessionStore());
  }, []);

  const signedOut = useCallback(() => {
    forget();
    setUser(null);
  }, [forget]);

  const startOver = useCallback(() => {
    forget();
    location.reload();
  }, [forget]);

  const refresh = useCallback(async () => {
    try {
      setUser(await api<Me>("/api/auth/me"));
    } catch (error) {
      // Signed out (401) or unreachable: either way there is no account to show.
      if (!(error instanceof ApiError)) throw error;
      setUser(null);
    } finally {
      setLoading(false);
    }
  }, []);

  const logout = useCallback(async () => {
    await api("/api/auth/logout", { method: "POST", body: {} });
    setLoggedOut(true);
    signedOut();
  }, [signedOut]);

  useEffect(() => {
    void refresh();
    setUnauthorizedHandler(signedOut);
    return () => setUnauthorizedHandler(null);
  }, [refresh, signedOut]);

  const settleLogout = useCallback(() => setLoggedOut(false), []);

  const value = useMemo(() => ({ user, loading, loggedOut, settleLogout, refresh, logout, startOver }), [user, loading, loggedOut, settleLogout, refresh, logout, startOver]);
  return <AuthContext value={value}>{children}</AuthContext>;
}

export function useAuth(): Auth {
  const auth = useContext(AuthContext);
  if (!auth) throw new Error("useAuth needs an <AuthProvider> above it");
  return auth;
}
