import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { I18nextProvider } from 'react-i18next';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { i18n, LANGUAGE_STORAGE_KEY } from '../i18n';
import en from '../i18n/locales/en.json';
import pl from '../i18n/locales/pl.json';
import { fetchSystemHealth } from '../lib/healthApi';
import type { SystemHealthResponse } from '../types/health';
import { SystemStatusBar } from './SystemStatusBar';

vi.mock('../lib/healthApi', () => ({
  fetchReadyHealth: vi.fn(),
  fetchSystemHealth: vi.fn(),
}));

const mockedFetchSystemHealth = vi.mocked(fetchSystemHealth);

function makeSystemHealth(overrides: Partial<SystemHealthResponse> = {}): SystemHealthResponse {
  return {
    status: 'OK',
    service: 'scryer-backend',
    timestamp_utc: 1797190245,
    uptime_seconds: 3661,
    ws_active_connections: 2,
    dependencies: {
      timescaledb: { status: 'OK', latency_ms: 1.5, error_code: null },
      redis: { status: 'OK', latency_ms: 0.5, error_code: null },
    },
    workers: {
      binance_ws: {
        status: 'OK',
        last_success_at: 1797190245,
        feed_staleness_seconds: 1.2,
        consecutive_errors: 0,
        last_error_code: null,
      },
      equity_feed: {
        status: 'OK',
        last_success_at: 1797190200,
        feed_staleness_seconds: 45,
        consecutive_errors: 0,
        last_error_code: null,
      },
      nbp_fx: {
        status: 'OK',
        last_success_at: 1797190100,
        feed_staleness_seconds: 145,
        consecutive_errors: 0,
        last_error_code: null,
      },
    },
    ...overrides,
  };
}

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
    mockedFetchSystemHealth.mockReset();
    mockedFetchSystemHealth.mockResolvedValue(makeSystemHealth());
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
      expect(
        within(screen.getByTestId('system-health-trigger')).getByText(en.status.sysState.OK),
      ).toBeInTheDocument();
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
      expect(screen.getByText(pl.status.systemLabel)).toBeInTheDocument();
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

  it('opens and closes SystemHealthPopover via trigger click, Escape, and click-outside', async () => {
    render(
      <I18nextProvider i18n={i18n}>
        <div>
          <div data-testid="outside-status-bar">Outside</div>
          <SystemStatusBar feedStatus="LIVE" timezoneMode="UTC" />
        </div>
      </I18nextProvider>,
    );

    const trigger = screen.getByTestId('system-health-trigger');
    await waitFor(() => {
      expect(within(trigger).getByText(en.status.sysState.OK)).toBeInTheDocument();
    });

    expect(trigger).toHaveAttribute('aria-haspopup', 'dialog');
    expect(trigger).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByRole('dialog')).toBeNull();

    // Open via trigger click
    fireEvent.click(trigger);
    expect(trigger).toHaveAttribute('aria-expanded', 'true');
    const dialog = screen.getByRole('dialog');
    expect(within(dialog).getByText(en.status.popover.title)).toBeInTheDocument();
    expect(within(dialog).getByText(en.status.workers.binance_ws)).toBeInTheDocument();

    // Close via Escape
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(trigger).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByRole('dialog')).toBeNull();

    // Re-open and close via click-outside
    fireEvent.click(trigger);
    expect(screen.getByRole('dialog')).toBeInTheDocument();
    fireEvent.mouseDown(screen.getByTestId('outside-status-bar'));
    expect(trigger).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('falls back gracefully to DOWN state when fetchSystemHealth rejects', async () => {
    mockedFetchSystemHealth.mockRejectedValueOnce(new Error('Network offline'));

    renderStatusBar({
      feedStatus: 'STALE',
      timezoneMode: 'UTC',
    });

    const trigger = screen.getByTestId('system-health-trigger');
    await waitFor(() => {
      expect(within(trigger).getByText(en.status.sysState.DOWN)).toBeInTheDocument();
    });

    // Dependencies also show DOWN fallback without crashing
    expect(screen.getAllByText(en.status.depDown).length).toBeGreaterThanOrEqual(2);

    // Opening popover displays network error message
    fireEvent.click(trigger);
    const dialog = screen.getByRole('dialog');
    expect(within(dialog).getByText(en.errors.ERR_NETWORK)).toBeInTheDocument();
  });
});
