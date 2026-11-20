import { createContext, useCallback, useEffect, useMemo, useState, type ReactNode } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { api, onSessionExpired, type AuthResponse, type User } from '@/api';

type AuthStatus = 'loading' | 'authenticated' | 'anonymous';

export interface AuthContextValue {
  status: AuthStatus;
  user: User | null;
  /** set after a successful login/verify; updates the context */
  acceptSession: (res: AuthResponse) => void;
  logout: () => Promise<void>;
  logoutAll: () => Promise<void>;
  /** true when the session ended on its own (refresh failed) — the login page shows a notice */
  sessionExpired: boolean;
}

export const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const [status, setStatus] = useState<AuthStatus>('loading');
  const [user, setUser] = useState<User | null>(null);
  const [sessionExpired, setSessionExpired] = useState(false);

  // On app start: the access token is gone (memory only), so try to restore the
  // session from the httpOnly refresh cookie.
  useEffect(() => {
    let cancelled = false;
    api.auth
      .refresh()
      .then((res) => {
        if (cancelled) return;
        setUser(res.user);
        setStatus('authenticated');
      })
      .catch(() => {
        if (!cancelled) setStatus('anonymous');
      });
    return () => {
      cancelled = true;
    };
  }, []);

  // A request got 401 and refreshing failed → the session is over.
  useEffect(
    () =>
      onSessionExpired(() => {
        setUser(null);
        setStatus('anonymous');
        setSessionExpired(true);
        queryClient.clear();
      }),
    [queryClient],
  );

  const acceptSession = useCallback((res: AuthResponse) => {
    setUser(res.user);
    setStatus('authenticated');
    setSessionExpired(false);
  }, []);

  const endLocalSession = useCallback(() => {
    setUser(null);
    setStatus('anonymous');
    queryClient.clear(); // never leak one user's cached chats to the next
  }, [queryClient]);

  const logout = useCallback(async () => {
    try {
      await api.auth.logout();
    } finally {
      endLocalSession();
    }
  }, [endLocalSession]);

  const logoutAll = useCallback(async () => {
    try {
      await api.auth.logoutAll();
    } finally {
      endLocalSession();
    }
  }, [endLocalSession]);

  const value = useMemo(
    () => ({ status, user, acceptSession, logout, logoutAll, sessionExpired }),
    [status, user, acceptSession, logout, logoutAll, sessionExpired],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}
