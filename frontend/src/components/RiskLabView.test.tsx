import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { I18nextProvider } from 'react-i18next';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { i18n } from '../i18n';
import en from '../i18n/locales/en.json';
import pl from '../i18n/locales/pl.json';
import * as riskApi from '../lib/riskApi';
import type { PortfolioSummaryResponse } from '../types/portfolio';
import type {
  PortfolioListItemDTO,
  PortfolioRiskResponse,
  StressTestResponse,
} from '../types/risk';
import { RiskLabView } from './RiskLabView';

const PORTFOLIOS: PortfolioListItemDTO[] = [
  {
    id: '00000000-0000-4000-8000-000000000001',
    name: 'Scryer Demo Portfolio (PLN)',
    base_currency: 'PLN',
    is_demo: true,
    source_broker: 'demo',
    transaction_count: 6,
    created_at: 1734613200,
  },
  {
    id: '11111111-1111-4111-8111-111111111111',
    name: 'XTB IKE 2026',
    base_currency: 'PLN',
    is_demo: false,
    source_broker: 'xtb',
    transaction_count: 12,
    created_at: 1734700000,
  },
];

const SAMPLE_SUMMARY: PortfolioSummaryResponse = {
  portfolio_id: PORTFOLIOS[0]!.id,
  name: PORTFOLIOS[0]!.name,
  base_currency: 'PLN',
  as_of: 1797190245,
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
      weight_pct: '100.00',
      asset_pnl_base: '3548.46',
      fx_impact_base: '277.82',
      fees_base: '19.00',
      total_pnl_base: '3807.28',
      total_pnl_pct: '9.76',
      price_is_stale: false,
    },
  ],
};

const SAMPLE_RISK: PortfolioRiskResponse = {
  portfolio_id: PORTFOLIOS[0]!.id,
  base_currency: 'PLN',
  benchmark_symbol: 'SPY',
  as_of: 1797190245,
  observation_days: 142,
  risk_free_rate_annual_pct: '5.00',
  sharpe_ratio: '1.34',
  sortino_ratio: '1.92',
  beta_vs_benchmark: '1.18',
  max_drawdown_pct: '-7.84',
  annualized_volatility_pct: '18.42',
  historical_var_95_pct: '1.85',
  historical_var_95_base: '2413.78',
  historical_var_99_pct: '2.94',
  historical_var_99_base: '3835.95',
  monte_carlo_var_95_pct: '1.91',
  monte_carlo_var_95_base: '2492.06',
  monte_carlo_var_99_pct: '2.72',
  monte_carlo_var_99_base: '3548.91',
  monte_carlo_simulations: 10000,
  monte_carlo_seed: 42,
  correlation_matrix: {
    symbols: ['BTCUSDT', 'FLAT', 'SPY'],
    matrix: [
      ['1.0000', null, '-0.3120'],
      [null, null, null],
      ['-0.3120', null, '1.0000'],
    ],
  },
  cache_hit: false,
};

const SAMPLE_STRESS: StressTestResponse = {
  portfolio_id: PORTFOLIOS[0]!.id,
  base_currency: 'PLN',
  scenario: 'gfc_2008',
  applied_shocks: {
    equity_shock_pct: '-50.00',
    crypto_shock_pct: '-70.00',
    fx_usd_pln_shock_pct: '25.00',
  },
  current_total_value_base: '42852.08',
  stressed_total_value_base: '26782.55',
  asset_shock_impact_base: '-21426.04',
  fx_shock_impact_base: '5356.51',
  total_impact_base: '-16069.53',
  total_impact_pct: '-37.50',
  positions: [],
};

describe('RiskLabView', () => {
  beforeEach(async () => {
    await i18n.changeLanguage('en');
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('switches between Overview & Correlation, Stress-Testing Lab, and Tax-Aware Rebalancing tabs', async () => {
    vi.spyOn(riskApi, 'fetchPortfolioRisk').mockResolvedValue(SAMPLE_RISK);
    vi.spyOn(riskApi, 'runStressTest').mockResolvedValue(SAMPLE_STRESS);

    render(
      <I18nextProvider i18n={i18n}>
        <RiskLabView
          portfolios={PORTFOLIOS}
          portfoliosLoading={false}
          portfoliosError={null}
          activePortfolioId={PORTFOLIOS[0]!.id}
          summary={SAMPLE_SUMMARY}
          timezoneMode="UTC"
          onSelectPortfolio={vi.fn()}
          onRefreshPortfolios={vi.fn()}
          onPortfolioImported={vi.fn()}
        />
      </I18nextProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('correlation-matrix-table')).toBeInTheDocument();
    });

    expect(screen.getByTestId('risk-tab-overview')).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByTestId('risk-tab-stress')).toHaveAttribute('aria-selected', 'false');
    expect(screen.getByTestId('risk-tab-rebalance')).toHaveAttribute('aria-selected', 'false');

    // Switch to Stress-Testing Lab
    fireEvent.click(screen.getByTestId('risk-tab-stress'));
    expect(screen.getByTestId('risk-tab-stress')).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByTestId('stress-test-lab')).toBeInTheDocument();
    expect(screen.queryByTestId('correlation-heatmap-section')).not.toBeInTheDocument();

    // Switch to Tax-Aware Rebalancing
    fireEvent.click(screen.getByTestId('risk-tab-rebalance'));
    expect(screen.getByTestId('risk-tab-rebalance')).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByTestId('tax-aware-rebalancer')).toBeInTheDocument();
    expect(screen.queryByTestId('stress-test-lab')).not.toBeInTheDocument();

    // Switch back to Overview
    fireEvent.click(screen.getByTestId('risk-tab-overview'));
    expect(screen.getByTestId('risk-tab-overview')).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByTestId('correlation-heatmap-section')).toBeInTheDocument();
  });

  it('supports portfolio selector switching and opens CSV import modal', async () => {
    vi.spyOn(riskApi, 'fetchPortfolioRisk').mockResolvedValue(SAMPLE_RISK);
    const onSelectPortfolio = vi.fn();

    render(
      <I18nextProvider i18n={i18n}>
        <RiskLabView
          portfolios={PORTFOLIOS}
          portfoliosLoading={false}
          portfoliosError={null}
          activePortfolioId={PORTFOLIOS[0]!.id}
          summary={SAMPLE_SUMMARY}
          timezoneMode="UTC"
          onSelectPortfolio={onSelectPortfolio}
          onRefreshPortfolios={vi.fn()}
          onPortfolioImported={vi.fn()}
        />
      </I18nextProvider>,
    );

    const select = screen.getByTestId('portfolio-select') as HTMLSelectElement;
    expect(select.options).toHaveLength(2);
    fireEvent.change(select, { target: { value: PORTFOLIOS[1]!.id } });
    expect(onSelectPortfolio).toHaveBeenCalledWith(PORTFOLIOS[1]!.id);

    fireEvent.click(screen.getByTestId('open-csv-import-btn'));
    expect(screen.getByTestId('csv-import-modal')).toBeInTheDocument();

    await waitFor(() => {
      expect(screen.getByTestId('risk-kpi-grid')).toBeInTheDocument();
    });
  });

  it('renders correlation heatmap with em-dash for null cells and updates pair detail on focus', async () => {
    vi.spyOn(riskApi, 'fetchPortfolioRisk').mockResolvedValue(SAMPLE_RISK);

    render(
      <I18nextProvider i18n={i18n}>
        <RiskLabView
          portfolios={PORTFOLIOS}
          portfoliosLoading={false}
          portfoliosError={null}
          activePortfolioId={PORTFOLIOS[0]!.id}
          summary={SAMPLE_SUMMARY}
          timezoneMode="UTC"
          onSelectPortfolio={vi.fn()}
          onRefreshPortfolios={vi.fn()}
          onPortfolioImported={vi.fn()}
        />
      </I18nextProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('correlation-matrix-table')).toBeInTheDocument();
    });

    const diagCell = screen.getByTestId('corr-cell-BTCUSDT-BTCUSDT');
    expect(diagCell).toHaveClass('num-mono');
    expect(diagCell).toHaveTextContent('1.0000');

    const nullCell = screen.getByTestId('corr-cell-FLAT-FLAT');
    expect(nullCell).toHaveTextContent('—');

    const crossCell = screen.getByTestId('corr-cell-BTCUSDT-SPY');
    fireEvent.focus(crossCell);
    expect(screen.getByTestId('corr-pair-detail')).toHaveTextContent('BTCUSDT × SPY');
  });

  it('renders EN and PL translations and includes all v2.A error/warning i18n keys', async () => {
    vi.spyOn(riskApi, 'fetchPortfolioRisk').mockResolvedValue({
      ...SAMPLE_RISK,
      cache_hit: true,
    });

    render(
      <I18nextProvider i18n={i18n}>
        <RiskLabView
          portfolios={PORTFOLIOS}
          portfoliosLoading={false}
          portfoliosError={null}
          activePortfolioId={PORTFOLIOS[0]!.id}
          summary={SAMPLE_SUMMARY}
          timezoneMode="UTC"
          onSelectPortfolio={vi.fn()}
          onRefreshPortfolios={vi.fn()}
          onPortfolioImported={vi.fn()}
        />
      </I18nextProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('risk-cache-badge')).toHaveTextContent(en.risk.metrics.cacheHit);
    });
    expect(screen.getByTestId('risk-tab-overview')).toHaveTextContent(en.risk.tabs.overview);

    await act(async () => {
      await i18n.changeLanguage('pl');
    });

    expect(screen.getByTestId('risk-tab-overview')).toHaveTextContent(pl.risk.tabs.overview);
    expect(screen.getByTestId('risk-tab-stress')).toHaveTextContent(pl.risk.tabs.stress);
    expect(screen.getByTestId('risk-tab-rebalance')).toHaveTextContent(pl.risk.tabs.rebalance);
    expect(screen.getByTestId('risk-cache-badge')).toHaveTextContent(pl.risk.metrics.cacheHit);

    const requiredV2aErrorCodes = [
      'ERR_STRESS_INVALID_CUSTOM_SHOCKS',
      'ERR_REBALANCE_INVALID_DEPOSIT',
      'ERR_REBALANCE_INVALID_WEIGHTS',
      'ERR_CSV_FILE_TOO_LARGE',
      'ERR_CSV_INVALID_ENCODING',
      'ERR_CSV_EMPTY_FILE',
      'ERR_CSV_MISSING_COLUMNS',
      'ERR_CSV_FORMULA_INJECTION',
      'ERR_CSV_VALIDATION_FAILED',
      'ERR_CSV_INVALID_SYMBOL',
      'ERR_CSV_INVALID_SIDE',
      'ERR_CSV_INVALID_QUANTITY',
      'ERR_CSV_INVALID_PRICE',
      'ERR_CSV_INVALID_FEE',
      'ERR_CSV_INVALID_DATE',
      'ERR_CSV_INVALID_CURRENCY',
      'ERR_CSV_INVALID_FX_RATE',
    ] as const;

    for (const code of requiredV2aErrorCodes) {
      expect(en.errors[code].trim().length).toBeGreaterThan(0);
      expect(pl.errors[code].trim().length).toBeGreaterThan(0);
    }
    expect(en.warnings.WARN_FX_FALLBACK_LATEST.trim().length).toBeGreaterThan(0);
    expect(pl.warnings.WARN_FX_FALLBACK_LATEST.trim().length).toBeGreaterThan(0);
  });
});