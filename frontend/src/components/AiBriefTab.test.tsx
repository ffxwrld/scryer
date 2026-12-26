import { act, fireEvent, render, renderHook, screen, waitFor, within } from '@testing-library/react';
import { I18nextProvider } from 'react-i18next';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useResearchBrief } from '../hooks/useResearchBrief';
import { i18n } from '../i18n';
import en from '../i18n/locales/en.json';
import pl from '../i18n/locales/pl.json';
import type { ResearchBriefResponse, ResearchReasonCode } from '../types/research';
import { AiBriefTab, type AiBriefTabProps } from './AiBriefTab';

const SAMPLE_TS = 1797190245; // 2026-12-13T19:30:45Z

const SAMPLE_AI_VERIFIED_BRIEF: ResearchBriefResponse = {
  symbol: 'NVDA',
  lang: 'en',
  mode: 'AI_VERIFIED',
  reason_code: null,
  cached: false,
  evidence_hash: 'a1b2c3d4e5f60718',
  generated_at: SAMPLE_TS,
  model: 'gemini-2.5-flash',
  disclaimer_code: 'DECISION_SUPPORT_ONLY',
  bull_insufficient_evidence: false,
  bear_insufficient_evidence: false,
  rejected_claims_count: 0,
  bull_points: [
    {
      claim: '90-day momentum remains positive alongside controlled drawdown.',
      source_ids: ['SRC-1'],
      confidence: 'high',
    },
  ],
  bear_points: [
    {
      claim: 'Recent anomaly event detected elevated volume variance.',
      source_ids: ['SRC-2', 'SRC-3'],
      confidence: 'medium',
    },
  ],
  sources: [
    {
      source_id: 'SRC-1',
      source_type: 'market_metrics',
      title: 'NVDA 90d Market Metrics',
      published_at: SAMPLE_TS - 3600,
      summary: '90d return +18.5%, max drawdown -9.2%',
      accession_number: null,
      source_url: 'https://www.sec.gov/Archives/edgar/data/1045810/000104581026000101/0001045810-26-000101-index.htm',
    },
    {
      source_id: 'SRC-2',
      source_type: 'anomaly_event',
      title: 'NVDA Volume Spike (Z=3.75)',
      published_at: SAMPLE_TS - 1800,
      summary: 'Observed volume 2.3x above 30-bar baseline',
      accession_number: null,
      source_url: 'http://evil.example.com/fake-sec-filing',
    },
    {
      source_id: 'SRC-3',
      source_type: 'sec_form4',
      title: 'Form 4 Insider Purchase',
      published_at: SAMPLE_TS - 900,
      summary: 'Open-market buy reported',
      accession_number: '0001045810-26-000101',
      source_url: 'javascript:alert(1)',
    },
  ],
};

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

function renderAiBriefTab(overrides: Partial<AiBriefTabProps> = {}) {
  const onGenerate = overrides.onGenerate ?? vi.fn();
  const onRetry = overrides.onRetry ?? vi.fn();
  const props: AiBriefTabProps = {
    brief: null,
    loading: false,
    generating: false,
    error: null,
    activeSymbol: 'NVDA',
    timezoneMode: 'UTC',
    onGenerate,
    onRetry,
    ...overrides,
  };
  const view = render(
    <I18nextProvider i18n={i18n}>
      <AiBriefTab {...props} />
    </I18nextProvider>,
  );
  return { ...view, onGenerate, onRetry };
}

describe('AiBriefTab', () => {
  beforeEach(async () => {
    await i18n.changeLanguage('en');
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('renders empty state and calls onGenerate only on explicit user click (no auto-generation on mount)', () => {
    const onGenerate = vi.fn();
    renderAiBriefTab({ brief: null, loading: false, error: null, onGenerate });

    expect(onGenerate).not.toHaveBeenCalled();

    const generateBtn = screen.getByTestId('ai-brief-generate-btn');
    expect(generateBtn).toBeInTheDocument();

    fireEvent.click(generateBtn);
    expect(onGenerate).toHaveBeenCalledTimes(1);
  });

  it('useResearchBrief fetches cached GET only on mount/symbol change and only triggers POST on generate()', async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const method = init?.method ?? 'GET';
      const url = String(input);
      if (method === 'GET') {
        return new Response(
          JSON.stringify({
            error_code: 'ERR_BRIEF_NOT_CACHED',
            meta: { symbol: url.includes('AAPL') ? 'AAPL' : 'NVDA', lang: 'en' },
          }),
          { status: 404, headers: { 'Content-Type': 'application/json' } },
        );
      }
      return new Response(JSON.stringify(SAMPLE_AI_VERIFIED_BRIEF), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
    });
    vi.stubGlobal('fetch', fetchMock);

    const { result, rerender } = renderHook(
      ({ symbol, lang }: { symbol: string; lang: 'en' | 'pl' }) => useResearchBrief(symbol, lang),
      { initialProps: { symbol: 'NVDA', lang: 'en' } },
    );

    await waitFor(() => {
      expect(result.current.loading).toBe(false);
    });

    // 404 ERR_BRIEF_NOT_CACHED cleanly sets brief=null without error banner and ZERO POST calls
    expect(result.current.brief).toBeNull();
    expect(result.current.error).toBeNull();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls[0]?.[1]?.method ?? 'GET').toBe('GET');

    // Switching symbol only fires GET, never POST
    rerender({ symbol: 'AAPL', lang: 'en' });
    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledTimes(2);
    });
    expect(fetchMock.mock.calls.every(([, init]) => (init?.method ?? 'GET') === 'GET')).toBe(true);

    // Explicit generate() triggers POST
    await act(async () => {
      await result.current.generate();
    });
    expect(fetchMock).toHaveBeenCalledTimes(3);
    expect(fetchMock.mock.calls[2]?.[1]?.method).toBe('POST');
    expect(result.current.brief?.mode).toBe('AI_VERIFIED');
  });

  it('renders Bull (text-up) vs Bear (text-down), confidence badges, clickable [SRC-1] pill, and strict SEC links', () => {
    const { container } = renderAiBriefTab({ brief: SAMPLE_AI_VERIFIED_BRIEF });

    expect(screen.getByTestId('ai-brief-disclaimer')).toBeVisible();
    expect(container.querySelector('.text-up')).not.toBeNull();
    expect(container.querySelector('.text-down')).not.toBeNull();
    expect(
      screen.getByText('90-day momentum remains positive alongside controlled drawdown.'),
    ).toBeInTheDocument();
    expect(
      screen.getByText('Recent anomaly event detected elevated volume variance.'),
    ).toBeInTheDocument();

    // Confidence badges rendered
    expect(screen.getByText(/high|wysok/i)).toBeInTheDocument();
    expect(screen.getByText(/medium|średn/i)).toBeInTheDocument();

    // Clicking [SRC-1] citation pill expands and highlights SRC-1 in Verified Sources
    const src1Pill = screen.getByTestId('ai-citation-pill-SRC-1');
    fireEvent.click(src1Pill);

    const sourcesSection = screen.getByTestId('ai-brief-sources');
    expect(within(sourcesSection).getByText('NVDA 90d Market Metrics')).toBeVisible();
    expect(within(sourcesSection).getByText('90d return +18.5%, max drawdown -9.2%')).toBeVisible();

    const highlightedItem = sourcesSection.querySelector(
      '[data-highlighted="true"], [data-source-id="SRC-1"], [data-testid="ai-source-SRC-1"]',
    );
    expect(highlightedItem).not.toBeNull();

    // Strict SEC link enforcement: only https://www.sec.gov/ renders an anchor with rel="noopener noreferrer"
    const links = within(sourcesSection).getAllByRole('link');
    expect(links).toHaveLength(1);
    expect(links[0]).toHaveAttribute(
      'href',
      'https://www.sec.gov/Archives/edgar/data/1045810/000104581026000101/0001045810-26-000101-index.htm',
    );
    expect(links[0]).toHaveAttribute('target', '_blank');
    expect(links[0]).toHaveAttribute('rel', 'noopener noreferrer');
    expect(sourcesSection.innerHTML).not.toContain('javascript:alert(1)');
  });

  it('renders EVIDENCE_ONLY banner with localized reason_code, insufficient evidence states, and EN/PL switching', async () => {
    const reasonCodes: ResearchReasonCode[] = [
      'LLM_NOT_CONFIGURED',
      'LLM_DAILY_BUDGET_EXCEEDED',
      'LLM_CIRCUIT_OPEN',
      'LLM_UPSTREAM_UNAVAILABLE',
      'LLM_INVALID_OUTPUT',
    ];

    const evidenceOnlyBrief: ResearchBriefResponse = {
      ...SAMPLE_AI_VERIFIED_BRIEF,
      mode: 'EVIDENCE_ONLY',
      reason_code: 'LLM_NOT_CONFIGURED',
      model: null,
      bull_insufficient_evidence: true,
      bear_insufficient_evidence: true,
      bull_points: [],
      bear_points: [],
    };

    const { rerender } = renderAiBriefTab({ brief: evidenceOnlyBrief });
    expect(screen.getByTestId('ai-brief-disclaimer')).toBeVisible();
    const banner = screen.getByTestId('ai-brief-evidence-only-banner');
    expect(banner).toBeVisible();

    const enRecord = en as Record<string, unknown>;
    const plRecord = pl as Record<string, unknown>;
    const enResearch = (enRecord.research ?? {}) as Record<string, unknown>;
    const plResearch = (plRecord.research ?? {}) as Record<string, unknown>;
    const enReasons = (enResearch.reasons ?? {}) as Record<string, string>;
    const plReasons = (plResearch.reasons ?? {}) as Record<string, string>;

    for (const code of reasonCodes) {
      rerender(
        <I18nextProvider i18n={i18n}>
          <AiBriefTab
            brief={{ ...evidenceOnlyBrief, reason_code: code }}
            loading={false}
            generating={false}
            error={null}
            activeSymbol="NVDA"
            timezoneMode="UTC"
            onGenerate={vi.fn()}
            onRetry={vi.fn()}
          />
        </I18nextProvider>,
      );
      const expectedEnReason = enReasons[code];
      expect(typeof expectedEnReason).toBe('string');
      if (!expectedEnReason) {
        throw new Error(`Missing en.research.reasons.${code}`);
      }
      expect(screen.getByTestId('ai-brief-evidence-only-banner')).toHaveTextContent(expectedEnReason);
    }

    // Switch to Polish locale
    await act(async () => {
      await i18n.changeLanguage('pl');
    });
    rerender(
      <I18nextProvider i18n={i18n}>
        <AiBriefTab
          brief={{ ...evidenceOnlyBrief, lang: 'pl', reason_code: 'LLM_CIRCUIT_OPEN' }}
          loading={false}
          generating={false}
          error={null}
          activeSymbol="NVDA"
          timezoneMode="UTC"
          onGenerate={vi.fn()}
          onRetry={vi.fn()}
        />
      </I18nextProvider>,
    );
    const expectedPlReason = plReasons.LLM_CIRCUIT_OPEN;
    expect(typeof expectedPlReason).toBe('string');
    if (!expectedPlReason) {
      throw new Error('Missing pl.research.reasons.LLM_CIRCUIT_OPEN');
    }
    expect(screen.getByTestId('ai-brief-evidence-only-banner')).toHaveTextContent(expectedPlReason);
    const expectedPlDisclaimer = String(plResearch.disclaimer ?? '');
    expect(expectedPlDisclaimer.trim().length).toBeGreaterThan(0);
    expect(screen.getByTestId('ai-brief-disclaimer')).toHaveTextContent(expectedPlDisclaimer);
  });

  it('renders loading skeleton and inline error banner for research error codes', () => {
    const { rerender } = renderAiBriefTab({
      brief: null,
      loading: true,
      generating: false,
      error: null,
    });
    expect(screen.getByTestId('ai-brief-loading-skeleton')).toHaveAttribute('aria-busy', 'true');

    const onRetry = vi.fn();
    rerender(
      <I18nextProvider i18n={i18n}>
        <AiBriefTab
          brief={null}
          loading={false}
          generating={false}
          error={{ code: 'ERR_RESEARCH_RATE_LIMITED', meta: { retry_after_seconds: 60 } }}
          activeSymbol="NVDA"
          timezoneMode="UTC"
          onGenerate={vi.fn()}
          onRetry={onRetry}
        />
      </I18nextProvider>,
    );
    const errBanner = screen.getByTestId('ai-brief-error-banner');
    expect(errBanner).toBeVisible();
  });

  it('maintains 100% EN/PL i18n key parity for research.* and errors.ERR_BRIEF_* / ERR_RESEARCH_*', () => {
    const enRecord = en as Record<string, unknown>;
    const plRecord = pl as Record<string, unknown>;

    const enResearch = (enRecord.research ?? {}) as Record<string, unknown>;
    const plResearch = (plRecord.research ?? {}) as Record<string, unknown>;
    expect(Object.keys(enResearch).length).toBeGreaterThan(0);
    expect(flattenKeys(enResearch)).toEqual(flattenKeys(plResearch));

    const enErrors = (enRecord.errors ?? {}) as Record<string, string>;
    const plErrors = (plRecord.errors ?? {}) as Record<string, string>;
    for (const errCode of [
      'ERR_BRIEF_NOT_CACHED',
      'ERR_RESEARCH_RATE_LIMITED',
      'ERR_BRIEF_GENERATION_IN_PROGRESS',
    ] as const) {
      expect((enErrors[errCode] ?? '').trim().length).toBeGreaterThan(0);
      expect((plErrors[errCode] ?? '').trim().length).toBeGreaterThan(0);
    }

    const enIntelTabs = ((enRecord.intel as Record<string, unknown>)?.tabs ?? {}) as Record<
      string,
      string
    >;
    const plIntelTabs = ((plRecord.intel as Record<string, unknown>)?.tabs ?? {}) as Record<
      string,
      string
    >;
    expect((enIntelTabs.ai ?? '').trim().length).toBeGreaterThan(0);
    expect((plIntelTabs.ai ?? '').trim().length).toBeGreaterThan(0);
  });
});
