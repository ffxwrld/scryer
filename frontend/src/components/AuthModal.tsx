import { AlertCircle, ShieldCheck, X } from 'lucide-react';
import { type FormEvent, useEffect, useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { type AuthModalTab, useOptionalAuth } from '../contexts/AuthContext';
import { MarketApiError } from '../lib/marketApi';
import type { LoginPayload, RegisterPayload } from '../types/auth';

export interface AuthModalProps {
  open?: boolean;
  initialTab?: AuthModalTab;
  onClose?: () => void;
  onLogin?: (payload: LoginPayload) => Promise<unknown>;
  onRegister?: (payload: RegisterPayload) => Promise<unknown>;
}

const EMAIL_PATTERN = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

export function AuthModal({
  open,
  initialTab,
  onClose,
  onLogin,
  onRegister,
}: AuthModalProps) {
  const { t } = useTranslation();
  const auth = useOptionalAuth();
  const titleId = useId();

  const isOpen = open ?? auth?.authModalOpen ?? false;
  const effectiveInitialTab = initialTab ?? auth?.authModalInitialTab ?? 'login';
  const handleClose = onClose ?? auth?.closeAuthModal ?? (() => {});

  const [activeTab, setActiveTab] = useState<AuthModalTab>(effectiveInitialTab);
  const [email, setEmail] = useState<string>('');
  const [password, setPassword] = useState<string>('');
  const [confirmPassword, setConfirmPassword] = useState<string>('');
  const [errorText, setErrorText] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState<boolean>(false);

  const emailInputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (isOpen) {
      setActiveTab(effectiveInitialTab);
      setErrorText(null);
      setSubmitting(false);
      // Focus email input on open without stealing focus mid-typing
      const frame = window.requestAnimationFrame(() => {
        emailInputRef.current?.focus();
      });
      return () => window.cancelAnimationFrame(frame);
    }

    setEmail('');
    setPassword('');
    setConfirmPassword('');
    setErrorText(null);
    setSubmitting(false);
    return undefined;
  }, [isOpen, effectiveInitialTab]);

  useEffect(() => {
    if (!isOpen) {
      return undefined;
    }

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !submitting) {
        handleClose();
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => {
      window.removeEventListener('keydown', handleKeyDown);
    };
  }, [isOpen, handleClose, submitting]);

  if (!isOpen) {
    return null;
  }

  const handleTabSwitch = (nextTab: AuthModalTab) => {
    if (submitting || nextTab === activeTab) {
      return;
    }
    setActiveTab(nextTab);
    setErrorText(null);
  };

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (submitting) {
      return;
    }

    const normalizedEmail = email.trim().toLowerCase();
    if (!normalizedEmail || !EMAIL_PATTERN.test(normalizedEmail)) {
      setErrorText(t('auth.validation.invalidEmail'));
      return;
    }

    if (activeTab === 'login') {
      if (password.length === 0) {
        setErrorText(t('auth.validation.passwordRequired'));
        return;
      }
    } else {
      if (password.length < 8) {
        setErrorText(t('auth.validation.passwordMinLength'));
        return;
      }
      if (password !== confirmPassword) {
        setErrorText(t('auth.validation.passwordsMismatch'));
        return;
      }
    }

    const submitLogin = onLogin ?? auth?.login;
    const submitRegister = onRegister ?? auth?.register;

    if (activeTab === 'login' && !submitLogin) {
      setErrorText(t('errors.ERR_UNKNOWN'));
      return;
    }
    if (activeTab === 'register' && !submitRegister) {
      setErrorText(t('errors.ERR_UNKNOWN'));
      return;
    }

    setErrorText(null);
    setSubmitting(true);

    try {
      if (activeTab === 'login') {
        await submitLogin!({ email: normalizedEmail, password });
      } else {
        await submitRegister!({ email: normalizedEmail, password });
      }
      setSubmitting(false);
      handleClose();
    } catch (err: unknown) {
      setSubmitting(false);
      if (err instanceof MarketApiError) {
        const retrySeconds =
          typeof err.meta.retry_after_seconds === 'number' ||
          typeof err.meta.retry_after_seconds === 'string'
            ? String(err.meta.retry_after_seconds)
            : '';
        const status =
          typeof err.meta.status === 'number' || typeof err.meta.status === 'string'
            ? String(err.meta.status)
            : '';
        setErrorText(
          t(`errors.${err.errorCode}`, {
            seconds: retrySeconds,
            status,
            defaultValue: t('errors.ERR_UNKNOWN'),
          }),
        );
      } else {
        setErrorText(t('errors.ERR_UNKNOWN'));
      }
    }
  };

  return (
    <div
      data-testid="auth-modal-backdrop"
      className="fixed inset-0 z-50 flex items-center justify-center bg-canvas/75 p-4"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget && !submitting) {
          handleClose();
        }
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        data-testid="auth-modal"
        className="flex w-full max-w-md flex-col overflow-hidden rounded-sm border border-border-strong bg-surface text-text-primary"
      >
        {/* Header */}
        <div className="flex items-center justify-between border-b border-border bg-surface-elevated px-4 py-2.5">
          <h2 id={titleId} className="text-[13px] font-semibold text-text-primary">
            {activeTab === 'login' ? t('auth.loginTitle') : t('auth.registerTitle')}
          </h2>
          <button
            type="button"
            data-testid="auth-modal-close-btn"
            aria-label={t('auth.closeAria')}
            disabled={submitting}
            onClick={handleClose}
            className="btn-terminal hover-surface inline-flex h-6 w-6 items-center justify-center rounded-xs border border-border bg-canvas text-text-secondary hover:text-text-primary disabled:cursor-not-allowed disabled:text-text-disabled"
          >
            <X size={14} strokeWidth={1.75} aria-hidden="true" />
          </button>
        </div>

        {/* Mode Tabs (0ms switch) */}
        <div
          role="tablist"
          aria-label={t('auth.tabsAriaLabel')}
          className="grid grid-cols-2 border-b border-border bg-canvas/60"
        >
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === 'login'}
            data-testid="auth-tab-login"
            disabled={submitting}
            onClick={() => handleTabSwitch('login')}
            className={`h-9 border-b-2 px-3 text-xs font-semibold ${
              activeTab === 'login'
                ? 'border-accent bg-surface-selected text-text-primary'
                : 'hover-surface border-transparent text-text-secondary hover:text-text-primary'
            }`}
          >
            {t('auth.tabs.login')}
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === 'register'}
            data-testid="auth-tab-register"
            disabled={submitting}
            onClick={() => handleTabSwitch('register')}
            className={`h-9 border-b-2 px-3 text-xs font-semibold ${
              activeTab === 'register'
                ? 'border-accent bg-surface-selected text-text-primary'
                : 'hover-surface border-transparent text-text-secondary hover:text-text-primary'
            }`}
          >
            {t('auth.tabs.register')}
          </button>
        </div>

        {/* Form Body */}
        <form
          noValidate
          data-testid="auth-form"
          onSubmit={(e) => void handleSubmit(e)}
          className="space-y-3 p-4"
        >
          {errorText && (
            <div
              role="alert"
              data-testid="auth-error-banner"
              className="flex items-start gap-2 rounded-xs border border-down/40 bg-down-tint px-3 py-2 text-xs text-down"
            >
              <AlertCircle
                size={15}
                strokeWidth={1.75}
                className="mt-0.5 shrink-0"
                aria-hidden="true"
              />
              <span>{errorText}</span>
            </div>
          )}

          <div>
            <label
              htmlFor="auth-email"
              className="block text-[11px] font-medium uppercase tracking-[0.06em] text-text-secondary"
            >
              {t('auth.emailLabel')}
            </label>
            <input
              ref={emailInputRef}
              id="auth-email"
              data-testid="auth-email-input"
              type="email"
              autoComplete="email"
              maxLength={254}
              value={email}
              disabled={submitting}
              onChange={(e) => setEmail(e.target.value)}
              placeholder={t('auth.emailPlaceholder')}
              className="mt-1 h-8 w-full rounded-xs border border-border-strong bg-canvas px-2.5 text-xs text-text-primary placeholder:text-text-muted focus-visible:outline-2 focus-visible:outline-accent disabled:cursor-not-allowed disabled:text-text-disabled"
            />
          </div>

          <div>
            <label
              htmlFor="auth-password"
              className="block text-[11px] font-medium uppercase tracking-[0.06em] text-text-secondary"
            >
              {t('auth.passwordLabel')}
            </label>
            <input
              id="auth-password"
              data-testid="auth-password-input"
              type="password"
              autoComplete={activeTab === 'login' ? 'current-password' : 'new-password'}
              maxLength={128}
              value={password}
              disabled={submitting}
              onChange={(e) => setPassword(e.target.value)}
              placeholder={
                activeTab === 'login'
                  ? t('auth.passwordPlaceholder')
                  : t('auth.newPasswordPlaceholder')
              }
              className="mt-1 h-8 w-full rounded-xs border border-border-strong bg-canvas px-2.5 text-xs text-text-primary placeholder:text-text-muted focus-visible:outline-2 focus-visible:outline-accent disabled:cursor-not-allowed disabled:text-text-disabled"
            />
          </div>

          {activeTab === 'register' && (
            <div>
              <label
                htmlFor="auth-confirm-password"
                className="block text-[11px] font-medium uppercase tracking-[0.06em] text-text-secondary"
              >
                {t('auth.confirmPasswordLabel')}
              </label>
              <input
                id="auth-confirm-password"
                data-testid="auth-confirm-password-input"
                type="password"
                autoComplete="new-password"
                maxLength={128}
                value={confirmPassword}
                disabled={submitting}
                onChange={(e) => setConfirmPassword(e.target.value)}
                placeholder={t('auth.confirmPasswordPlaceholder')}
                className="mt-1 h-8 w-full rounded-xs border border-border-strong bg-canvas px-2.5 text-xs text-text-primary placeholder:text-text-muted focus-visible:outline-2 focus-visible:outline-accent disabled:cursor-not-allowed disabled:text-text-disabled"
              />
            </div>
          )}

          <div className="flex items-center justify-end gap-2 pt-1">
            <button
              type="button"
              data-testid="auth-cancel-btn"
              disabled={submitting}
              onClick={handleClose}
              className="btn-terminal hover-surface h-8 rounded-sm border border-border bg-surface px-3 text-xs font-medium text-text-secondary hover:text-text-primary disabled:cursor-not-allowed disabled:text-text-disabled"
            >
              {t('auth.cancelBtn')}
            </button>
            <button
              type="submit"
              data-testid="auth-submit-btn"
              disabled={submitting}
              className="btn-terminal h-8 rounded-sm border border-accent bg-accent-tint px-3.5 text-xs font-semibold text-text-primary hover:bg-accent/25 disabled:cursor-not-allowed disabled:border-border disabled:bg-surface disabled:text-text-disabled"
            >
              {submitting
                ? activeTab === 'login'
                  ? t('auth.submittingLogin')
                  : t('auth.submittingRegister')
                : activeTab === 'login'
                  ? t('auth.submitLogin')
                  : t('auth.submitRegister')}
            </button>
          </div>
        </form>

        {/* Demo Mode Reassurance Footer */}
        <div className="flex items-start gap-2 border-t border-border bg-surface-elevated/70 px-4 py-2.5 text-[11px] leading-[1.4] text-text-secondary">
          <ShieldCheck
            size={14}
            strokeWidth={1.75}
            className="mt-0.5 shrink-0 text-accent"
            aria-hidden="true"
          />
          <span>{t('auth.demoReassurance')}</span>
        </div>
      </div>
    </div>
  );
}
