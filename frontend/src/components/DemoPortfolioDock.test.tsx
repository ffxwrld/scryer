import { act, fireEvent, render, screen } from '@testing-library/react';
import { I18nextProvider } from 'react-i18next';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { i18n } from '../i18n';
import en from '../i18n/locales/en.json';
import pl from '../i18n/locales/pl.json';
import { formatTimestamp } from '../lib/formatters';
import type { PortfolioSummaryResponse } from '../types/portfolio';
import { DemoPortfolioDock, type DemoPortfolioDockProps } from './DemoPortfolioDock';

function normalizeSpaces(value: string): string {
  return value.replace(/[\u00a0\u202f]/g, ' ');
}

const SAMPLE_SUMMARY: PortfolioSummaryResponse = {
  portfolio_id: '00000000-0000-4000-8000-000000000001',
  name: 'Scryer Demo Portfolio (PLN)',
  base_currency: 'PLN',
  as_of: 1797190245, // 2026-12-13T19:30:45Z
  total_value_base: '114820.45',
  total_cost_basis_base: '101250.00',
  total_fees_base: '83.50',
  total_pnl_base: '13486.95',
  total_pnl_pct: '13.32',
  asset_pnl_base: '15120.30',
  fx_impact_base: '-1549.85',
  max_drawdown_pct: '-7.84',
  annualized_volatility_pct: '18.42',
  has_stale_prices: false,
  positions: [
    {
      symbol: 'SPY',
      asset_class: 'equity',
      currency: 'USD',
      quantity: '18.00000000',
      avg_entry_price: '540.00000000',
      current_price: '589.10000000',
      avg_entry_fx_rate: '4.01500000',
      current_fx_rate: '4.04120000',
      market_value_base: '42852.08',
      cost_basis_base: '39025.80',
      weight_pct: '37.32',
      asset_pnl_base: '3548.46',
      fx_impact_base: '277.82',
      fees_base: '19.00',
      total_pnl_base: '3807.28',
      total_pnl_pct: '9.76',
      price_is_stale: false,
    },
    {
      symbol: 'AAPL',
      asset_class: 'equity',
      currency: 'USD',
      quantity: '25.00000000',
      avg_entry_price: '212.50000000',
      current_price: '228.40000000',
      avg_entry_fx_rate: '3.99200000',
      current_fx_rate: '4.04120000',
      market_value_base: '23075.25',
      cost_basis_base: '21207.50',
      weight_pct: '20.10',
      asset_pnl_base: '1586.82',
      fx_impact_base: '280.93',
      fees_base: '15.00',
      total_pnl_base: '1852.75',
      total_pnl_pct: '8.74',
      price_is_stale: false,
    },
    {
      symbol: 'MSFT',
      asset_class: 'equity',
      currency: 'USD',
      quantity: '10.00000000',
      avg_entry_price: '418.00000000',
      current_price: '435.00000000',
      avg_entry_fx_rate: '4.06800000',
      current_fx_rate: '4.04120000',
      market_value_base: '17579.22',
      cost_basis_base: '17004.24',
      weight_pct: '15.31',
      asset_pnl_base: '691.56',
      fx_impact_base: '-116.58',
      fees_base: '15.00',
      total_pnl_base: '559.98',
      total_pnl_pct: '3.29',
      price_is_stale: false,
    },
    {
      symbol: 'NVDA',
      asset_class: 'equity',
      currency: 'USD',
      quantity: '25.00000000',
      avg_entry_price: '118.40000000',
      current_price: '138.00000000',
      avg_entry_fx_rate: '4.11200000',
      current_fx_rate: '4.04120000',
      market_value_base: '13942.14',
      cost_basis_base: '12171.52',
      weight_pct: '12.14',
      asset_pnl_base: '2014.88',
      fx_impact_base: '-244.26',
      fees_base: '12.50',
      total_pnl_base: '1758.12',
      total_pnl_pct: '14.44',
      price_is_stale: false,
    },
    {
      symbol: 'BTCUSDT',
      asset_class: 'crypto',
      currency: 'USDT',
      quantity: '0.02500000',
      avg_entry_price: '68500.00000000',
      current_price: '95000.00000000',
      avg_entry_fx_rate: '4.04500000',
      current_fx_rate: '4.04120000',
      market_value_base: '9597.85',
      cost_basis_base: '6927.06',
      weight_pct: '8.36',
      asset_pnl_base: '2679.81',
      fx_impact_base: '-9.02',
      fees_base: '12.00',
      total_pnl_base: '2658.79',
      total_pnl_pct: '38.38',
      price_is_stale: false,
    },
    {
      symbol: 'ETHUSDT',
      asset_class: 'crypto',
      currency: 'USDT',
      quantity: '0.45000000',
      avg_entry_price: '2650.00000000',
      current_price: '3300.00000000',
      avg_entry_fx_rate: '4.13500000',
      current_fx_rate: '4.04120000',
      market_value_base: '6001.18',
      cost_basis_base: '4930.99',
      weight_pct: '5.23',
      asset_pnl_base: '1209.49',
      fx_impact_base: '-139.30',
      fees_base: '10.00',
      total_pnl_base: '1060.19',
      total_pnl_pct: '21.50',
      price_is_stale: false,
    },
  ],
};

function renderDock(overrides: Partial<DemoPortfolioDockProps> = {}) {
  const props: DemoPortfolioDockProps = {
    summary: SAMPLE_SUMMARY,
    loading: false,
    error: null,
    activeSymbol: 'BTCUSDT',
    timezoneMode: 'UTC',
    onSelectSymbol: vi.fn(),
    onRetry: vi.fn(),
    ...overrides,
  };
  const view = render(
    <I18nextProvider i18n={i18n}>
      <DemoPortfolioDock {...props} />
    </I18nextProvider>,
  );
  return { ...view, props };
}

describe('DemoPortfolioDock', () => {
  beforeEach(async () => {
    await i18n.changeLanguage('en');
  });

  it('renders 5 KPIs and all 6 positions with tabular-nums (num-mono) and EN Intl formatting', () => {
    renderDock();

    expect(screen.getByTestId('portfolio-kpi-strip')).toBeInTheDocument();
    const totalValueEl = screen.getByTestId('kpi-total-value');
    const totalPnlEl = screen.getByTestId('kpi-total-pnl');
    const fxImpactEl = screen.getByTestId('kpi-fx-impact');
    const maxDrawdownEl = screen.getByTestId('kpi-max-drawdown');
    const volatilityEl = screen.getByTestId('kpi-volatility');

    for (const el of [totalValueEl, totalPnlEl, fxImpactEl, maxDrawdownEl, volatilityEl]) {
      expect(el).toHaveClass('num-mono');
    }

    expect(normalizeSpaces(totalValueEl.textContent ?? '')).toBe('114,820.45');
    expect(normalizeSpaces(totalPnlEl.textContent ?? '')).toBe('+13,486.95');
    expect(normalizeSpaces(fxImpactEl.textContent ?? '')).toBe('\u22121,549.85');
    expect(maxDrawdownEl).toHaveTextContent('\u22127.84%');
    expect(volatilityEl).toHaveTextContent('18.42%');

    for (const symbol of ['SPY', 'AAPL', 'MSFT', 'NVDA', 'BTCUSDT', 'ETHUSDT']) {
      expect(screen.getByTestId(`portfolio-row-${symbol}`)).toBeInTheDocument();
    }

    expect(screen.getByTestId('portfolio-row-BTCUSDT')).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByTestId('portfolio-row-NVDA')).toHaveAttribute('aria-selected', 'false');
    expect(screen.queryByTestId('portfolio-stale-badge')).not.toBeInTheDocument();
  });

  it('updates KPI labels and Intl formatting when switching to PL locale', async () => {
    await act(async () => {
      await i18n.changeLanguage('pl');
    });
    renderDock();

    expect(screen.getByText(pl.portfolio.kpi.totalValue)).toBeInTheDocument();
    expect(screen.getAllByText(pl.portfolio.kpi.fxImpact).length).toBeGreaterThanOrEqual(1);
    expect(normalizeSpaces(screen.getByTestId('kpi-total-value').textContent ?? '')).toBe(
      '114 820,45',
    );
    expect(normalizeSpaces(screen.getByTestId('kpi-total-pnl').textContent ?? '')).toBe(
      '+13 486,95',
    );
    expect(normalizeSpaces(screen.getByTestId('kpi-fx-impact').textContent ?? '')).toBe(
      '\u22121 549,85',
    );
    expect(screen.getByTestId('kpi-max-drawdown')).toHaveTextContent('\u22127,84%');
    expect(screen.getByTestId('kpi-volatility')).toHaveTextContent('18,42%');
  });

  it('invokes onSelectSymbol on row click and keyboard Enter/Space', () => {
    const onSelectSymbol = vi.fn();
    renderDock({ onSelectSymbol });

    const nvdaRow = screen.getByTestId('portfolio-row-NVDA');
    fireEvent.click(nvdaRow);
    expect(onSelectSymbol).toHaveBeenCalledWith('NVDA');

    const spyRow = screen.getByTestId('portfolio-row-SPY');
    fireEvent.keyDown(spyRow, { key: 'Enter' });
    expect(onSelectSymbol).toHaveBeenCalledWith('SPY');

    fireEvent.keyDown(spyRow, { key: ' ' });
    expect(onSelectSymbol).toHaveBeenCalledWith('SPY');
    expect(onSelectSymbol).toHaveBeenCalledTimes(3);
  });

  it('renders loading skeleton without central spinner when loading initial data', () => {
    renderDock({ summary: null, loading: true });

    const skeleton = screen.getByTestId('portfolio-loading-skeleton');
    expect(skeleton).toBeInTheDocument();
    expect(skeleton).toHaveAttribute('aria-busy', 'true');
    expect(screen.queryByTestId('portfolio-kpi-strip')).not.toBeInTheDocument();
  });

  it('renders header and row STALE badges when stale prices exist', () => {
    const staleSummary: PortfolioSummaryResponse = {
      ...SAMPLE_SUMMARY,
      has_stale_prices: true,
      positions: SAMPLE_SUMMARY.positions.map((pos) =>
        pos.symbol === 'BTCUSDT' ? { ...pos, price_is_stale: true } : pos,
      ),
    };
    renderDock({ summary: staleSummary });

    expect(screen.getByTestId('portfolio-stale-badge')).toHaveTextContent(en.portfolio.staleBadge);
    expect(screen.getByTestId('portfolio-row-stale-BTCUSDT')).toHaveTextContent(
      en.portfolio.staleBadge,
    );
    expect(screen.queryByTestId('portfolio-row-stale-SPY')).not.toBeInTheDocument();
  });

  it('renders empty state and em-dash placeholders when positions are empty', () => {
    const emptySummary: PortfolioSummaryResponse = {
      ...SAMPLE_SUMMARY,
      total_value_base: '0.00',
      total_cost_basis_base: '0.00',
      total_fees_base: '0.00',
      total_pnl_base: '0.00',
      total_pnl_pct: '0.00',
      asset_pnl_base: '0.00',
      fx_impact_base: '0.00',
      max_drawdown_pct: null,
      annualized_volatility_pct: null,
      positions: [],
    };
    renderDock({ summary: emptySummary });

    expect(screen.getByTestId('portfolio-empty-state')).toBeInTheDocument();
    expect(screen.getByText(en.portfolio.emptyTitle)).toBeInTheDocument();
    expect(screen.getByTestId('kpi-max-drawdown')).toHaveTextContent('—');
    expect(screen.getByTestId('kpi-volatility')).toHaveTextContent('—');
  });

  it('renders localized error banner with retry action for machine-readable error codes', async () => {
    const onRetry = vi.fn();
    const { rerender } = renderDock({
      summary: null,
      error: { code: 'ERR_FX_RATE_UNAVAILABLE', meta: { pair: 'USD/PLN' } },
      onRetry,
    });

    expect(screen.getByTestId('portfolio-error-banner')).toHaveTextContent('USD/PLN');
    fireEvent.click(screen.getByTestId('portfolio-retry-btn'));
    expect(onRetry).toHaveBeenCalledTimes(1);

    await act(async () => {
      await i18n.changeLanguage('pl');
    });
    rerender(
      <I18nextProvider i18n={i18n}>
        <DemoPortfolioDock
          summary={null}
          loading={false}
          error={{ code: 'ERR_MARKET_DATA_UNAVAILABLE', meta: { symbols: ['SPY', 'NVDA'] } }}
          activeSymbol="BTCUSDT"
          timezoneMode="UTC"
          onSelectSymbol={vi.fn()}
          onRetry={onRetry}
        />
      </I18nextProvider>,
    );
    expect(screen.getByTestId('portfolio-error-banner')).toHaveTextContent('SPY, NVDA');
  });

  it('updates as_of timestamp display between UTC and LOCAL timezoneMode', () => {
    const { rerender } = renderDock({ timezoneMode: 'UTC' });
    const expectedUtc = formatTimestamp(SAMPLE_SUMMARY.as_of, 'en', 'UTC');
    expect(screen.getByTestId('portfolio-as-of')).toHaveTextContent(expectedUtc);

    rerender(
      <I18nextProvider i18n={i18n}>
        <DemoPortfolioDock
          summary={SAMPLE_SUMMARY}
          loading={false}
          error={null}
          activeSymbol="BTCUSDT"
          timezoneMode="LOCAL"
          onSelectSymbol={vi.fn()}
          onRetry={vi.fn()}
        />
      </I18nextProvider>,
    );
    const expectedLocal = formatTimestamp(SAMPLE_SUMMARY.as_of, 'en', 'LOCAL');
    expect(screen.getByTestId('portfolio-as-of')).toHaveTextContent(expectedLocal);
  });
});
