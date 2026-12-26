import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { I18nextProvider } from 'react-i18next';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { i18n } from '../i18n';
import en from '../i18n/locales/en.json';
import pl from '../i18n/locales/pl.json';
import { formatTimestamp } from '../lib/formatters';
import type { AnomalyEventDTO } from '../types/anomaly';
import { AnomaliesTab, type AnomaliesTabProps } from './AnomaliesTab';

const SAMPLE_TS = 1797190245; // 2026-12-13T19:30:45Z

const SAMPLE_ANOMALIES: AnomalyEventDTO[] = [
  {
    id: 'anom-1',
    detected_at: SAMPLE_TS,
    symbol: 'BTCUSDT',
    anomaly_type: 'VOLUME_SPIKE',
    severity: 'CRITICAL',
    z_score: '5.4200',
    metric_value: '950.00000000',
    baseline_mean: '120.00000000',
    baseline_std: '153.13653137',
    metadata: { candle_time: 1797190200, window: 30 },
    delivery_status: 'SENT',
  },
  {
    id: 'anom-2',
    detected_at: SAMPLE_TS - 120,
    symbol: 'AAPL',
    anomaly_type: 'PRICE_MOVE',
    severity: 'HIGH',
    z_score: '-4.1500',
    metric_value: '-0.06250000',
    baseline_mean: '0.00100000',
    baseline_std: '0.01530120',
    metadata: { direction: 'DOWN', window: 30 },
    delivery_status: 'SKIPPED',
  },
  {
    id: 'anom-3',
    detected_at: SAMPLE_TS - 300,
    symbol: 'PORTFOLIO',
    anomaly_type: 'PORTFOLIO_DRAWDOWN',
    severity: 'MEDIUM',
    z_score: null,
    metric_value: '12.50000000',
    baseline_mean: null,
    baseline_std: null,
    metadata: { portfolio_id: 'demo', threshold_pct: '10.0' },
    delivery_status: 'FAILED',
  },
];

function flattenKeys(obj: Record<string, unknown>, prefix = ''): string[] {
  const keys: string[] = [];
  for (const [k, v] of Object.entries(obj)) {
    const full = prefix ? `${prefix}.${k}` : k;
    if (v !== null && typeof v === 'object' && !Array.isArray(v)) {
      keys.push(...flattenKeys(v as Record<string, unknown>, full));
    } else {
      keys.push(full);
    }
  }
  return keys.sort();
}

function renderAnomaliesTab(overrides: Partial<AnomaliesTabProps> = {}) {
  const onSelectSymbol = overrides.onSelectSymbol ?? vi.fn();
  const onRetry = overrides.onRetry ?? vi.fn();
  const props: AnomaliesTabProps = {
    anomalies: SAMPLE_ANOMALIES,
    loading: false,
    error: null,
    activeSymbol: 'BTCUSDT',
    timezoneMode: 'UTC',
    onSelectSymbol,
    onRetry,
    ...overrides,
  };
  const view = render(
    <I18nextProvider i18n={i18n}>
      <AnomaliesTab {...props} />
    </I18nextProvider>,
  );
  return { ...view, onSelectSymbol, onRetry };
}

describe('AnomaliesTab', () => {
  beforeEach(async () => {
    await i18n.changeLanguage('en');
  });

  it('renders dense rows with Intl formatting (EN | PL) and tabular-nums', async () => {
    const { rerender } = renderAnomaliesTab({ timezoneMode: 'UTC' });

    const btcRow = screen.getByTestId('anomaly-row-anom-1');
    const aaplRow = screen.getByTestId('anomaly-row-anom-2');
    const portfolioRow = screen.getByTestId('anomaly-row-anom-3');

    expect(within(btcRow).getByText('BTCUSDT')).toBeInTheDocument();
    expect(within(aaplRow).getByText('AAPL')).toBeInTheDocument();
    expect(within(portfolioRow).getByText('PORTFOLIO')).toBeInTheDocument();

    expect(within(btcRow).getByText(formatTimestamp(SAMPLE_TS, 'en', 'UTC'))).toBeInTheDocument();
    expect(btcRow.querySelector('.num-mono')).not.toBeNull();

    // Switch to Polish locale and verify Intl decimal comma + localized timestamps
    await act(async () => {
      await i18n.changeLanguage('pl');
    });
    rerender(
      <I18nextProvider i18n={i18n}>
        <AnomaliesTab
          anomalies={SAMPLE_ANOMALIES}
          loading={false}
          error={null}
          activeSymbol="BTCUSDT"
          timezoneMode="UTC"
          onSelectSymbol={vi.fn()}
          onRetry={vi.fn()}
        />
      </I18nextProvider>,
    );

    const btcRowPl = screen.getByTestId('anomaly-row-anom-1');
    expect(
      within(btcRowPl).getByText(formatTimestamp(SAMPLE_TS, 'pl', 'UTC')),
    ).toBeInTheDocument();
    expect(btcRowPl.textContent).toMatch(/5,42/);
  });

  it('filters by severity and active symbol, and clicks switch symbol except PORTFOLIO', () => {
    const onSelectSymbol = vi.fn();
    renderAnomaliesTab({ activeSymbol: 'BTCUSDT', onSelectSymbol });

    // Clicking AAPL switches symbol; clicking PORTFOLIO does NOT switch symbol
    fireEvent.click(screen.getByTestId('anomaly-row-anom-2'));
    expect(onSelectSymbol).toHaveBeenCalledTimes(1);
    expect(onSelectSymbol).toHaveBeenCalledWith('AAPL');

    fireEvent.click(screen.getByTestId('anomaly-row-anom-3'));
    expect(onSelectSymbol).toHaveBeenCalledTimes(1);

    // Filter severity -> CRITICAL
    fireEvent.click(screen.getByTestId('anomaly-filter-severity-CRITICAL'));
    expect(screen.getByTestId('anomaly-row-anom-1')).toBeInTheDocument();
    expect(screen.queryByTestId('anomaly-row-anom-2')).not.toBeInTheDocument();
    expect(screen.queryByTestId('anomaly-row-anom-3')).not.toBeInTheDocument();

    // Reset severity -> ALL, then toggle symbol -> active only (BTCUSDT)
    fireEvent.click(screen.getByTestId('anomaly-filter-severity-ALL'));
    expect(screen.getByTestId('anomaly-row-anom-2')).toBeInTheDocument();

    fireEvent.click(screen.getByTestId('anomaly-filter-symbol-ACTIVE'));
    expect(screen.getByTestId('anomaly-row-anom-1')).toBeInTheDocument();
    expect(screen.queryByTestId('anomaly-row-anom-2')).not.toBeInTheDocument();
    expect(screen.queryByTestId('anomaly-row-anom-3')).not.toBeInTheDocument();
  });

  it('renders loading, empty, and error states with retry callback', () => {
    const onRetry = vi.fn();
    const { rerender } = renderAnomaliesTab({ anomalies: [], loading: true, onRetry });
    expect(screen.getByTestId('anomalies-loading-skeleton')).toHaveAttribute('aria-busy', 'true');

    rerender(
      <I18nextProvider i18n={i18n}>
        <AnomaliesTab
          anomalies={[]}
          loading={false}
          error={null}
          activeSymbol="BTCUSDT"
          timezoneMode="UTC"
          onSelectSymbol={vi.fn()}
          onRetry={onRetry}
        />
      </I18nextProvider>,
    );
    expect(screen.getByTestId('anomalies-empty-state')).toBeInTheDocument();

    rerender(
      <I18nextProvider i18n={i18n}>
        <AnomaliesTab
          anomalies={[]}
          loading={false}
          error={{ code: 'ERR_NETWORK', meta: {} }}
          activeSymbol="BTCUSDT"
          timezoneMode="UTC"
          onSelectSymbol={vi.fn()}
          onRetry={onRetry}
        />
      </I18nextProvider>,
    );
    expect(screen.getByTestId('anomalies-error-banner')).toHaveTextContent(en.errors.ERR_NETWORK);
    fireEvent.click(screen.getByTestId('anomalies-retry-btn'));
    expect(onRetry).toHaveBeenCalledTimes(1);
  });

  it('maintains 100% EN/PL i18n key parity for all v2.B anomaly and worker keys', () => {
    const enRecord = en as Record<string, unknown>;
    const plRecord = pl as Record<string, unknown>;

    expect(flattenKeys((enRecord.anomalies ?? {}) as Record<string, unknown>)).toEqual(
      flattenKeys((plRecord.anomalies ?? {}) as Record<string, unknown>),
    );
    expect(en.intel.tabs.anomalies.trim().length).toBeGreaterThan(0);
    expect(pl.intel.tabs.anomalies.trim().length).toBeGreaterThan(0);

    for (const worker of ['anomaly_engine', 'alert_dispatcher'] as const) {
      expect(en.status.workers[worker].trim().length).toBeGreaterThan(0);
      expect(pl.status.workers[worker].trim().length).toBeGreaterThan(0);
    }
    for (const errCode of ['ERR_ANOMALY_ENGINE_FAILED', 'ERR_ALERT_DISPATCHER_FAILED'] as const) {
      expect(en.errors[errCode].trim().length).toBeGreaterThan(0);
      expect(pl.errors[errCode].trim().length).toBeGreaterThan(0);
    }
  });
});
