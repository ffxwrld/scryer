import { act, fireEvent, render, screen } from '@testing-library/react';
import { I18nextProvider } from 'react-i18next';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { i18n } from '../i18n';
import en from '../i18n/locales/en.json';
import pl from '../i18n/locales/pl.json';
import { formatTimestamp } from '../lib/formatters';
import type { FxLatestResponse } from '../types/portfolio';
import { FxRatesTab, type FxRatesTabProps } from './FxRatesTab';

const SAMPLE_FX: FxLatestResponse = {
  base_currency: 'PLN',
  rates: [
    {
      pair: 'USD/PLN',
      base_currency: 'USD',
      quote_currency: 'PLN',
      rate: '4.04120000',
      source: 'nbp',
      timestamp: 1797190245, // 2026-12-13T19:30:45Z
      is_stale: false,
    },
    {
      pair: 'EUR/PLN',
      base_currency: 'EUR',
      quote_currency: 'PLN',
      rate: '4.26850000',
      source: 'nbp',
      timestamp: 1797190245,
      is_stale: true,
    },
  ],
};

function renderFxTab(overrides: Partial<FxRatesTabProps> = {}) {
  const props: FxRatesTabProps = {
    data: SAMPLE_FX,
    loading: false,
    error: null,
    timezoneMode: 'UTC',
    onRetry: vi.fn(),
    ...overrides,
  };
  return render(
    <I18nextProvider i18n={i18n}>
      <FxRatesTab {...props} />
    </I18nextProvider>,
  );
}

describe('FxRatesTab', () => {
  beforeEach(async () => {
    await i18n.changeLanguage('en');
  });

  it('renders USD/PLN and EUR/PLN with 4-decimal Intl formatting, tabular-nums, and STALE status', async () => {
    const { rerender } = renderFxTab();

    expect(screen.getByTestId('fx-row-USD/PLN')).toBeInTheDocument();
    expect(screen.getByTestId('fx-row-EUR/PLN')).toBeInTheDocument();

    const usdRate = screen.getByTestId('fx-rate-USD/PLN');
    const eurRate = screen.getByTestId('fx-rate-EUR/PLN');
    expect(usdRate).toHaveClass('num-mono');
    expect(eurRate).toHaveClass('num-mono');
    expect(usdRate).toHaveTextContent('4.0412');
    expect(eurRate).toHaveTextContent('4.2685');

    expect(screen.getAllByText(en.fx.sourceNbp)).toHaveLength(2);
    expect(screen.getByText(en.fx.status.fresh)).toBeInTheDocument();
    expect(screen.getByTestId('fx-stale-EUR/PLN')).toHaveTextContent(en.fx.staleBadge);
    expect(screen.queryByTestId('fx-stale-USD/PLN')).not.toBeInTheDocument();

    await act(async () => {
      await i18n.changeLanguage('pl');
    });
    rerender(
      <I18nextProvider i18n={i18n}>
        <FxRatesTab
          data={SAMPLE_FX}
          loading={false}
          error={null}
          timezoneMode="UTC"
          onRetry={vi.fn()}
        />
      </I18nextProvider>,
    );

    expect(screen.getByTestId('fx-rate-USD/PLN')).toHaveTextContent('4,0412');
    expect(screen.getByTestId('fx-rate-EUR/PLN')).toHaveTextContent('4,2685');
    expect(screen.getAllByText(pl.fx.sourceNbp)).toHaveLength(2);
    expect(screen.getByTestId('fx-stale-EUR/PLN')).toHaveTextContent(pl.fx.staleBadge);
  });

  it('updates timestamp formatting when timezoneMode switches between UTC and LOCAL', () => {
    const { rerender } = renderFxTab({ timezoneMode: 'UTC' });
    const usdTime = screen.getByTestId('fx-time-USD/PLN');
    expect(usdTime).toHaveTextContent(formatTimestamp(1797190245, 'en', 'UTC'));

    rerender(
      <I18nextProvider i18n={i18n}>
        <FxRatesTab
          data={SAMPLE_FX}
          loading={false}
          error={null}
          timezoneMode="LOCAL"
          onRetry={vi.fn()}
        />
      </I18nextProvider>,
    );
    expect(screen.getByTestId('fx-time-USD/PLN')).toHaveTextContent(
      formatTimestamp(1797190245, 'en', 'LOCAL'),
    );
  });

  it('renders loading skeleton, empty state, and error banner with retry', () => {
    const onRetry = vi.fn();
    const { rerender } = renderFxTab({ data: null, loading: true });

    const skeleton = screen.getByTestId('fx-loading-skeleton');
    expect(skeleton).toBeInTheDocument();
    expect(skeleton).toHaveAttribute('aria-busy', 'true');

    rerender(
      <I18nextProvider i18n={i18n}>
        <FxRatesTab
          data={{ base_currency: 'PLN', rates: [] }}
          loading={false}
          error={null}
          timezoneMode="UTC"
          onRetry={onRetry}
        />
      </I18nextProvider>,
    );
    expect(screen.getByTestId('fx-empty-state')).toBeInTheDocument();
    expect(screen.getByText(en.fx.emptyTitle)).toBeInTheDocument();

    rerender(
      <I18nextProvider i18n={i18n}>
        <FxRatesTab
          data={null}
          loading={false}
          error={{ code: 'ERR_NETWORK', meta: {} }}
          timezoneMode="UTC"
          onRetry={onRetry}
        />
      </I18nextProvider>,
    );
    expect(screen.getByTestId('fx-error-banner')).toHaveTextContent(en.errors.ERR_NETWORK);
    fireEvent.click(screen.getByTestId('fx-retry-btn'));
    expect(onRetry).toHaveBeenCalledTimes(1);
  });
});
