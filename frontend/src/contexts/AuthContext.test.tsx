import { act, renderHook, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AuthProvider, useAuth } from '../contexts/AuthContext';
import * as authApi from '../lib/authApi';
import { clearAccessToken, getAccessToken } from '../lib/authTokenStore';
import { MarketApiError } from '../lib/marketApi';
import type { AuthTokenResponse } from '../types/auth';

const SAMPLE_JWT =
  'eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiJ1c2VyLTEifQ.signature123';
const REFRESHED_JWT =
  'eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiJ1c2VyLTEifQ.signature456';

const SAMPLE_AUTH_RESPONSE: AuthTokenResponse = {
  access_token: SAMPLE_JWT,
  token_type: 'bearer',
  expires_in: 900,
  user: {
    id: '33333333-3333-4333-8333-333333333333',
    email: 'investor@scryer.pl',
    role: 'user',
    created_at: 1797190245,
  },
};

function assertNoTokensInWebStorage(forbiddenTokens: string[]): void {
  for (const storage of [window.localStorage, window.sessionStorage]) {
    expect(storage.getItem('access_token')).toBeNull();
    expect(storage.getItem('refresh_token')).toBeNull();
    for (let i = 0; i < storage.length; i += 1) {
      const key = storage.key(i);
      if (!key) continue;
      const value = storage.getItem(key) ?? '';
      expect(key.toLowerCase()).not.toContain('token');
      expect(value).not.toContain('eyJhbGci');
      for (const token of forbiddenTokens) {
        expect(value).not.toContain(token);
      }
    }
  }
}

const wrapper = ({ children }: { children: ReactNode }) => (
  <AuthProvider>{children}</AuthProvider>
);

describe('AuthContext', () => {
  beforeEach(() => {
    clearAccessToken();
    window.localStorage.clear();
    window.sessionStorage.clear();
  });

  afterEach(() => {
    clearAccessToken();
    vi.restoreAllMocks();
  });

  it('performs silent refresh on mount and keeps access token strictly in RAM (never web storage)', async () => {
    const setItemSpy = vi.spyOn(Storage.prototype, 'setItem');
    vi.spyOn(authApi, 'refreshSession').mockResolvedValue({
      ...SAMPLE_AUTH_RESPONSE,
      access_token: REFRESHED_JWT,
    });

    const { result } = renderHook(() => useAuth(), { wrapper });

    await waitFor(() => {
      expect(result.current.isLoading).toBe(false);
    });

    expect(result.current.isAuthenticated).toBe(true);
    expect(result.current.user?.email).toBe('investor@scryer.pl');
    expect(getAccessToken()).toBe(REFRESHED_JWT);
    expect(setItemSpy).not.toHaveBeenCalled();
    assertNoTokensInWebStorage([SAMPLE_JWT, REFRESHED_JWT]);
  });

  it('falls back cleanly to anonymous Demo Mode when silent refresh returns 401', async () => {
    vi.spyOn(authApi, 'refreshSession').mockRejectedValue(
      new MarketApiError('ERR_INVALID_REFRESH_TOKEN', {}, 401),
    );

    const { result } = renderHook(() => useAuth(), { wrapper });

    await waitFor(() => {
      expect(result.current.isLoading).toBe(false);
    });

    expect(result.current.isAuthenticated).toBe(false);
    expect(result.current.user).toBeNull();
    expect(getAccessToken()).toBeNull();
    assertNoTokensInWebStorage([SAMPLE_JWT, REFRESHED_JWT]);
  });

  it('handles login, register, and logout state transitions without ever writing JWTs to storage', async () => {
    const setItemSpy = vi.spyOn(Storage.prototype, 'setItem');
    vi.spyOn(authApi, 'refreshSession').mockRejectedValue(
      new MarketApiError('ERR_INVALID_REFRESH_TOKEN', {}, 401),
    );
    const loginSpy = vi.spyOn(authApi, 'loginUser').mockResolvedValue(SAMPLE_AUTH_RESPONSE);
    const registerSpy = vi.spyOn(authApi, 'registerUser').mockResolvedValue({
      ...SAMPLE_AUTH_RESPONSE,
      access_token: REFRESHED_JWT,
    });
    const logoutSpy = vi.spyOn(authApi, 'logoutUser').mockResolvedValue({ logged_out: true });

    const { result } = renderHook(() => useAuth(), { wrapper });

    await waitFor(() => {
      expect(result.current.isLoading).toBe(false);
    });

    // Open & close modal controls
    act(() => {
      result.current.openAuthModal();
    });
    expect(result.current.authModalOpen).toBe(true);

    // Login
    await act(async () => {
      await result.current.login('investor@scryer.pl', 'StrongPass123!');
    });

    expect(loginSpy).toHaveBeenCalledWith({
      email: 'investor@scryer.pl',
      password: 'StrongPass123!',
    });
    expect(result.current.isAuthenticated).toBe(true);
    expect(result.current.user?.email).toBe('investor@scryer.pl');
    expect(result.current.authModalOpen).toBe(false);
    expect(getAccessToken()).toBe(SAMPLE_JWT);
    expect(setItemSpy).not.toHaveBeenCalled();
    assertNoTokensInWebStorage([SAMPLE_JWT, REFRESHED_JWT]);

    // Logout
    await act(async () => {
      await result.current.logout();
    });

    expect(logoutSpy).toHaveBeenCalledTimes(1);
    expect(result.current.isAuthenticated).toBe(false);
    expect(result.current.user).toBeNull();
    expect(getAccessToken()).toBeNull();
    assertNoTokensInWebStorage([SAMPLE_JWT, REFRESHED_JWT]);

    // Register
    await act(async () => {
      await result.current.register('new@scryer.pl', 'StrongPass123!');
    });

    expect(registerSpy).toHaveBeenCalledWith({
      email: 'new@scryer.pl',
      password: 'StrongPass123!',
    });
    expect(result.current.isAuthenticated).toBe(true);
    expect(getAccessToken()).toBe(REFRESHED_JWT);
    expect(setItemSpy).not.toHaveBeenCalled();
    assertNoTokensInWebStorage([SAMPLE_JWT, REFRESHED_JWT]);
  });
});
