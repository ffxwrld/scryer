import { render, waitFor } from '@testing-library/react';
import { createRef } from 'react';
import { I18nextProvider } from 'react-i18next';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { i18n } from '../i18n';
import { fetchCandles } from '../lib/marketApi';
import type { ChartCandle, WsCandleMessage } from '../types/market';
import { CandleChart } from './CandleChart';

const {
  mockCreateChart,
  mockAddSeries,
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
    expect(mockRemove).toHaveBeenCalledTimes(1);
  });
});
