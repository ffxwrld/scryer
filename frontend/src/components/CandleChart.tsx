import {
  CandlestickSeries,
  ColorType,
  CrosshairMode,
  HistogramSeries,
  LineStyle,
  TickMarkType,
  createChart,
  createSeriesMarkers,
  type CandlestickData,
  type HistogramData,
  type IChartApi,
  type ISeriesApi,
  type ISeriesMarkersPluginApi,
  type Time,
  type UTCTimestamp,
} from 'lightweight-charts';
import { useCallback, useEffect, useRef, useState, type MutableRefObject } from 'react';
import { useTranslation } from 'react-i18next';
import { buildAnomalyChartMarkers } from '../lib/anomalyMarkers';
import { mergeLiveCandleIntoInterval } from '../lib/candleBucket';
import { buildInsiderBuyChartMarkers, mergeChartMarkers } from '../lib/chartMarkers';
import { formatPrice, formatTimestamp, formatVolume, normalizeLocale } from '../lib/formatters';
import { MarketApiError, fetchCandles } from '../lib/marketApi';
import type { AnomalyEventDTO } from '../types/anomaly';
import type {
  CandleInterval,
  ChartCandle,
  FeedStatus,
  TimezoneMode,
  WsCandleMessage,
} from '../types/market';
import type { SecForm4TransactionDTO } from '../types/sec';

const EMPTY_ANOMALIES: readonly AnomalyEventDTO[] = [];
const EMPTY_INSIDER_TRANSACTIONS: readonly SecForm4TransactionDTO[] = [];

export interface CandleChartProps {
  symbol: string;
  interval: CandleInterval;
  timezoneMode: TimezoneMode;
  feedStatus: FeedStatus;
  liveTickHandlerRef: MutableRefObject<((msg: WsCandleMessage) => void) | null>;
  onLatestBarLoaded?: (candle: ChartCandle | null) => void;
  anomalies?: readonly AnomalyEventDTO[];
  insiderTransactions?: readonly SecForm4TransactionDTO[];
}

interface ChartNumericCandle {
  time: number;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
}

function formatTickMark(
  time: Time,
  tickMarkType: TickMarkType,
  locale: 'en-US' | 'pl-PL',
  timezoneMode: TimezoneMode,
): string | null {
  if (typeof time !== 'number') {
    return typeof time === 'string'
      ? time
      : `${time.year}-${String(time.month).padStart(2, '0')}-${String(time.day).padStart(2, '0')}`;
  }

  const timeZone = timezoneMode === 'UTC' ? 'UTC' : undefined;
  const date = new Date(time * 1000);

  switch (tickMarkType) {
    case TickMarkType.Year:
      return new Intl.DateTimeFormat(locale, { timeZone, year: 'numeric' }).format(date);
    case TickMarkType.Month:
      return new Intl.DateTimeFormat(locale, {
        timeZone,
        year: '2-digit',
        month: 'short',
      }).format(date);
    case TickMarkType.DayOfMonth:
      return new Intl.DateTimeFormat(locale, {
        timeZone,
        month: 'short',
        day: '2-digit',
      }).format(date);
    case TickMarkType.TimeWithSeconds:
      return new Intl.DateTimeFormat(locale, {
        timeZone,
        hour: '2-digit',
        minute: '2-digit',
        second: '2-digit',
        hourCycle: 'h23',
      }).format(date);
    case TickMarkType.Time:
    default:
      return new Intl.DateTimeFormat(locale, {
        timeZone,
        hour: '2-digit',
        minute: '2-digit',
        hourCycle: 'h23',
      }).format(date);
  }
}

export function CandleChart({
  symbol,
  interval,
  timezoneMode,
  feedStatus,
  liveTickHandlerRef,
  onLatestBarLoaded,
  anomalies = EMPTY_ANOMALIES,
  insiderTransactions = EMPTY_INSIDER_TRANSACTIONS,
}: CandleChartProps) {
  const { t, i18n } = useTranslation();

  const containerRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const candleSeriesRef = useRef<ISeriesApi<'Candlestick'> | null>(null);
  const volumeSeriesRef = useRef<ISeriesApi<'Histogram'> | null>(null);
  const markersPluginRef = useRef<ISeriesMarkersPluginApi<Time> | null>(null);

  const lastBarRef = useRef<ChartCandle | null>(null);
  const last1mInBucketRef = useRef<ChartCandle | null>(null);
  const isReadyRef = useRef<boolean>(false);
  const activeSymbolRef = useRef<string>(symbol);
  const activeIntervalRef = useRef<CandleInterval>(interval);
  const languageRef = useRef<string>(i18n.language);
  const onLatestBarLoadedRef = useRef(onLatestBarLoaded);
  const rawBarsMapRef = useRef<Map<number, ChartCandle>>(new Map());
  const anomaliesRef = useRef<readonly AnomalyEventDTO[]>(anomalies);
  const insiderTransactionsRef = useRef<readonly SecForm4TransactionDTO[]>(insiderTransactions);

  const openValRef = useRef<HTMLSpanElement | null>(null);
  const highValRef = useRef<HTMLSpanElement | null>(null);
  const lowValRef = useRef<HTMLSpanElement | null>(null);
  const closeValRef = useRef<HTMLSpanElement | null>(null);
  const volValRef = useRef<HTMLSpanElement | null>(null);

  const [loading, setLoading] = useState<boolean>(true);
  const [isEmpty, setIsEmpty] = useState<boolean>(false);
  const [errorInfo, setErrorInfo] = useState<{
    code: string;
    meta: Record<string, unknown>;
  } | null>(null);
  const [retryToken, setRetryToken] = useState<number>(0);

  activeSymbolRef.current = symbol;
  activeIntervalRef.current = interval;
  languageRef.current = i18n.language;
  onLatestBarLoadedRef.current = onLatestBarLoaded;
  anomaliesRef.current = anomalies;
  insiderTransactionsRef.current = insiderTransactions;

  const syncMarkers = useCallback(() => {
    const plugin = markersPluginRef.current;
    if (!plugin) {
      return;
    }
    const currentAnomalies = anomaliesRef.current;
    const currentInsiderTxs = insiderTransactionsRef.current;
    if (
      (currentAnomalies.length === 0 && currentInsiderTxs.length === 0) ||
      rawBarsMapRef.current.size === 0
    ) {
      plugin.setMarkers([]);
      return;
    }
    const loadedBarTimes = new Set<number>(rawBarsMapRef.current.keys());
    const anomalyMarkers = buildAnomalyChartMarkers(
      currentAnomalies,
      loadedBarTimes,
      activeIntervalRef.current,
    );
    const insiderMarkers = buildInsiderBuyChartMarkers(
      currentInsiderTxs,
      loadedBarTimes,
      activeIntervalRef.current,
    );
    plugin.setMarkers(mergeChartMarkers(anomalyMarkers, insiderMarkers));
  }, []);

  const writeOhlcvLegend = useCallback((bar: ChartCandle | ChartNumericCandle | null) => {
    const lang = languageRef.current;
    if (!bar) {
      if (openValRef.current) openValRef.current.textContent = '—';
      if (highValRef.current) highValRef.current.textContent = '—';
      if (lowValRef.current) lowValRef.current.textContent = '—';
      if (closeValRef.current) closeValRef.current.textContent = '—';
      if (volValRef.current) volValRef.current.textContent = '—';
      return;
    }

    const oStr = typeof bar.open === 'string' ? bar.open : String(bar.open);
    const hStr = typeof bar.high === 'string' ? bar.high : String(bar.high);
    const lStr = typeof bar.low === 'string' ? bar.low : String(bar.low);
    const cStr = typeof bar.close === 'string' ? bar.close : String(bar.close);
    const vStr = typeof bar.volume === 'string' ? bar.volume : String(bar.volume);

    if (openValRef.current) openValRef.current.textContent = formatPrice(oStr, lang);
    if (highValRef.current) highValRef.current.textContent = formatPrice(hStr, lang);
    if (lowValRef.current) lowValRef.current.textContent = formatPrice(lStr, lang);
    if (closeValRef.current) {
      closeValRef.current.textContent = formatPrice(cStr, lang);
      const isUp = Number(cStr) >= Number(oStr);
      closeValRef.current.className = `num-mono font-semibold ${isUp ? 'text-up' : 'text-down'}`;
    }
    if (volValRef.current) volValRef.current.textContent = formatVolume(vStr, lang);
  }, []);

  // Initialize TradingView lightweight-charts v5 once
  useEffect(() => {
    const container = containerRef.current;
    if (!container) {
      return;
    }

    const chart = createChart(container, {
      layout: {
        background: { type: ColorType.Solid, color: '#03121E' },
        textColor: '#9BB3C7',
        fontFamily: '"IBM Plex Mono", ui-monospace, SFMono-Regular, Menlo, monospace',
        fontSize: 11,
      },
      grid: {
        vertLines: { color: 'rgba(18, 51, 76, 0.45)' },
        horzLines: { color: 'rgba(18, 51, 76, 0.45)' },
      },
      rightPriceScale: {
        borderColor: '#12334C',
      },
      timeScale: {
        borderColor: '#12334C',
        timeVisible: true,
        secondsVisible: false,
      },
      crosshair: {
        mode: CrosshairMode.Normal,
        vertLine: {
          color: '#2B9CAE',
          style: LineStyle.Dashed,
          labelBackgroundColor: '#04243C',
        },
        horzLine: {
          color: '#2B9CAE',
          style: LineStyle.Dashed,
          labelBackgroundColor: '#04243C',
        },
      },
      width: container.clientWidth || 600,
      height: container.clientHeight || 360,
    });

    const candleSeries = chart.addSeries(CandlestickSeries, {
      upColor: '#22C58B',
      downColor: '#EF5350',
      borderVisible: false,
      wickUpColor: '#22C58B',
      wickDownColor: '#EF5350',
    });

    const markersPlugin = createSeriesMarkers(candleSeries, []);

    const volumeSeries = chart.addSeries(HistogramSeries, {
      priceFormat: { type: 'volume' },
      priceScaleId: 'volume',
    });

    volumeSeries.priceScale().applyOptions({
      scaleMargins: { top: 0.8, bottom: 0 },
    });
    candleSeries.priceScale().applyOptions({
      scaleMargins: { top: 0.08, bottom: 0.22 },
    });

    chartRef.current = chart;
    candleSeriesRef.current = candleSeries;
    volumeSeriesRef.current = volumeSeries;
    markersPluginRef.current = markersPlugin;

    const handleCrosshairMove = (param: { time?: Time }) => {
      if (typeof param.time === 'number') {
        const hovered = rawBarsMapRef.current.get(param.time);
        if (hovered) {
          writeOhlcvLegend(hovered);
          return;
        }
      }
      writeOhlcvLegend(lastBarRef.current);
    };

    chart.subscribeCrosshairMove(handleCrosshairMove);

    const observer = new ResizeObserver((entries) => {
      const entry = entries[0];
      if (!entry) {
        return;
      }
      const { width, height } = entry.contentRect;
      if (width > 0 && height > 0) {
        chart.resize(Math.floor(width), Math.floor(height));
      }
    });
    observer.observe(container);

    return () => {
      observer.disconnect();
      chart.unsubscribeCrosshairMove(handleCrosshairMove);
      markersPluginRef.current?.detach();
      markersPluginRef.current = null;
      chart.remove();
      chartRef.current = null;
      candleSeriesRef.current = null;
      volumeSeriesRef.current = null;
      lastBarRef.current = null;
      last1mInBucketRef.current = null;
      isReadyRef.current = false;
    };
  }, [writeOhlcvLegend]);

  // Update localization and timezone formatters without mutating data timestamps
  useEffect(() => {
    const chart = chartRef.current;
    if (!chart) {
      return;
    }
    const bcp47 = normalizeLocale(i18n.language);
    chart.applyOptions({
      localization: {
        locale: bcp47,
        timeFormatter: (time: Time) =>
          typeof time === 'number'
            ? formatTimestamp(time, bcp47, timezoneMode)
            : String(time),
      },
      timeScale: {
        timeVisible: interval !== '1d',
        secondsVisible: false,
        tickMarkFormatter: (time: Time, tickMarkType: TickMarkType, loc: string) =>
          formatTickMark(time, tickMarkType, normalizeLocale(loc || bcp47), timezoneMode),
      },
    });
    writeOhlcvLegend(lastBarRef.current);
  }, [i18n.language, timezoneMode, interval, writeOhlcvLegend]);

  // Register imperative live tick handler (zero React state updates)
  useEffect(() => {
    liveTickHandlerRef.current = (msg: WsCandleMessage) => {
      if (!isReadyRef.current) {
        return;
      }
      if (msg.symbol.toUpperCase() !== activeSymbolRef.current.toUpperCase()) {
        return;
      }

      const candleSeries = candleSeriesRef.current;
      const volumeSeries = volumeSeriesRef.current;
      if (!candleSeries || !volumeSeries) {
        return;
      }

      const currentInterval = activeIntervalRef.current;
      const merged = mergeLiveCandleIntoInterval(
        lastBarRef.current,
        msg.candle,
        currentInterval,
        last1mInBucketRef.current,
      );

      if (!merged) {
        return;
      }

      const isNewBar = !rawBarsMapRef.current.has(merged.time);
      lastBarRef.current = merged;
      last1mInBucketRef.current = { ...msg.candle };
      rawBarsMapRef.current.set(merged.time, merged);
      setIsEmpty(false);

      const openNum = Number(merged.open);
      const highNum = Number(merged.high);
      const lowNum = Number(merged.low);
      const closeNum = Number(merged.close);
      const volNum = Number(merged.volume);

      candleSeries.update({
        time: merged.time as UTCTimestamp,
        open: openNum,
        high: highNum,
        low: lowNum,
        close: closeNum,
      });

      volumeSeries.update({
        time: merged.time as UTCTimestamp,
        value: volNum,
        color:
          closeNum >= openNum ? 'rgba(34, 197, 139, 0.28)' : 'rgba(239, 83, 80, 0.28)',
      });

      if (
        isNewBar &&
        (anomaliesRef.current.length > 0 || insiderTransactionsRef.current.length > 0)
      ) {
        syncMarkers();
      }

      writeOhlcvLegend(merged);
    };

    return () => {
      liveTickHandlerRef.current = null;
    };
  }, [liveTickHandlerRef, syncMarkers, writeOhlcvLegend]);

  // Race-safe REST historical backfill on symbol / interval change
  useEffect(() => {
    isReadyRef.current = false;
    lastBarRef.current = null;
    last1mInBucketRef.current = null;
    rawBarsMapRef.current.clear();
    candleSeriesRef.current?.setData([]);
    volumeSeriesRef.current?.setData([]);
    markersPluginRef.current?.setMarkers([]);
    writeOhlcvLegend(null);

    const controller = new AbortController();
    setLoading(true);
    setErrorInfo(null);
    setIsEmpty(false);

    fetchCandles(symbol, interval, 500, controller.signal)
      .then((res) => {
        if (controller.signal.aborted) {
          return;
        }

        const deduped = new Map<number, ChartCandle>();
        for (const bar of res.candles) {
          deduped.set(bar.time, bar);
        }
        const sorted = Array.from(deduped.values()).sort((a, b) => a.time - b.time);

        const candleData: CandlestickData<UTCTimestamp>[] = [];
        const volumeData: HistogramData<UTCTimestamp>[] = [];

        rawBarsMapRef.current.clear();
        for (const bar of sorted) {
          rawBarsMapRef.current.set(bar.time, bar);
          const openNum = Number(bar.open);
          const highNum = Number(bar.high);
          const lowNum = Number(bar.low);
          const closeNum = Number(bar.close);
          const volNum = Number(bar.volume);

          candleData.push({
            time: bar.time as UTCTimestamp,
            open: openNum,
            high: highNum,
            low: lowNum,
            close: closeNum,
          });
          volumeData.push({
            time: bar.time as UTCTimestamp,
            value: volNum,
            color:
              closeNum >= openNum
                ? 'rgba(34, 197, 139, 0.28)'
                : 'rgba(239, 83, 80, 0.28)',
          });
        }

        candleSeriesRef.current?.setData(candleData);
        volumeSeriesRef.current?.setData(volumeData);

        const latest = sorted.at(-1) ?? null;
        lastBarRef.current = latest;
        last1mInBucketRef.current = null;
        isReadyRef.current = true;

        syncMarkers();
        chartRef.current?.timeScale().fitContent();
        writeOhlcvLegend(latest);
        onLatestBarLoadedRef.current?.(latest);
        setIsEmpty(sorted.length === 0);
        setLoading(false);
      })
      .catch((err: unknown) => {
        if (err instanceof DOMException && err.name === 'AbortError') {
          return;
        }
        if (controller.signal.aborted) {
          return;
        }
        if (err instanceof MarketApiError) {
          setErrorInfo({ code: err.errorCode, meta: err.meta });
        } else {
          setErrorInfo({ code: 'ERR_UNKNOWN', meta: {} });
        }
        isReadyRef.current = true;
        setLoading(false);
      });

    return () => {
      controller.abort();
      isReadyRef.current = false;
    };
  }, [symbol, interval, retryToken, syncMarkers, writeOhlcvLegend]);

  // Sync merged anomaly & insider markers when inputs, symbol, or interval change
  useEffect(() => {
    syncMarkers();
  }, [anomalies, insiderTransactions, symbol, interval, syncMarkers]);

  const translatedError = errorInfo
    ? t(`errors.${errorInfo.code}`, {
        symbol: typeof errorInfo.meta.symbol === 'string' ? errorInfo.meta.symbol : symbol,
        status:
          typeof errorInfo.meta.status === 'number' || typeof errorInfo.meta.status === 'string'
            ? String(errorInfo.meta.status)
            : '',
        defaultValue: t('errors.ERR_UNKNOWN'),
      })
    : null;

  return (
    <section
      aria-label={t('chart.liveAriaLabel', { symbol, interval })}
      className="relative flex min-h-[360px] flex-1 flex-col overflow-hidden bg-canvas"
    >
      {/* OHLCV Legend Bar (updated imperatively via refs) */}
      <div className="pointer-events-none absolute top-2 left-3 z-10 flex flex-wrap items-center gap-3 rounded-xs bg-canvas/85 px-2 py-1 text-[11px] backdrop-blur-xs">
        <span className="num-mono font-semibold text-text-primary">
          {symbol} · {interval}
        </span>
        <span className="inline-flex items-center gap-1 text-text-muted">
          <span>{t('chart.ohlcOpen')}</span>
          <span ref={openValRef} className="num-mono text-text-secondary">
            —
          </span>
        </span>
        <span className="inline-flex items-center gap-1 text-text-muted">
          <span>{t('chart.ohlcHigh')}</span>
          <span ref={highValRef} className="num-mono text-text-secondary">
            —
          </span>
        </span>
        <span className="inline-flex items-center gap-1 text-text-muted">
          <span>{t('chart.ohlcLow')}</span>
          <span ref={lowValRef} className="num-mono text-text-secondary">
            —
          </span>
        </span>
        <span className="inline-flex items-center gap-1 text-text-muted">
          <span>{t('chart.ohlcClose')}</span>
          <span ref={closeValRef} className="num-mono font-semibold text-text-primary">
            —
          </span>
        </span>
        <span className="inline-flex items-center gap-1 text-text-muted">
          <span>{t('chart.volume')}</span>
          <span ref={volValRef} className="num-mono text-text-secondary">
            —
          </span>
        </span>
      </div>

      {feedStatus === 'STALE' && (
        <div className="pointer-events-none absolute top-2 right-16 z-10 rounded-xs border border-dashed border-stale/60 bg-stale-tint px-2 py-1 text-[11px] font-medium text-stale">
          {t('chart.staleWarning')}
        </div>
      )}

      {/* Error Banner */}
      {translatedError && (
        <div
          role="alert"
          className="z-20 mx-3 mt-10 flex items-center justify-between gap-3 rounded-xs border border-down/40 bg-down-tint px-3 py-2 text-xs text-down"
        >
          <span>{translatedError}</span>
          <button
            type="button"
            onClick={() => setRetryToken((prev) => prev + 1)}
            className="btn-terminal shrink-0 rounded-xs border border-down/50 bg-surface px-2.5 py-1 text-xs font-medium text-text-primary hover:bg-surface-hover"
          >
            {t('chart.retry')}
          </button>
        </div>
      )}

      {/* TradingView Chart Mount */}
      <div ref={containerRef} className="h-full w-full flex-1" data-testid="candle-chart-canvas" />

      {/* Non-blocking loading skeleton */}
      {loading && (
        <div
          aria-busy="true"
          className="pointer-events-none absolute inset-x-3 bottom-3 top-11 flex flex-col justify-between rounded-xs border border-border/60 bg-surface/40 p-3"
        >
          <div className="h-3 w-48 rounded-xs bg-surface-hover animate-pulse" />
          <div className="flex items-end gap-2 opacity-60">
            <div className="h-16 w-2 rounded-xs bg-surface-hover animate-pulse" />
            <div className="h-24 w-2 rounded-xs bg-surface-hover animate-pulse" />
            <div className="h-20 w-2 rounded-xs bg-surface-hover animate-pulse" />
            <div className="h-28 w-2 rounded-xs bg-surface-hover animate-pulse" />
            <div className="h-14 w-2 rounded-xs bg-surface-hover animate-pulse" />
          </div>
          <span className="text-xs text-text-muted">{t('chart.loading')}</span>
        </div>
      )}

      {/* Empty state */}
      {!loading && !translatedError && isEmpty && (
        <div className="absolute inset-0 z-10 flex flex-col items-center justify-center gap-2 bg-canvas/80 px-4 text-center">
          <p className="text-sm font-semibold text-text-primary">{t('chart.emptyTitle')}</p>
          <p className="text-xs text-text-secondary">
            {t('chart.emptySubtitle', { symbol, interval })}
          </p>
          <button
            type="button"
            onClick={() => setRetryToken((prev) => prev + 1)}
            className="btn-terminal mt-1 rounded-sm border border-border-strong bg-surface-elevated px-3 py-1.5 text-xs font-medium text-text-primary hover:bg-surface-hover"
          >
            {t('chart.retry')}
          </button>
        </div>
      )}
    </section>
  );
}
