import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { I18nextProvider } from 'react-i18next';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AuthProvider, useAuth } from '../contexts/AuthContext';
import { i18n } from '../i18n';
import en from '../i18n/locales/en.json';
import pl from '../i18n/locales/pl.json';
import * as authApi from '../lib/authApi';
import { clearAccessToken } from '../lib/authTokenStore';
import { MarketApiError } from '../lib/marketApi';
import type { AuthTokenResponse } from '../types/auth';
import { AuthModal } from './AuthModal';

const SAMPLE_AUTH_RESPONSE: AuthTokenResponse = {
  access_token: 'eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiJ1MSJ9.sig',
  token_type: 'bearer',
  expires_in: 900,
  user: {
    id: '44444444-4444-4444-8444-444444444444',
    email: 'trader@scryer.pl',
    role: 'user',
    created_at: 1797190245,
  },
};

function ModalTestHarness() {
  const { authModalOpen, openAuthModal, isAuthenticated, user } = useAuth();
  return (
    <div>
      <button type="button" data-testid="test-open-auth-modal" onClick={openAuthModal}>
        Open
      </button>
      <span data-testid="test-auth-status">
        {isAuthenticated ? user?.email : 'anonymous'}
      </span>
      <span data-testid="test-modal-open-flag">{String(authModalOpen)}</span>
      <AuthModal />
    </div>
  );
}

async function renderOpenAuthModal() {
  vi.spyOn(authApi, 'refreshSession').mockRejectedValue(
    new MarketApiError('ERR_INVALID_REFRESH_TOKEN', {}, 401),
  );

  render(
    <I18nextProvider i18n={i18n}>
      <AuthProvider>
        <ModalTestHarness />
      </AuthProvider>
    </I18nextProvider>,
  );

  await waitFor(() => {
    expect(screen.getByTestId('test-open-auth-modal')).toBeInTheDocument();
  });

  fireEvent.click(screen.getByTestId('test-open-auth-modal'));
  return screen.getByRole('dialog');
}

describe('AuthModal', () => {
  beforeEach(async () => {
    clearAccessToken();
    await i18n.changeLanguage('en');
  });

  afterEach(() => {
    clearAccessToken();
    vi.restoreAllMocks();
  });

  it('switches between Sign In and Register tabs and enforces client validation', async () => {
    const loginSpy = vi.spyOn(authApi, 'loginUser');
    const registerSpy = vi.spyOn(authApi, 'registerUser');

    await renderOpenAuthModal();

    const signInTab = screen.getByTestId('auth-tab-login');
    const registerTab = screen.getByTestId('auth-tab-register');
    expect(signInTab).toHaveAttribute('aria-selected', 'true');
    expect(registerTab).toHaveAttribute('aria-selected', 'false');

    // Switch to Register tab
    fireEvent.click(registerTab);
    expect(registerTab).toHaveAttribute('aria-selected', 'true');
    expect(signInTab).toHaveAttribute('aria-selected', 'false');

    // Short password rejected client-side without calling API
    fireEvent.change(screen.getByTestId('auth-email-input'), {
      target: { value: 'trader@scryer.pl' },
    });
    fireEvent.change(screen.getByTestId('auth-password-input'), {
      target: { value: 'short' },
    });
    fireEvent.change(screen.getByTestId('auth-confirm-password-input'), {
      target: { value: 'short' },
    });
    fireEvent.submit(screen.getByTestId('auth-form'));

    expect(screen.getByTestId('auth-error-banner')).toBeInTheDocument();
    expect(registerSpy).not.toHaveBeenCalled();

    // Password mismatch rejected client-side without calling API
    fireEvent.change(screen.getByTestId('auth-password-input'), {
      target: { value: 'StrongPass123!' },
    });
    fireEvent.change(screen.getByTestId('auth-confirm-password-input'), {
      target: { value: 'DifferentPass123!' },
    });
    fireEvent.submit(screen.getByTestId('auth-form'));

    expect(screen.getByTestId('auth-error-banner')).toBeInTheDocument();
    expect(registerSpy).not.toHaveBeenCalled();
    expect(loginSpy).not.toHaveBeenCalled();
  });

  it('submits login and register forms and closes modal on success', async () => {
    const loginSpy = vi.spyOn(authApi, 'loginUser').mockResolvedValue(SAMPLE_AUTH_RESPONSE);

    await renderOpenAuthModal();

    fireEvent.change(screen.getByTestId('auth-email-input'), {
      target: { value: 'trader@scryer.pl' },
    });
    fireEvent.change(screen.getByTestId('auth-password-input'), {
      target: { value: 'StrongPass123!' },
    });
    fireEvent.submit(screen.getByTestId('auth-form'));

    await waitFor(() => {
      expect(screen.getByTestId('test-auth-status')).toHaveTextContent('trader@scryer.pl');
    });
    expect(loginSpy).toHaveBeenCalledWith({
      email: 'trader@scryer.pl',
      password: 'StrongPass123!',
    });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('submits register form when valid and renders mapped API error banners on failure', async () => {
    const registerSpy = vi
      .spyOn(authApi, 'registerUser')
      .mockRejectedValueOnce(new MarketApiError('ERR_EMAIL_ALREADY_REGISTERED', {}, 409))
      .mockResolvedValueOnce(SAMPLE_AUTH_RESPONSE);

    await renderOpenAuthModal();

    fireEvent.click(screen.getByTestId('auth-tab-register'));
    fireEvent.change(screen.getByTestId('auth-email-input'), {
      target: { value: 'trader@scryer.pl' },
    });
    fireEvent.change(screen.getByTestId('auth-password-input'), {
      target: { value: 'StrongPass123!' },
    });
    fireEvent.change(screen.getByTestId('auth-confirm-password-input'), {
      target: { value: 'StrongPass123!' },
    });
    fireEvent.submit(screen.getByTestId('auth-form'));

    await waitFor(() => {
      expect(screen.getByTestId('auth-error-banner')).toHaveTextContent(
        en.errors.ERR_EMAIL_ALREADY_REGISTERED,
      );
    });
    expect(registerSpy).toHaveBeenCalledTimes(1);
    expect(screen.getByRole('dialog')).toBeInTheDocument();

    // Retry succeeds
    fireEvent.submit(screen.getByTestId('auth-form'));
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
  });

  it('closes on Escape key press', async () => {
    await renderOpenAuthModal();
    expect(screen.getByRole('dialog')).toBeInTheDocument();

    fireEvent.keyDown(window, { key: 'Escape' });

    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
    expect(screen.getByTestId('test-modal-open-flag')).toHaveTextContent('false');
  });

  it('includes all required v3.B auth/RBAC/IDOR error translations in EN and PL', () => {
    const requiredV3bErrors = [
      'ERR_INVALID_CREDENTIALS',
      'ERR_EMAIL_ALREADY_REGISTERED',
      'ERR_AUTHENTICATION_REQUIRED',
      'ERR_INVALID_ACCESS_TOKEN',
      'ERR_INVALID_REFRESH_TOKEN',
      'ERR_REFRESH_TOKEN_EXPIRED',
      'ERR_REFRESH_TOKEN_REUSED',
      'ERR_ACCOUNT_DISABLED',
      'ERR_AUTH_RATE_LIMITED',
      'ERR_FORBIDDEN',
      'ERR_ADMIN_REQUIRED',
      'ERR_DEMO_PORTFOLIO_PROTECTED',
    ] as const;

    const enErrors = en.errors as Record<string, string>;
    const plErrors = pl.errors as Record<string, string>;

    for (const code of requiredV3bErrors) {
      expect((enErrors[code] ?? '').trim().length, `en.errors.${code}`).toBeGreaterThan(0);
      expect((plErrors[code] ?? '').trim().length, `pl.errors.${code}`).toBeGreaterThan(0);
    }
  });
});
