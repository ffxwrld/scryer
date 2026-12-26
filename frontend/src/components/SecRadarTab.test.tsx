import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { I18nextProvider } from 'react-i18next';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { i18n } from '../i18n';
import en from '../i18n/locales/en.json';
import pl from '../i18n/locales/pl.json';
import { formatCurrencyAmount, formatTimestamp } from '../lib/formatters';
import type { SecForm4TransactionDTO, SecInsiderClusterDTO } from '../types/sec';
import { isValidSecGovUrl, SecRadarTab, type SecRadarTabProps } from './SecRadarTab';

const SAMPLE_TS = 1797190245; // 2026-12-13T19:30:45Z

const SAMPLE_CLUSTERS: SecInsiderClusterDTO[] = [
  {
    symbol: 'NVDA',
    cik: '0001045810',
    window_start: '2026-12-01',
    window_end: '2026-12-12',
    unique_insiders_count: 3,
    transaction_count: 4,
    total_value_usd: '1250000.50000000',
    latest_filing_accepted_at: SAMPLE_TS,
    participants: [
      {
        insider_name: 'HUANG JEN HSUN',
        insider_title: 'President & CEO',
        total_shares: '5000.00000000',
        total_value_usd: '750000.50000000',
        transaction_date: '2026-12-12',
        accession_number: '0001045810-26-000101',
        source_url:
          'https://www.sec.gov/Archives/edgar/data/1045810/000104581026000101/0001045810-26-000101-index.htm',
      },
      {
        insider_name: 'KRESS COLETTE M',
        insider_title: 'EVP & CFO',
        total_shares: '3333.00000000',
        total_value_usd: '500000.00000000',
        transaction_date: '2026-12-08',
        accession_number: '0001045810-26-000099',
        source_url:
          'https://www.sec.gov/Archives/edgar/data/1045810/000104581026000099/0001045810-26-000099-index.htm',
      },
    ],
  },
];

const SAMPLE_TRANSACTIONS: SecForm4TransactionDTO[] = [
  {
    id: 'tx-valid-buy',
    accession_number: '0001045810-26-000101',
    transaction_index: 0,
    symbol: 'NVDA',
    cik: '0001045810',
    insider_name: 'HUANG JEN HSUN',
    insider_title: 'President & CEO',
    is_director: true,
    is_officer: true,
    is_amendment: false,
    is_derivative: false,
    transaction_code: 'P',
    transaction_date: '2026-12-12',
    filing_accepted_at: SAMPLE_TS,
    shares: '5000.00000000',
    price_per_share: '150.00010000',
    total_value_usd: '750000.50000000',
    footnote_text: null,
    source_url:
      'https://www.sec.gov/Archives/edgar/data/1045810/000104581026000101/0001045810-26-000101-index.htm',
  },
  {
    id: 'tx-footnote-amendment',
    accession_number: '0000320193-26-000055',
    transaction_index: 0,
    symbol: 'AAPL',
    cik: '0000320193',
    insider_name: 'COOK TIMOTHY D',
    insider_title: 'Chief Executive Officer',
    is_director: true,
    is_officer: true,
    is_amendment: true,
    is_derivative: false,
    transaction_code: 'A',
    transaction_date: '2026-12-10',
    filing_accepted_at: SAMPLE_TS - 3600,
    shares: '1200.00000000',
    price_per_share: null,
    total_value_usd: null,
    footnote_text: 'RSU vesting settled at footnote price.',
    source_url: 'http://evil.example.com/phishing-form4',
  },
  {
    id: 'tx-unsafe-js-url',
    accession_number: '0000789019-26-000088',
    transaction_index: 0,
    symbol: 'MSFT',
    cik: '0000789019',
    insider_name: 'NADELLA SATYA',
    insider_title: 'Chairman & CEO',
    is_director: true,
    is_officer: true,
    is_amendment: false,
    is_derivative: true,
    transaction_code: 'P',
    transaction_date: '2026-12-09',
    filing_accepted_at: SAMPLE_TS - 7200,
    shares: '250.00000000',
    price_per_share: '400.00000000',
    total_value_usd: '100000.00000000',
    footnote_text: null,
    source_url: 'javascript:alert(1)',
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

function renderSecRadarTab(overrides: Partial<SecRadarTabProps> = {}) {
  const onSelectSymbol = overrides.onSelectSymbol ?? vi.fn();
  const onRetry = overrides.onRetry ?? vi.fn();
  const props: SecRadarTabProps = {
    clusters: SAMPLE_CLUSTERS,
    transactions: SAMPLE_TRANSACTIONS,
    windowDays: 14,
    minInsiders: 2,
    minTotalValueUsd: '50000',
    loading: false,
    error: null,
    activeSymbol: 'AAPL',
    timezoneMode: 'UTC',
    onSelectSymbol,
    onRetry,
    ...overrides,
  };
  const view = render(
    <I18nextProvider i18n={i18n}>
      <SecRadarTab {...props} />
    </I18nextProvider>,
  );
  return { ...view, onSelectSymbol, onRetry };
}

describe('SecRadarTab', () => {
  beforeEach(async () => {
    await i18n.changeLanguage('en');
  });

  it('validates https://www.sec.gov/ URLs strictly', () => {
    expect(
      isValidSecGovUrl('https://www.sec.gov/Archives/edgar/data/320193/000032019326000010-index.htm'),
    ).toBe(true);
    expect(isValidSecGovUrl('http://www.sec.gov/Archives/edgar/data/320193/index.htm')).toBe(false);
    expect(isValidSecGovUrl('https://www.sec.gov.attacker.com/Archives/edgar/data/1')).toBe(false);
    expect(isValidSecGovUrl('javascript:alert(1)')).toBe(false);
    expect(isValidSecGovUrl('')).toBe(false);
  });

  it('renders cluster cards, Form 4 rows, footnote price badge, and EN/PL Intl formatting', async () => {
    const { rerender } = renderSecRadarTab({ timezoneMode: 'UTC' });

    const clusterCard = screen.getByTestId('sec-cluster-card-NVDA');
    expect(within(clusterCard).getByText('NVDA')).toBeInTheDocument();
    expect(within(clusterCard).getByText('2026-12-01 – 2026-12-12')).toBeInTheDocument();
    expect(
      within(clusterCard).getByText(formatCurrencyAmount('1250000.50000000', 'USD', 'en', 2)),
    ).toBeInTheDocument();
    expect(clusterCard.querySelector('.num-mono')).not.toBeNull();

    const nvdaRow = screen.getByTestId('sec-form4-row-tx-valid-buy');
    expect(within(nvdaRow).getByText('HUANG JEN HSUN')).toBeInTheDocument();
    expect(within(nvdaRow).getByText(en.sec.codes.P)).toBeInTheDocument();
    expect(
      within(nvdaRow).getByText(new RegExp(formatTimestamp(SAMPLE_TS, 'en', 'UTC'))),
    ).toBeInTheDocument();

    const footnoteRow = screen.getByTestId('sec-form4-row-tx-footnote-amendment');
    expect(within(footnoteRow).getByText(en.sec.labels.amendmentBadge)).toBeInTheDocument();
    const footnoteBadge = screen.getByTestId('sec-form4-footnote-tx-footnote-amendment');
    expect(footnoteBadge).toHaveTextContent(en.sec.labels.footnotePrice);
    expect(footnoteBadge).toHaveAttribute('title', 'RSU vesting settled at footnote price.');

    const derivRow = screen.getByTestId('sec-form4-row-tx-unsafe-js-url');
    expect(within(derivRow).getByText(en.sec.labels.derivativeBadge)).toBeInTheDocument();

    // Switch to Polish locale and verify localized copy + decimal comma formatting
    await act(async () => {
      await i18n.changeLanguage('pl');
    });
    rerender(
      <I18nextProvider i18n={i18n}>
        <SecRadarTab
          clusters={SAMPLE_CLUSTERS}
          transactions={SAMPLE_TRANSACTIONS}
          loading={false}
          error={null}
          activeSymbol="AAPL"
          timezoneMode="UTC"
          onSelectSymbol={vi.fn()}
          onRetry={vi.fn()}
        />
      </I18nextProvider>,
    );

    const clusterCardPl = screen.getByTestId('sec-cluster-card-NVDA');
    expect(
      within(clusterCardPl).getByText(formatCurrencyAmount('1250000.50000000', 'USD', 'pl', 2), {
        normalizer: (str) => str,
      }),
    ).toBeInTheDocument();
    expect(screen.getByText(pl.sec.clustersTitle)).toBeInTheDocument();
    expect(screen.getByText(pl.sec.filingsTitle)).toBeInTheDocument();
  });

  it('enforces safe https://www.sec.gov/ links with rel="noopener noreferrer" and omits invalid links', () => {
    const onSelectSymbol = vi.fn();
    renderSecRadarTab({ onSelectSymbol });

    const validLink = screen.getByTestId('sec-form4-link-tx-valid-buy');
    expect(validLink.tagName).toBe('A');
    expect(validLink).toHaveAttribute(
      'href',
      'https://www.sec.gov/Archives/edgar/data/1045810/000104581026000101/0001045810-26-000101-index.htm',
    );
    expect(validLink).toHaveAttribute('target', '_blank');
    expect(validLink).toHaveAttribute('rel', 'noopener noreferrer');

    // Clicking the external SEC link must NOT trigger symbol switch on the parent row
    fireEvent.click(validLink);
    expect(onSelectSymbol).not.toHaveBeenCalled();

    // Non-https / non-sec.gov / javascript URLs must never render an anchor link
    expect(screen.queryByTestId('sec-form4-link-tx-footnote-amendment')).not.toBeInTheDocument();
    expect(screen.queryByTestId('sec-form4-link-tx-unsafe-js-url')).not.toBeInTheDocument();
    expect(
      within(screen.getByTestId('sec-form4-row-tx-footnote-amendment')).queryByRole('link'),
    ).not.toBeInTheDocument();
    expect(
      within(screen.getByTestId('sec-form4-row-tx-unsafe-js-url')).queryByRole('link'),
    ).not.toBeInTheDocument();
  });

  it('switches symbol on cluster card or row click, and filters by Buys (P) and active symbol with reset', () => {
    const onSelectSymbol = vi.fn();
    renderSecRadarTab({ activeSymbol: 'AAPL', onSelectSymbol });

    fireEvent.click(screen.getByTestId('sec-cluster-card-NVDA'));
    expect(onSelectSymbol).toHaveBeenCalledTimes(1);
    expect(onSelectSymbol).toHaveBeenCalledWith('NVDA');

    fireEvent.click(screen.getByTestId('sec-form4-row-tx-unsafe-js-url'));
    expect(onSelectSymbol).toHaveBeenCalledTimes(2);
    expect(onSelectSymbol).toHaveBeenLastCalledWith('MSFT');

    // Filter to open-market non-derivative Buys (P) -> keeps tx-valid-buy, hides A and derivative P
    fireEvent.click(screen.getByTestId('sec-filter-code-P'));
    expect(screen.getByTestId('sec-form4-row-tx-valid-buy')).toBeInTheDocument();
    expect(screen.queryByTestId('sec-form4-row-tx-footnote-amendment')).not.toBeInTheDocument();
    expect(screen.queryByTestId('sec-form4-row-tx-unsafe-js-url')).not.toBeInTheDocument();

    // Also filter to activeSymbol (AAPL) -> filtered empty state with reset button
    fireEvent.click(screen.getByTestId('sec-filter-symbol-ACTIVE'));
    expect(screen.getByTestId('sec-filtered-empty-state')).toBeInTheDocument();

    fireEvent.click(screen.getByTestId('sec-reset-filters-btn'));
    expect(screen.getByTestId('sec-form4-row-tx-valid-buy')).toBeInTheDocument();
    expect(screen.getByTestId('sec-form4-row-tx-footnote-amendment')).toBeInTheDocument();
    expect(screen.getByTestId('sec-form4-row-tx-unsafe-js-url')).toBeInTheDocument();
  });

  it('renders loading, empty, empty-clusters, and error states with retry callback', () => {
    const onRetry = vi.fn();
    const { rerender } = renderSecRadarTab({
      clusters: [],
      transactions: [],
      loading: true,
      onRetry,
    });
    expect(screen.getByTestId('sec-loading-skeleton')).toHaveAttribute('aria-busy', 'true');

    rerender(
      <I18nextProvider i18n={i18n}>
        <SecRadarTab
          clusters={[]}
          transactions={[]}
          loading={false}
          error={null}
          activeSymbol="AAPL"
          timezoneMode="UTC"
          onSelectSymbol={vi.fn()}
          onRetry={onRetry}
        />
      </I18nextProvider>,
    );
    expect(screen.getByTestId('sec-empty-state')).toBeInTheDocument();

    rerender(
      <I18nextProvider i18n={i18n}>
        <SecRadarTab
          clusters={[]}
          transactions={SAMPLE_TRANSACTIONS}
          loading={false}
          error={null}
          activeSymbol="AAPL"
          timezoneMode="UTC"
          onSelectSymbol={vi.fn()}
          onRetry={onRetry}
        />
      </I18nextProvider>,
    );
    expect(screen.getByTestId('sec-clusters-empty')).toBeInTheDocument();

    rerender(
      <I18nextProvider i18n={i18n}>
        <SecRadarTab
          clusters={[]}
          transactions={[]}
          loading={false}
          error={{ code: 'ERR_SEC_FETCH_FAILED', meta: {} }}
          activeSymbol="AAPL"
          timezoneMode="UTC"
          onSelectSymbol={vi.fn()}
          onRetry={onRetry}
        />
      </I18nextProvider>,
    );
    expect(screen.getByTestId('sec-error-banner')).toHaveTextContent(
      en.errors.ERR_SEC_FETCH_FAILED,
    );
    fireEvent.click(screen.getByTestId('sec-retry-btn'));
    expect(onRetry).toHaveBeenCalledTimes(1);
  });

  it('maintains 100% EN/PL i18n key parity for sec.*, status.workers.sec_edgar, and errors.ERR_SEC_*', () => {
    const enRecord = en as Record<string, unknown>;
    const plRecord = pl as Record<string, unknown>;

    expect(flattenKeys((enRecord.sec ?? {}) as Record<string, unknown>)).toEqual(
      flattenKeys((plRecord.sec ?? {}) as Record<string, unknown>),
    );
    expect(en.intel.tabs.sec.trim().length).toBeGreaterThan(0);
    expect(pl.intel.tabs.sec.trim().length).toBeGreaterThan(0);

    expect(en.status.workers.sec_edgar.trim().length).toBeGreaterThan(0);
    expect(pl.status.workers.sec_edgar.trim().length).toBeGreaterThan(0);

    for (const errCode of [
      'ERR_SEC_USER_AGENT_INVALID',
      'ERR_SEC_FETCH_FAILED',
      'ERR_SEC_WORKER_FAILED',
      'ERR_SEC_RATE_LIMITED',
    ] as const) {
      expect(en.errors[errCode].trim().length).toBeGreaterThan(0);
      expect(pl.errors[errCode].trim().length).toBeGreaterThan(0);
    }
  });
});
