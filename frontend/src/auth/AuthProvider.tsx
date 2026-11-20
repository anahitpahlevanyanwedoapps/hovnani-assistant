import { createContext, useCallback, useEffect, useMemo, useState, type ReactNode } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { api, onUnauthorized, type RegisterRequest, type User } from '@/api';

type AuthStatus = 'loading' | 'authenticated' | 'anonymous';

export interface AuthContextValue {
  status: AuthStatus;
  user: User | null;
  /** login → the backend sets the "session" cookie → load the user */
  login: (email: string, password: string) => Promise<void>;
  /** register, then sign in automatically */
  register: (body: RegisterRequest) => Promise<void>;
  logout: () => Promise<void>;
  /** true when the session ended on its own (a protected call got 401); the login page shows a notice */
  sessionExpired: boolean;
}

export const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const [status, setStatus] = useState<AuthStatus>('loading');
  const [user, setUser] = useState<User | null>(null);
  const [sessionExpired, setSessionExpired] = useState(false);

  // On app start: the cookie (if any) is invisible to JS, so ask the backend who we are.
  useEffect(() => {
    let cancelled = false;
    api.auth
      .me()
      .then((me) => {
        if (cancelled) return;
        setUser(me);
        setStatus('authenticated');
      })
      .catch(() => {
        if (!cancelled) setStatus('anonymous');
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const endLocalSession = useCallback(() => {
    setUser(null);
    setStatus('anonymous');
    queryClient.clear(); // never leak one user's cached chats to the next
  }, [queryClient]);

  // A protected call got 401 → the session is over (ProtectedRoute then redirects to /login).
  useEffect(
    () =>
      onUnauthorized(() => {
        endLocalSession();
        setSessionExpired(true);
      }),
    [endLocalSession],
  );

  const login = useCallback(async (email: string, password: string) => {
    await api.auth.login({ email, password });
    const me = await api.auth.me();
    setUser(me);
    setStatus('authenticated');
    setSessionExpired(false);
  }, []);

  const register = useCallback(
    async (body: RegisterRequest) => {
      await api.auth.register(body);
      await login(body.email, body.password);
    },
    [login],
  );

  const logout = useCallback(async () => {
    try {
      await api.auth.logout();
    } catch {
      // already signed out on the server (401) or offline: clear locally either way
    } finally {
      endLocalSession();
    }
  }, [endLocalSession]);

  const value = useMemo(
    () => ({ status, user, login, register, logout, sessionExpired }),
    [status, user, login, register, logout, sessionExpired],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}
