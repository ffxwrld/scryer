import {
  createContext,
  type ReactNode,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import { loginUser, logoutUser, refreshSession, registerUser } from '../lib/authApi';
import {
  clearAccessToken,
  registerRefreshHandler,
  setAccessToken,
} from '../lib/authTokenStore';
import type { AuthUserDTO, LoginPayload, RegisterPayload } from '../types/auth';

export type AuthModalTab = 'login' | 'register';

export interface AuthContextValue {
  user: AuthUserDTO | null;
  isAuthenticated: boolean;
  isLoading: boolean;
  authModalOpen: boolean;
  authModalInitialTab: AuthModalTab;
  openAuthModal: (initialTabOrEvent?: unknown) => void;
  closeAuthModal: () => void;
  login: {
    (payload: LoginPayload): Promise<AuthUserDTO>;
    (email: string, password: string): Promise<AuthUserDTO>;
  };
  register: {
    (payload: RegisterPayload): Promise<AuthUserDTO>;
    (email: string, password: string): Promise<AuthUserDTO>;
  };
  logout: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export interface AuthProviderProps {
  children: ReactNode;
}

export function AuthProvider({ children }: AuthProviderProps) {
  const [user, setUser] = useState<AuthUserDTO | null>(null);
  const [isLoading, setIsLoading] = useState<boolean>(true);
  const [authModalOpen, setAuthModalOpen] = useState<boolean>(false);
  const [authModalInitialTab, setAuthModalInitialTab] = useState<AuthModalTab>('login');

  const authGenerationRef = useRef<number>(0);

  const performTokenRefresh = useCallback(async (): Promise<string | null> => {
    const gen = authGenerationRef.current;
    try {
      const res = await refreshSession();
      if (authGenerationRef.current !== gen) {
        return null;
      }
      setAccessToken(res.access_token);
      setUser(res.user);
      return res.access_token;
    } catch {
      if (authGenerationRef.current === gen) {
        clearAccessToken();
        setUser(null);
      }
      return null;
    }
  }, []);

  useEffect(() => {
    registerRefreshHandler(performTokenRefresh);
    return () => {
      registerRefreshHandler(null);
    };
  }, [performTokenRefresh]);

  useEffect(() => {
    let isDisposed = false;
    const controller = new AbortController();
    const gen = authGenerationRef.current;

    refreshSession(controller.signal)
      .then((res) => {
        if (isDisposed || controller.signal.aborted || authGenerationRef.current !== gen) {
          return;
        }
        setAccessToken(res.access_token);
        setUser(res.user);
        setIsLoading(false);
      })
      .catch((err: unknown) => {
        if (err instanceof DOMException && err.name === 'AbortError') {
          return;
        }
        if (isDisposed || controller.signal.aborted || authGenerationRef.current !== gen) {
          return;
        }
        clearAccessToken();
        setUser(null);
        setIsLoading(false);
      });

    return () => {
      isDisposed = true;
      controller.abort();
    };
  }, []);

  const openAuthModal = useCallback((initialTabOrEvent?: unknown) => {
    const nextTab: AuthModalTab = initialTabOrEvent === 'register' ? 'register' : 'login';
    setAuthModalInitialTab(nextTab);
    setAuthModalOpen(true);
  }, []);

  const closeAuthModal = useCallback(() => {
    setAuthModalOpen(false);
  }, []);

  const login = useCallback(
    async (
      emailOrPayload: string | LoginPayload,
      maybePassword?: string,
    ): Promise<AuthUserDTO> => {
      const payload: LoginPayload =
        typeof emailOrPayload === 'string'
          ? { email: emailOrPayload, password: maybePassword ?? '' }
          : emailOrPayload;
      const res = await loginUser(payload);
      authGenerationRef.current += 1;
      setAccessToken(res.access_token);
      setUser(res.user);
      setIsLoading(false);
      setAuthModalOpen(false);
      return res.user;
    },
    [],
  );

  const register = useCallback(
    async (
      emailOrPayload: string | RegisterPayload,
      maybePassword?: string,
    ): Promise<AuthUserDTO> => {
      const payload: RegisterPayload =
        typeof emailOrPayload === 'string'
          ? { email: emailOrPayload, password: maybePassword ?? '' }
          : emailOrPayload;
      const res = await registerUser(payload);
      authGenerationRef.current += 1;
      setAccessToken(res.access_token);
      setUser(res.user);
      setIsLoading(false);
      setAuthModalOpen(false);
      return res.user;
    },
    [],
  );

  const logout = useCallback(async (): Promise<void> => {
    authGenerationRef.current += 1;
    clearAccessToken();
    setUser(null);
    setIsLoading(false);
    try {
      await logoutUser();
    } catch {
      // Client state is already cleared; ignore transport errors during sign-out.
    }
  }, []);

  const value = useMemo<AuthContextValue>(
    () => ({
      user,
      isAuthenticated: user !== null,
      isLoading,
      authModalOpen,
      authModalInitialTab,
      openAuthModal,
      closeAuthModal,
      login,
      register,
      logout,
    }),
    [
      user,
      isLoading,
      authModalOpen,
      authModalInitialTab,
      openAuthModal,
      closeAuthModal,
      login,
      register,
      logout,
    ],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useOptionalAuth(): AuthContextValue | null {
  return useContext(AuthContext);
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error('useAuth must be used within an AuthProvider');
  }
  return ctx;
}
