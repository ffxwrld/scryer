import { render, waitFor } from '@testing-library/react';
import { createRef } from 'react';
import { I18nextProvider } from 'react-i18next';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { i18n } from '../i18n';
import { fetchCandles } from '../lib/marketApi';
import type { AnomalyEventDTO } from '../types/anomaly';
import type { ChartCandle, WsCandleMessage } from '../types/market';
import type { SecForm4TransactionDTO } from '../types/sec';
import { CandleChart } from './CandleChart';

const {
  mockCreateChart,
  mockAddSeries,
  mockCreateSeriesMarkers,
  mockSetMarkers,
  mockDetachMarkers,
  mockSeriesPriceScale,
  mockChartTimeScale,
  mockApplyOptions,
  mockResize,
  mockRemove,
  mockSetData,
  mockUpdate,
  mockFitContent,
} = vi.hoisted(() => {
  const seriesPriceScaleApply = vi.fn();
  const seriesPriceScale = vi.fn(() => ({ applyOptions: seriesPriceScaleApply }));
  const fitContent = vi.fn();
  const chartTimeScale = vi.fn(() => ({ fitContent, applyOptions: vi.fn() }));
  const setData = vi.fn();
  const update = vi.fn();
  const addSeries = vi.fn(() => ({
    setData,
    update,
    priceScale: seriesPriceScale,
  }));
  const setMarkers = vi.fn();
  const detachMarkers = vi.fn();
  const createSeriesMarkers = vi.fn(() => ({
    setMarkers,
    markers: vi.fn(() => []),
    detach: detachMarkers,
  }));
  const applyOptions = vi.fn();
  const resize = vi.fn();
  const remove = vi.fn();
  const createChart = vi.fn(() => ({
    addSeries,
    timeScale: chartTimeScale,
    applyOptions,
    subscribeCrosshairMove: vi.fn(),
    unsubscribeCrosshairMove: vi.fn(),
    resize,
    remove,
  }));

  return {
    mockCreateChart: createChart,
    mockAddSeries: addSeries,
    mockCreateSeriesMarkers: createSeriesMarkers,
    mockSetMarkers: setMarkers,
    mockDetachMarkers: detachMarkers,
    mockSeriesPriceScale: seriesPriceScale,
    mockChartTimeScale: chartTimeScale,
    mockApplyOptions: applyOptions,
    mockResize: resize,
    mockRemove: remove,
    mockSetData: setData,
    mockUpdate: update,
    mockFitContent: fitContent,
  };
});

vi.mock('lightweight-charts', () => ({
  CandlestickSeries: 'CandlestickSeries',
  HistogramSeries: 'HistogramSeries',
  ColorType: { Solid: 'solid' },
  CrosshairMode: { Normal: 0 },
  LineStyle: { Dashed: 2 },
  TickMarkType: {
    Year: 0,
    Month: 1,
    DayOfMonth: 2,
    Time: 3,
    TimeWithSeconds: 4,
  },
  createChart: mockCreateChart,
  createSeriesMarkers: mockCreateSeriesMarkers,
}));

vi.mock('../lib/marketApi', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../lib/marketApi')>();
  return {
    ...actual,
    fetchCandles: vi.fn(),
  };
});

const mockedFetchCandles = vi.mocked(fetchCandles);

class ResizeObserverStub {
  observe = vi.fn();
  unobserve = vi.fn();
  disconnect = vi.fn();
}

const SAMPLE_CANDLES: ChartCandle[] = [
  {
    time: 1797163200,
    open: '94000.00000000',
    high: '94050.00000000',
    low: '93980.00000000',
    close: '94025.00000000',
    volume: '1.25000000',
    is_closed: true,
  },
  {
    time: 1797163260,
    open: '94025.00000000',
    high: '94100.00000000',
    low: '94010.00000000',
    close: '94090.00000000',
    volume: '2.50000000',
    is_closed: false,
  },
];

describe('CandleChart', () => {
  beforeEach(async () => {
    vi.clearAllMocks();
    vi.stubGlobal('ResizeObserver', ResizeObserverStub);
    await i18n.changeLanguage('en');

    mockedFetchCandles.mockImplementation(async (symbol, interval) => ({
      symbol,
      interval,
      candles: SAMPLE_CANDLES,
    }));
  });

  it('does not reload historical candles when onLatestBarLoaded identity or feedStatus changes, and reloads on interval change', async () => {
    const liveTickHandlerRef = createRef<((msg: WsCandleMessage) => void) | null>();
    const onLatestBarLoaded1 = vi.fn();
    const onLatestBarLoaded2 = vi.fn();
    const onLatestBarLoaded3 = vi.fn();

    const { rerender, unmount } = render(
      <I18nextProvider i18n={i18n}>
        <CandleChart
          symbol="BTCUSDT"
          interval="1m"
          timezoneMode="UTC"
          feedStatus="RECONNECTING"
          liveTickHandlerRef={liveTickHandlerRef}
          onLatestBarLoaded={onLatestBarLoaded1}
        />
      </I18nextProvider>,
    );

    await waitFor(() => {
      expect(mockedFetchCandles).toHaveBeenCalledTimes(1);
    });
    expect(mockedFetchCandles).toHaveBeenNthCalledWith(
      1,
      'BTCUSDT',
      '1m',
      500,
      expect.any(AbortSignal),
    );
    await waitFor(() => {
      expect(onLatestBarLoaded1).toHaveBeenCalledWith(SAMPLE_CANDLES[1]);
    });
    expect(mockCreateChart).toHaveBeenCalledTimes(1);
    expect(mockAddSeries).toHaveBeenCalledTimes(2);
    expect(mockSeriesPriceScale).toHaveBeenCalledTimes(2);
    expect(mockChartTimeScale).toHaveBeenCalled();
    expect(mockFitContent).toHaveBeenCalledTimes(1);
    expect(mockApplyOptions).toHaveBeenCalled();
    expect(mockSetData).toHaveBeenCalled();
    expect(mockUpdate).not.toHaveBeenCalled();
    expect(mockResize).not.toHaveBeenCalled();

    // Re-render with new callback identity + LIVE feedStatus -> must NOT re-fetch or wipe chart
    rerender(
      <I18nextProvider i18n={i18n}>
        <CandleChart
          symbol="BTCUSDT"
          interval="1m"
          timezoneMode="UTC"
          feedStatus="LIVE"
          liveTickHandlerRef={liveTickHandlerRef}
          onLatestBarLoaded={onLatestBarLoaded2}
        />
      </I18nextProvider>,
    );

    // Re-render with another callback identity + STALE feedStatus -> still only 1 fetch
    rerender(
      <I18nextProvider i18n={i18n}>
        <CandleChart
          symbol="BTCUSDT"
          interval="1m"
          timezoneMode="UTC"
          feedStatus="STALE"
          liveTickHandlerRef={liveTickHandlerRef}
          onLatestBarLoaded={onLatestBarLoaded3}
        />
      </I18nextProvider>,
    );

    expect(mockedFetchCandles).toHaveBeenCalledTimes(1);
    expect(mockCreateChart).toHaveBeenCalledTimes(1);
    expect(mockRemove).not.toHaveBeenCalled();

    // Switching interval to '5m' MUST trigger a second fetch for ('BTCUSDT', '5m')
    rerender(
      <I18nextProvider i18n={i18n}>
        <CandleChart
          symbol="BTCUSDT"
          interval="5m"
          timezoneMode="UTC"
          feedStatus="STALE"
          liveTickHandlerRef={liveTickHandlerRef}
          onLatestBarLoaded={onLatestBarLoaded3}
        />
      </I18nextProvider>,
    );

    await waitFor(() => {
      expect(mockedFetchCandles).toHaveBeenCalledTimes(2);
    });
    expect(mockedFetchCandles).toHaveBeenNthCalledWith(
      2,
      'BTCUSDT',
      '5m',
      500,
      expect.any(AbortSignal),
    );
    await waitFor(() => {
      expect(onLatestBarLoaded3).toHaveBeenCalledWith(SAMPLE_CANDLES[1]);
    });

    unmount();
    expect(mockDetachMarkers).toHaveBeenCalledTimes(1);
    expect(mockRemove).toHaveBeenCalledTimes(1);
  });

  it('creates v5 markers plugin, clears on symbol/interval switch, syncs #F97316 markers, and detaches before remove', async () => {
    const liveTickHandlerRef = createRef<((msg: WsCandleMessage) => void) | null>();
    const anomalies: AnomalyEventDTO[] = [
      {
        id: 'anom-bar-1',
        detected_at: 1797163215, // aligns to 1797163200 on 1m
        symbol: 'BTCUSDT',
        anomaly_type: 'VOLUME_SPIKE',
        severity: 'HIGH',
        z_score: '4.2500',
        metric_value: '250.00000000',
        baseline_mean: '50.00000000',
        baseline_std: '47.05882353',
        metadata: {},
        delivery_status: 'SENT',
      },
      {
        id: 'anom-unloaded',
        detected_at: 1797169999, // not in SAMPLE_CANDLES
        symbol: 'BTCUSDT',
        anomaly_type: 'PRICE_MOVE',
        severity: 'CRITICAL',
        z_score: '5.5000',
        metric_value: '0.08000000',
        baseline_mean: '0.00100000',
        baseline_std: '0.01436364',
        metadata: {},
        delivery_status: 'SENT',
      },
    ];

    const { rerender, unmount } = render(
      <I18nextProvider i18n={i18n}>
        <CandleChart
          symbol="BTCUSDT"
          interval="1m"
          timezoneMode="UTC"
          feedStatus="LIVE"
          liveTickHandlerRef={liveTickHandlerRef}
          anomalies={anomalies}
        />
      </I18nextProvider>,
    );

    expect(mockCreateSeriesMarkers).toHaveBeenCalledTimes(1);
    expect(mockCreateSeriesMarkers).toHaveBeenCalledWith(
      expect.objectContaining({ setData: mockSetData }),
      [],
    );

    await waitFor(() => {
      expect(mockSetMarkers).toHaveBeenCalledWith([
        {
          time: 1797163200,
          position: 'aboveBar',
          shape: 'circle',
          color: '#F97316',
          id: 'anom-bar-1',
        },
      ]);
    });

    mockSetMarkers.mockClear();

    // Switching symbol clears markers immediately with []
    rerender(
      <I18nextProvider i18n={i18n}>
        <CandleChart
          symbol="ETHUSDT"
          interval="1m"
          timezoneMode="UTC"
          feedStatus="LIVE"
          liveTickHandlerRef={liveTickHandlerRef}
          anomalies={[]}
        />
      </I18nextProvider>,
    );

    expect(mockSetMarkers).toHaveBeenCalledWith([]);
    await waitFor(() => {
      expect(mockedFetchCandles).toHaveBeenCalledTimes(2);
    });

    unmount();
    expect(mockDetachMarkers).toHaveBeenCalledTimes(1);
    expect(mockRemove).toHaveBeenCalledTimes(1);
    expect(mockDetachMarkers.mock.invocationCallOrder[0]).toBeLessThan(
      mockRemove.mock.invocationCallOrder[0]!,
    );
  });

  it('merges Anomaly (#F97316) and Insider Buy (#EAB308) markers into a single ascending setMarkers call', async () => {
    const liveTickHandlerRef = createRef<((msg: WsCandleMessage) => void) | null>();
    const anomalies: AnomalyEventDTO[] = [
      {
        id: 'anom-2',
        detected_at: 1797163265, // aligns to 1797163260 on 1m
        symbol: 'AAPL',
        anomaly_type: 'VOLUME_SPIKE',
        severity: 'CRITICAL',
        z_score: '5.1000',
        metric_value: '900.00000000',
        baseline_mean: '100.00000000',
        baseline_std: '156.86274510',
        metadata: {},
        delivery_status: 'SENT',
      },
    ];
    const insiderTransactions: SecForm4TransactionDTO[] = [
      {
        id: 'sec-buy-1',
        accession_number: '0000320193-26-000020',
        transaction_index: 0,
        symbol: 'AAPL',
        cik: '0000320193',
        insider_name: 'COOK TIMOTHY D',
        insider_title: 'CEO',
        is_director: true,
        is_officer: true,
        is_amendment: false,
        is_derivative: false,
        transaction_code: 'P',
        transaction_date: '2026-12-13', // earliest loaded bar on 2026-12-13 is 1797163200
        filing_accepted_at: 1797190245,
        shares: '2500.00000000',
        price_per_share: '190.00000000',
        total_value_usd: '475000.00000000',
        footnote_text: null,
        source_url: 'https://www.sec.gov/Archives/edgar/data/320193/000032019326000020/0000320193-26-000020-index.htm',
      },
      {
        id: 'sec-sale-ignored',
        accession_number: '0000320193-26-000021',
        transaction_index: 0,
        symbol: 'AAPL',
        cik: '0000320193',
        insider_name: 'MAESTRI LUCA',
        insider_title: 'CFO',
        is_director: false,
        is_officer: true,
        is_amendment: false,
        is_derivative: false,
        transaction_code: 'S',
        transaction_date: '2026-12-13',
        filing_accepted_at: 1797190300,
        shares: '1000.00000000',
        price_per_share: '190.00000000',
        total_value_usd: '190000.00000000',
        footnote_text: null,
        source_url: 'https://www.sec.gov/Archives/edgar/data/320193/000032019326000021/0000320193-26-000021-index.htm',
      },
    ];

    render(
      <I18nextProvider i18n={i18n}>
        <CandleChart
          symbol="AAPL"
          interval="1m"
          timezoneMode="UTC"
          feedStatus="LIVE"
          liveTickHandlerRef={liveTickHandlerRef}
          anomalies={anomalies}
          insiderTransactions={insiderTransactions}
        />
      </I18nextProvider>,
    );

    await waitFor(() => {
      expect(mockSetMarkers).toHaveBeenLastCalledWith([
        {
          time: 1797163200,
          position: 'belowBar',
          shape: 'arrowUp',
          color: '#EAB308',
          id: 'sec-buy-1',
        },
        {
          time: 1797163260,
          position: 'aboveBar',
          shape: 'circle',
          color: '#F97316',
          id: 'anom-2',
        },
      ]);
    });
  });
});
