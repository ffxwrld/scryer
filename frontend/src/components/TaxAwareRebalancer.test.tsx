import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { I18nextProvider } from 'react-i18next';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { i18n } from '../i18n';
import en from '../i18n/locales/en.json';
import pl from '../i18n/locales/pl.json';
import { MarketApiError } from '../lib/marketApi';
import * as riskApi from '../lib/riskApi';
import type { PortfolioSummaryResponse } from '../types/portfolio';
import type { RebalanceResponse } from '../types/risk';
import { TaxAwareRebalancer } from './TaxAwareRebalancer';

function normalizeSpaces(value: string): string {
  return value.replace(/[\u00a0\u202f]/g, ' ');
}

const SAMPLE_SUMMARY: PortfolioSummaryResponse = {
  portfolio_id: '00000000-0000-4000-8000-000000000001',
  name: 'Scryer Demo Portfolio (PLN)',
  base_currency: 'PLN',
  as_of: 1797190245,
  total_value_base: '100000.00',
  total_cost_basis_base: '90000.00',
  total_fees_base: '50.00',
  total_pnl_base: '9950.00',
  total_pnl_pct: '11.06',
  asset_pnl_base: '10000.00',
  fx_impact_base: '0.00',
  max_drawdown_pct: '-5.00',
  annualized_volatility_pct: '12.00',
  has_stale_prices: false,
  positions: [
    {
      symbol: 'SPY',
      asset_class: 'equity',
      currency: 'USD',
      quantity: '25.00000000',
      avg_entry_price: '500.00000000',
      current_price: '550.00000000',
      avg_entry_fx_rate: '4.00000000',
      current_fx_rate: '4.00000000',
      market_value_base: '55000.00',
      cost_basis_base: '50000.00',
      weight_pct: '55.00',
      asset_pnl_base: '5000.00',
      fx_impact_base: '0.00',
      fees_base: '20.00',
      total_pnl_base: '4980.00',
      total_pnl_pct: '9.96',
      price_is_stale: false,
    },
    {
      symbol: 'NVDA',
      asset_class: 'equity',
      currency: 'USD',
      quantity: '50.00000000',
      avg_entry_price: '120.00000000',
      current_price: '150.00000000',
      avg_entry_fx_rate: '4.00000000',
      current_fx_rate: '4.00000000',
      market_value_base: '30000.00',
      cost_basis_base: '24000.00',
      weight_pct: '30.00',
      asset_pnl_base: '6000.00',
      fx_impact_base: '0.00',
      fees_base: '15.00',
      total_pnl_base: '5985.00',
      total_pnl_pct: '24.94',
      price_is_stale: false,
    },
    {
      symbol: 'BTCUSDT',
      asset_class: 'crypto',
      currency: 'USDT',
      quantity: '0.05000000',
      avg_entry_price: '70000.00000000',
      current_price: '75000.00000000',
      avg_entry_fx_rate: '4.00000000',
      current_fx_rate: '4.00000000',
      market_value_base: '15000.00',
      cost_basis_base: '14000.00',
      weight_pct: '15.00',
      asset_pnl_base: '1000.00',
      fx_impact_base: '0.00',
      fees_base: '15.00',
      total_pnl_base: '985.00',
      total_pnl_pct: '7.04',
      price_is_stale: false,
    },
  ],
};

const SAMPLE_RESPONSE: RebalanceResponse = {
  portfolio_id: '00000000-0000-4000-8000-000000000001',
  base_currency: 'PLN',
  current_total_value_base: '100000.00',
  new_deposit_base: '10000.00',
  post_total_value_base: '110000.00',
  allocated_total_base: '10000.00',
  tax_events_count: 0,
  allocations: [
    {
      symbol: 'SPY',
      current_value_base: '55000.00',
      current_weight_pct: '55.00',
      target_weight_pct: '40.00',
      buy_amount_base: '0.00',
      post_value_base: '55000.00',
      post_weight_pct: '50.00',
      drift_before_pct: '15.00',
      drift_after_pct: '10.00',
    },
    {
      symbol: 'NVDA',
      current_value_base: '30000.00',
      current_weight_pct: '30.00',
      target_weight_pct: '35.00',
      buy_amount_base: '6000.00',
      post_value_base: '36000.00',
      post_weight_pct: '32.73',
      drift_before_pct: '-5.00',
      drift_after_pct: '-2.27',
    },
    {
      symbol: 'BTCUSDT',
      current_value_base: '15000.00',
      current_weight_pct: '15.00',
      target_weight_pct: '25.00',
      buy_amount_base: '4000.00',
      post_value_base: '19000.00',
      post_weight_pct: '17.27',
      drift_before_pct: '-10.00',
      drift_after_pct: '-7.73',
    },
  ],
};

describe('TaxAwareRebalancer', () => {
  beforeEach(async () => {
    await i18n.changeLanguage('en');
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('validates target weight sum == 100.00% and deposit >= 0.01', () => {
    render(
      <I18nextProvider i18n={i18n}>
        <TaxAwareRebalancer
          portfolioId={SAMPLE_SUMMARY.portfolio_id}
          summary={SAMPLE_SUMMARY}
          baseCurrency="PLN"
        />
      </I18nextProvider>,
    );

    expect(screen.getByTestId('rebalance-zero-tax-badge')).toHaveTextContent(
      en.risk.rebalance.zeroTaxBadge,
    );
    expect(screen.getByTestId('rebalance-weight-sum')).toHaveTextContent(
      en.risk.rebalance.targetSumValid,
    );
    expect(screen.getByTestId('rebalance-submit-btn')).toBeEnabled();

    // Change SPY weight from 55.00 to 60.00 -> sum becomes 105.00% (invalid)
    const spyInput = screen.getByTestId('rebalance-weight-input-SPY') as HTMLInputElement;
    fireEvent.change(spyInput, { target: { value: '60.00' } });

    expect(screen.getByTestId('rebalance-weight-sum')).toHaveTextContent('105.00%');
    expect(screen.getByTestId('rebalance-submit-btn')).toBeDisabled();

    // Restore to 55.00 -> enabled again
    fireEvent.change(spyInput, { target: { value: '55.00' } });
    expect(screen.getByTestId('rebalance-submit-btn')).toBeEnabled();

    // Invalid deposit 0.00 -> shows error & disables submit
    const depositInput = screen.getByTestId('rebalance-deposit-input') as HTMLInputElement;
    fireEvent.change(depositInput, { target: { value: '0.00' } });
    expect(screen.getByTestId('rebalance-deposit-error')).toBeInTheDocument();
    expect(screen.getByTestId('rebalance-submit-btn')).toBeDisabled();
  });

  it('supports Equal Weights and Current Weights helpers', () => {
    render(
      <I18nextProvider i18n={i18n}>
        <TaxAwareRebalancer
          portfolioId={SAMPLE_SUMMARY.portfolio_id}
          summary={SAMPLE_SUMMARY}
          baseCurrency="PLN"
        />
      </I18nextProvider>,
    );

    fireEvent.click(screen.getByTestId('rebalance-equal-weights-btn'));
    expect((screen.getByTestId('rebalance-weight-input-SPY') as HTMLInputElement).value).toBe(
      '33.34',
    );
    expect((screen.getByTestId('rebalance-weight-input-NVDA') as HTMLInputElement).value).toBe(
      '33.33',
    );
    expect((screen.getByTestId('rebalance-weight-input-BTCUSDT') as HTMLInputElement).value).toBe(
      '33.33',
    );
    expect(screen.getByTestId('rebalance-weight-sum')).toHaveTextContent(
      en.risk.rebalance.targetSumValid,
    );

    fireEvent.click(screen.getByTestId('rebalance-current-weights-btn'));
    expect((screen.getByTestId('rebalance-weight-input-SPY') as HTMLInputElement).value).toBe(
      '55.00',
    );
    expect((screen.getByTestId('rebalance-weight-input-NVDA') as HTMLInputElement).value).toBe(
      '30.00',
    );
    expect((screen.getByTestId('rebalance-weight-input-BTCUSDT') as HTMLInputElement).value).toBe(
      '15.00',
    );
  });

  it('submits rebalance request and renders zero-sale allocations table with num-mono', async () => {
    const spyRebalance = vi.spyOn(riskApi, 'runRebalance').mockResolvedValue(SAMPLE_RESPONSE);

    render(
      <I18nextProvider i18n={i18n}>
        <TaxAwareRebalancer
          portfolioId={SAMPLE_SUMMARY.portfolio_id}
          summary={SAMPLE_SUMMARY}
          baseCurrency="PLN"
        />
      </I18nextProvider>,
    );

    fireEvent.change(screen.getByTestId('rebalance-weight-input-SPY'), {
      target: { value: '40.00' },
    });
    fireEvent.change(screen.getByTestId('rebalance-weight-input-NVDA'), {
      target: { value: '35.00' },
    });
    fireEvent.change(screen.getByTestId('rebalance-weight-input-BTCUSDT'), {
      target: { value: '25.00' },
    });

    fireEvent.click(screen.getByTestId('rebalance-submit-btn'));

    await waitFor(() => {
      expect(screen.getByTestId('rebalance-allocations-table')).toBeInTheDocument();
    });

    expect(spyRebalance).toHaveBeenCalledWith(
      SAMPLE_SUMMARY.portfolio_id,
      {
        new_deposit_base: '10000.00',
        target_weights: {
          SPY: '40.00',
          NVDA: '35.00',
          BTCUSDT: '25.00',
        },
      },
      expect.any(AbortSignal),
    );

    expect(screen.getByTestId('rebalance-kpi-tax-events')).toHaveTextContent('0');
    expect(screen.getByTestId('rebalance-kpi-allocated')).toHaveClass('num-mono');
    expect(normalizeSpaces(screen.getByTestId('rebalance-buy-SPY').textContent ?? '')).toBe('0.00');
    expect(normalizeSpaces(screen.getByTestId('rebalance-buy-NVDA').textContent ?? '')).toBe(
      '6,000.00',
    );
    expect(normalizeSpaces(screen.getByTestId('rebalance-buy-BTCUSDT').textContent ?? '')).toBe(
      '4,000.00',
    );
  });

  it('renders localized PL copy and API error banner on rejection', async () => {
    await act(async () => {
      await i18n.changeLanguage('pl');
    });
    vi.spyOn(riskApi, 'runRebalance').mockRejectedValue(
      new MarketApiError('ERR_REBALANCE_INVALID_WEIGHTS', {}, 422),
    );

    render(
      <I18nextProvider i18n={i18n}>
        <TaxAwareRebalancer
          portfolioId={SAMPLE_SUMMARY.portfolio_id}
          summary={SAMPLE_SUMMARY}
          baseCurrency="PLN"
        />
      </I18nextProvider>,
    );

    expect(screen.getByTestId('rebalance-zero-tax-badge')).toHaveTextContent(
      pl.risk.rebalance.zeroTaxBadge,
    );
    fireEvent.click(screen.getByTestId('rebalance-submit-btn'));

    await waitFor(() => {
      expect(screen.getByTestId('rebalance-error-banner')).toHaveTextContent(
        pl.errors.ERR_REBALANCE_INVALID_WEIGHTS,
      );
    });
  });
});