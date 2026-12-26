import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { createRef } from 'react';
import { I18nextProvider } from 'react-i18next';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { i18n } from '../i18n';
import en from '../i18n/locales/en.json';
import pl from '../i18n/locales/pl.json';
import { formatTimestamp } from '../lib/formatters';
import type { SystemHealthResponse } from '../types/health';
import { SystemHealthPopover, type SystemHealthPopoverProps } from './SystemHealthPopover';

const SAMPLE_TS = 1797190245; // 2026-12-13T19:30:45Z

function makeHealth(overrides: Partial<SystemHealthResponse> = {}): SystemHealthResponse {
  return {
    status: 'OK',
    service: 'scryer-backend',
    timestamp_utc: SAMPLE_TS,
    uptime_seconds: 93784, // 1d 2h 3m 4s
    ws_active_connections: 7,
    dependencies: {
      timescaledb: { status: 'OK', latency_ms: 2.4, error_code: null },
      redis: { status: 'OK', latency_ms: 0.8, error_code: null },
    },
    workers: {
      binance_ws: {
        status: 'OK',
        last_success_at: SAMPLE_TS,
        feed_staleness_seconds: 1.5,
        consecutive_errors: 0,
        last_error_code: null,
      },
      equity_feed: {
        status: 'OK',
        last_success_at: SAMPLE_TS - 3600,
        feed_staleness_seconds: 3600,
        consecutive_errors: 0,
        last_error_code: null,
      },
      nbp_fx: {
        status: 'OK',
        last_success_at: SAMPLE_TS - 7200,
        feed_staleness_seconds: 7200,
        consecutive_errors: 0,
        last_error_code: null,
      },
      anomaly_engine: {
        status: 'OK',
        last_success_at: SAMPLE_TS - 12,
        feed_staleness_seconds: 12,
        consecutive_errors: 0,
        last_error_code: null,
      },
      alert_dispatcher: {
        status: 'OK',
        last_success_at: SAMPLE_TS - 5,
        feed_staleness_seconds: 5,
        consecutive_errors: 0,
        last_error_code: null,
      },
      sec_edgar: {
        status: 'OK',
        last_success_at: SAMPLE_TS - 900,
        feed_staleness_seconds: 900,
        consecutive_errors: 0,
        last_error_code: null,
      },
    },
    ...overrides,
  };
}

function renderPopover(props: Partial<SystemHealthPopoverProps> = {}) {
  const triggerRef = props.triggerRef ?? createRef<HTMLButtonElement>();
  const onClose = props.onClose ?? vi.fn();

  const view = render(
    <I18nextProvider i18n={i18n}>
      <div>
        <button ref={triggerRef} type="button" data-testid="mock-trigger">
          Trigger
        </button>
        <div data-testid="outside-area">Outside</div>
        <SystemHealthPopover
          open={props.open ?? true}
          health={props.health !== undefined ? props.health : makeHealth()}
          healthError={props.healthError ?? false}
          timezoneMode={props.timezoneMode ?? 'UTC'}
          triggerRef={triggerRef}
          onClose={onClose}
        />
      </div>
    </I18nextProvider>,
  );

  return { ...view, triggerRef, onClose };
}

describe('SystemHealthPopover', () => {
  beforeEach(async () => {
    localStorage.clear();
    await i18n.changeLanguage('en');
  });

  it('omits role="dialog" when closed and opens/closes via close button, Escape, and click-outside', () => {
    const onClose = vi.fn();
    const triggerRef = createRef<HTMLButtonElement>();

    const { rerender } = render(
      <I18nextProvider i18n={i18n}>
        <div>
          <button ref={triggerRef} type="button" data-testid="mock-trigger">
            Trigger
          </button>
          <div data-testid="outside-area">Outside</div>
          <SystemHealthPopover
            open={false}
            health={makeHealth()}
            healthError={false}
            timezoneMode="UTC"
            triggerRef={triggerRef}
            onClose={onClose}
          />
        </div>
      </I18nextProvider>,
    );

    expect(screen.queryByRole('dialog')).toBeNull();

    rerender(
      <I18nextProvider i18n={i18n}>
        <div>
          <button ref={triggerRef} type="button" data-testid="mock-trigger">
            Trigger
          </button>
          <div data-testid="outside-area">Outside</div>
          <SystemHealthPopover
            open={true}
            health={makeHealth()}
            healthError={false}
            timezoneMode="UTC"
            triggerRef={triggerRef}
            onClose={onClose}
          />
        </div>
      </I18nextProvider>,
    );

    const dialog = screen.getByRole('dialog');
    expect(dialog).toHaveAttribute('aria-modal', 'false');

    // Clicking inside dialog or on trigger button must NOT trigger onClose
    fireEvent.mouseDown(dialog);
    fireEvent.click(dialog);
    fireEvent.mouseDown(screen.getByTestId('mock-trigger'));
    fireEvent.click(screen.getByTestId('mock-trigger'));
    expect(onClose).not.toHaveBeenCalled();

    // Clicking close button triggers onClose
    fireEvent.click(screen.getByTestId('system-health-popover-close'));
    expect(onClose).toHaveBeenCalledTimes(1);

    // Pressing Escape triggers onClose
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(onClose).toHaveBeenCalledTimes(2);

    // Clicking outside triggers onClose
    fireEvent.mouseDown(screen.getByTestId('outside-area'));
    expect(onClose).toHaveBeenCalledTimes(3);
  });

  it('renders OK state with uptime, ws_active_connections, dependencies, and all 6 workers', () => {
    renderPopover({ health: makeHealth() });

    const dialog = screen.getByRole('dialog');
    expect(within(dialog).getByText(en.status.popover.title)).toBeInTheDocument();
    expect(screen.getByTestId('popover-uptime')).toHaveTextContent('1d 2h 3m 4s');
    expect(screen.getByTestId('popover-ws-connections')).toHaveTextContent('7');

    expect(within(dialog).getByText(en.status.dbLabel)).toBeInTheDocument();
    expect(within(dialog).getByText(en.status.redisLabel)).toBeInTheDocument();

    const binanceRow = screen.getByTestId('worker-row-binance_ws');
    const equityRow = screen.getByTestId('worker-row-equity_feed');
    const nbpRow = screen.getByTestId('worker-row-nbp_fx');
    const anomalyRow = screen.getByTestId('worker-row-anomaly_engine');
    const dispatcherRow = screen.getByTestId('worker-row-alert_dispatcher');
    const secRow = screen.getByTestId('worker-row-sec_edgar');

    expect(within(binanceRow).getByText(en.status.workers.binance_ws)).toBeInTheDocument();
    expect(within(binanceRow).getByText(en.status.sysState.OK)).toBeInTheDocument();
    expect(within(binanceRow).getByText('1.5s')).toBeInTheDocument();

    expect(within(equityRow).getByText(en.status.workers.equity_feed)).toBeInTheDocument();
    expect(within(equityRow).getByText(en.status.sysState.OK)).toBeInTheDocument();
    expect(within(equityRow).getByText('1h')).toBeInTheDocument();

    expect(within(nbpRow).getByText(en.status.workers.nbp_fx)).toBeInTheDocument();
    expect(within(nbpRow).getByText(en.status.sysState.OK)).toBeInTheDocument();
    expect(within(nbpRow).getByText('2h')).toBeInTheDocument();

    expect(within(anomalyRow).getByText(en.status.workers.anomaly_engine)).toBeInTheDocument();
    expect(within(anomalyRow).getByText(en.status.sysState.OK)).toBeInTheDocument();
    expect(within(anomalyRow).getByText('12s')).toBeInTheDocument();

    expect(within(dispatcherRow).getByText(en.status.workers.alert_dispatcher)).toBeInTheDocument();
    expect(within(dispatcherRow).getByText(en.status.sysState.OK)).toBeInTheDocument();
    expect(within(dispatcherRow).getByText('5s')).toBeInTheDocument();

    expect(within(secRow).getByText(en.status.workers.sec_edgar)).toBeInTheDocument();
    expect(within(secRow).getByText(en.status.sysState.OK)).toBeInTheDocument();
    expect(within(secRow).getByText('15m')).toBeInTheDocument();
  });

  it('renders DEGRADED and DOWN states with translated error codes and network failure fallback', () => {
    const degradedHealth = makeHealth({
      status: 'DEGRADED',
      workers: {
        binance_ws: {
          status: 'DEGRADED',
          last_success_at: SAMPLE_TS - 25,
          feed_staleness_seconds: 25,
          consecutive_errors: 2,
          last_error_code: 'ERR_BINANCE_WS_DISCONNECTED',
        },
        equity_feed: {
          status: 'OK',
          last_success_at: SAMPLE_TS,
          feed_staleness_seconds: 10,
          consecutive_errors: 0,
          last_error_code: null,
        },
        nbp_fx: {
          status: 'OK',
          last_success_at: SAMPLE_TS,
          feed_staleness_seconds: 20,
          consecutive_errors: 0,
          last_error_code: null,
        },
        anomaly_engine: {
          status: 'OK',
          last_success_at: SAMPLE_TS,
          feed_staleness_seconds: 8,
          consecutive_errors: 0,
          last_error_code: null,
        },
        alert_dispatcher: {
          status: 'OK',
          last_success_at: SAMPLE_TS,
          feed_staleness_seconds: 3,
          consecutive_errors: 0,
          last_error_code: null,
        },
        sec_edgar: {
          status: 'OK',
          last_success_at: SAMPLE_TS - 900,
          feed_staleness_seconds: 900,
          consecutive_errors: 0,
          last_error_code: null,
        },
      },
    });

    const { rerender } = renderPopover({ health: degradedHealth });
    const binanceRow = screen.getByTestId('worker-row-binance_ws');
    expect(within(binanceRow).getByText(en.status.sysState.DEGRADED)).toBeInTheDocument();
    expect(within(binanceRow).getByText('2x')).toBeInTheDocument();
    expect(
      within(binanceRow).getByText(en.errors.ERR_BINANCE_WS_DISCONNECTED),
    ).toBeInTheDocument();

    const downHealth = makeHealth({
      status: 'DOWN',
      dependencies: {
        timescaledb: { status: 'DOWN', latency_ms: null, error_code: 'ERR_DB_UNAVAILABLE' },
        redis: { status: 'OK', latency_ms: 0.9, error_code: null },
      },
      workers: {
        ...degradedHealth.workers,
        nbp_fx: {
          status: 'DOWN',
          last_success_at: null,
          feed_staleness_seconds: null,
          consecutive_errors: 4,
          last_error_code: 'ERR_NBP_FX_FETCH_FAILED',
        },
      },
    });

    const triggerRef = createRef<HTMLButtonElement>();
    rerender(
      <I18nextProvider i18n={i18n}>
        <SystemHealthPopover
          open={true}
          health={downHealth}
          healthError={false}
          timezoneMode="UTC"
          triggerRef={triggerRef}
          onClose={vi.fn()}
        />
      </I18nextProvider>,
    );

    expect(screen.getByText(en.errors.ERR_DB_UNAVAILABLE)).toBeInTheDocument();
    const nbpRow = screen.getByTestId('worker-row-nbp_fx');
    expect(within(nbpRow).getByText(en.status.sysState.DOWN)).toBeInTheDocument();
    expect(within(nbpRow).getByText('4x')).toBeInTheDocument();
    expect(within(nbpRow).getByText(en.errors.ERR_NBP_FX_FETCH_FAILED)).toBeInTheDocument();

    // Unreachable backend fallback (health=null, healthError=true)
    rerender(
      <I18nextProvider i18n={i18n}>
        <SystemHealthPopover
          open={true}
          health={null}
          healthError={true}
          timezoneMode="UTC"
          triggerRef={triggerRef}
          onClose={vi.fn()}
        />
      </I18nextProvider>,
    );

    expect(screen.getByText(en.errors.ERR_NETWORK)).toBeInTheDocument();
    expect(screen.getAllByText(en.status.popover.unavailable).length).toBeGreaterThanOrEqual(3);
    expect(screen.getByTestId('popover-uptime')).toHaveTextContent(en.status.noTickYet);
    expect(screen.getByTestId('popover-ws-connections')).toHaveTextContent(en.status.noTickYet);
  });

  it('switches EN | PL immediately and respects UTC | Local timestamp formatting', async () => {
    const triggerRef = createRef<HTMLButtonElement>();
    const health = makeHealth({ status: 'DEGRADED' });

    const { rerender } = renderPopover({ health, timezoneMode: 'UTC', triggerRef });

    const expectedUtcEn = formatTimestamp(SAMPLE_TS, 'en', 'UTC');
    const binanceRow = screen.getByTestId('worker-row-binance_ws');
    expect(within(binanceRow).getByText(expectedUtcEn)).toBeInTheDocument();

    // Switch to Local timezone
    rerender(
      <I18nextProvider i18n={i18n}>
        <SystemHealthPopover
          open={true}
          health={health}
          healthError={false}
          timezoneMode="LOCAL"
          triggerRef={triggerRef}
          onClose={vi.fn()}
        />
      </I18nextProvider>,
    );

    const expectedLocalEn = formatTimestamp(SAMPLE_TS, 'en', 'LOCAL');
    expect(within(screen.getByTestId('worker-row-binance_ws')).getByText(expectedLocalEn)).toBeInTheDocument();

    // Switch language to Polish
    await act(async () => {
      await i18n.changeLanguage('pl');
    });

    expect(screen.getByText(pl.status.popover.title)).toBeInTheDocument();
    expect(screen.getByText(pl.status.sysState.DEGRADED)).toBeInTheDocument();
    expect(screen.getByText(pl.status.workers.binance_ws)).toBeInTheDocument();
    expect(screen.getByText(pl.status.workers.equity_feed)).toBeInTheDocument();
    expect(screen.getByText(pl.status.workers.nbp_fx)).toBeInTheDocument();
    expect(screen.getByText(pl.status.workers.anomaly_engine)).toBeInTheDocument();
    expect(screen.getByText(pl.status.workers.alert_dispatcher)).toBeInTheDocument();
    expect(screen.getByText(pl.status.workers.sec_edgar)).toBeInTheDocument();

    const expectedLocalPl = formatTimestamp(SAMPLE_TS, 'pl', 'LOCAL');
    expect(within(screen.getByTestId('worker-row-binance_ws')).getByText(expectedLocalPl)).toBeInTheDocument();
  });
});
