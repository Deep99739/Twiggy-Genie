import { createContext, type ReactNode, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { ApiError, api, setUnauthorizedHandler } from "./api";
import { takeAsk } from "./ask";
import { clearLog, sessionStore } from "./status-lines";
import type { Me } from "./types";

export interface Auth {
  user: Me | null;
  loading: boolean;
  /** Re-read the signed-in account from /api/auth/me. */
  refresh(): Promise<void>;
  /** End the session server-side and forget the account here. */
  logout(): Promise<void>;
}

const AuthContext = createContext<Auth | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<Me | null>(null);
  const [loading, setLoading] = useState(true);
  const userId = useRef<string | null>(null);
  userId.current = user?.user_id ?? null;

  /** Signed out: forget this account's per-tab display state too. */
  const signedOut = useCallback(() => {
    if (userId.current) clearLog(sessionStore(), userId.current);
    takeAsk(sessionStore());
    setUser(null);
  }, []);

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
    try {
      await api("/api/auth/logout", { method: "POST", body: {} });
    } finally {
      signedOut();
    }
  }, [signedOut]);

  useEffect(() => {
    void refresh();
    setUnauthorizedHandler(signedOut);
    return () => setUnauthorizedHandler(null);
  }, [refresh, signedOut]);

  const value = useMemo(() => ({ user, loading, refresh, logout }), [user, loading, refresh, logout]);
  return <AuthContext value={value}>{children}</AuthContext>;
}

export function useAuth(): Auth {
  const auth = useContext(AuthContext);
  if (!auth) throw new Error("useAuth needs an <AuthProvider> above it");
  return auth;
}
