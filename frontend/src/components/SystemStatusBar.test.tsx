import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { I18nextProvider } from 'react-i18next';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { i18n, LANGUAGE_STORAGE_KEY } from '../i18n';
import en from '../i18n/locales/en.json';
import pl from '../i18n/locales/pl.json';
import { fetchReadyHealth } from '../lib/healthApi';
import { SystemStatusBar } from './SystemStatusBar';

vi.mock('../lib/healthApi', () => ({
  fetchReadyHealth: vi.fn(),
}));

const mockedFetchReadyHealth = vi.mocked(fetchReadyHealth);

function renderStatusBar(props: Parameters<typeof SystemStatusBar>[0] = {}) {
  return render(
    <I18nextProvider i18n={i18n}>
      <SystemStatusBar {...props} />
    </I18nextProvider>,
  );
}

describe('SystemStatusBar', () => {
  beforeEach(async () => {
    localStorage.clear();
    await i18n.changeLanguage('en');
    mockedFetchReadyHealth.mockResolvedValue({
      status: 'ready',
      service: 'scryer-backend',
      timestamp_utc: '2026-12-13T18:00:00Z',
      dependencies: {
        timescaledb: { status: 'up', latency_ms: 1.5, detail: null },
        redis: { status: 'up', latency_ms: 0.5, detail: null },
      },
    });
  });

  it('renders LIVE, RECONNECTING, and STALE states along with dependency readiness', async () => {
    const { rerender } = renderStatusBar({
      feedStatus: 'LIVE',
      lastTickTime: 1797190245,
      timezoneMode: 'UTC',
    });

    expect(screen.getByText(en.status.feed.LIVE)).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.getByText(en.status.dbLabel)).toBeInTheDocument();
      expect(screen.getByText(en.status.redisLabel)).toBeInTheDocument();
    });

    rerender(
      <I18nextProvider i18n={i18n}>
        <SystemStatusBar feedStatus="RECONNECTING" timezoneMode="UTC" />
      </I18nextProvider>,
    );
    expect(screen.getByText(en.status.feed.RECONNECTING)).toBeInTheDocument();

    rerender(
      <I18nextProvider i18n={i18n}>
        <SystemStatusBar feedStatus="STALE" timezoneMode="UTC" />
      </I18nextProvider>,
    );
    expect(screen.getByText(en.status.feed.STALE)).toBeInTheDocument();
  });

  it('toggles EN | PL immediately and persists scryer.language in localStorage', async () => {
    renderStatusBar({
      feedStatus: 'LIVE',
      timezoneMode: 'UTC',
    });

    await waitFor(() => {
      expect(screen.getByText(en.status.dbLabel)).toBeInTheDocument();
    });
    expect(screen.getByText(en.status.feed.LIVE)).toBeInTheDocument();

    const plButton = screen.getByRole('button', { name: en.status.langPl });
    fireEvent.click(plButton);

    await waitFor(() => {
      expect(screen.getByText(pl.status.feed.LIVE)).toBeInTheDocument();
    });
    expect(localStorage.getItem(LANGUAGE_STORAGE_KEY)).toBe('pl');
    expect(i18n.language).toBe('pl');

    const enButton = screen.getByRole('button', { name: pl.status.langEn });
    fireEvent.click(enButton);

    await waitFor(() => {
      expect(screen.getByText(en.status.feed.LIVE)).toBeInTheDocument();
    });
    expect(localStorage.getItem(LANGUAGE_STORAGE_KEY)).toBe('en');
  });

  it('invokes timezone toggle handler between UTC and Local', async () => {
    const onToggleTimezone = vi.fn();
    const { rerender } = renderStatusBar({
      feedStatus: 'LIVE',
      timezoneMode: 'UTC',
      onToggleTimezone,
    });

    await waitFor(() => {
      expect(screen.getByText(en.status.dbLabel)).toBeInTheDocument();
    });

    const tzToggle = screen.getByRole('button', { name: /UTC/i });
    fireEvent.click(tzToggle);
    expect(onToggleTimezone).toHaveBeenCalledTimes(1);

    rerender(
      <I18nextProvider i18n={i18n}>
        <SystemStatusBar
          feedStatus="LIVE"
          timezoneMode="LOCAL"
          onToggleTimezone={onToggleTimezone}
        />
      </I18nextProvider>,
    );
    expect(screen.getByRole('button', { name: new RegExp(en.status.tzLocal, 'i') })).toBeInTheDocument();
  });
});
