import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useState,
  type ReactNode,
} from 'react';
import {
  AUTH_STORAGE_KEY,
  apiRequest,
  getStoredUserEmail,
  setUnauthorizedHandler,
} from '../api/client';
import { getAccount } from '../api/account';
import { useToast } from '../components/ui/Toast';

interface AuthContextValue {
  userEmail: string | null;
  /** Null until it is known, and when the account has none. */
  fullName: string | null;
  setFullName: (name: string | null) => void;
  isAuthenticated: boolean;
  loading: boolean;
  login: (email: string, password: string) => Promise<void>;
  register: (email: string, password: string, fullName?: string) => Promise<void>;
  logout: (reason?: string) => void;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [userEmail, setUserEmail] = useState<string | null>(() => getStoredUserEmail());
  const [fullName, setFullName] = useState<string | null>(null);
  const [loading, setLoading] = useState<boolean>(false);
  const { showToast } = useToast();

  const logout = useCallback(
    (reason?: string) => {
      void fetch('/api/api/v1/auth/logout', {
        method: 'POST',
        credentials: 'include',
      }).catch(() => {});
      try {
        window.sessionStorage.removeItem(AUTH_STORAGE_KEY);
      } catch {
        // Ignore storage errors
      }
      setUserEmail(null);
      if (reason) {
        showToast({
          title: 'Session ended',
          message: reason,
          variant: 'warning',
        });
      }
    },
    [showToast],
  );

  useEffect(() => {
    setUnauthorizedHandler((msg) => {
      logout(`Session expired or unauthorized: ${msg}`);
    });
    return () => setUnauthorizedHandler(null);
  }, [logout]);

  useEffect(() => {
    let left = false;
    setFullName(null);
    if (!userEmail) return;
    getAccount()
      .then((me) => !left && setFullName(me?.full_name?.trim() || null))
      .catch(() => undefined); // Then the first part of the email address stands for it.
    return () => {
      left = true;
    };
  }, [userEmail]);

  const login = useCallback(
    async (email: string, password: string) => {
      const normalized = email.trim().toLowerCase();
      setLoading(true);
      try {
        const res = await apiRequest<{ user: { email: string } }>('/api/v1/auth/login', {
          method: 'POST',
          body: JSON.stringify({ email: normalized, password }),
        });
        const authedEmail = res.user?.email || normalized;
        window.sessionStorage.setItem(AUTH_STORAGE_KEY, authedEmail);
        setUserEmail(authedEmail);
        showToast({
          title: 'Signed in',
          message: `Authenticated as ${authedEmail}`,
          variant: 'success',
        });
      } finally {
        setLoading(false);
      }
    },
    [showToast],
  );

  const register = useCallback(
    async (email: string, password: string, fullName?: string) => {
      const normalized = email.trim().toLowerCase();
      setLoading(true);
      try {
        const res = await apiRequest<{ user: { email: string } }>('/api/v1/auth/register', {
          method: 'POST',
          body: JSON.stringify({
            email: normalized,
            password,
            full_name: fullName?.trim() || undefined,
          }),
        });
        const authedEmail = res.user?.email || normalized;
        window.sessionStorage.setItem(AUTH_STORAGE_KEY, authedEmail);
        setUserEmail(authedEmail);
        showToast({
          title: 'Account created',
          message: `Signed in as ${authedEmail}`,
          variant: 'success',
        });
      } finally {
        setLoading(false);
      }
    },
    [showToast],
  );

  return (
    <AuthContext.Provider
      value={{
        userEmail,
        fullName,
        setFullName,
        isAuthenticated: Boolean(userEmail),
        loading,
        login,
        register,
        logout,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error('useAuth must be used within an AuthProvider');
  }
  return ctx;
}
