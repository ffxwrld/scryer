import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMarketStream } from '../hooks/useMarketStream';
import { fetchCandles, fetchInstruments } from '../lib/marketApi';
import type {
  CandleInterval,
  ChartCandle,
  InstrumentDTO,
  TimezoneMode,
  WsCandleMessage,
} from '../types/market';
import { CandleChart } from './CandleChart';
import { IntelligencePanel, type WatchlistQuote } from './IntelligencePanel';
import { LeftRail } from './LeftRail';
import { SystemStatusBar } from './SystemStatusBar';
import { TopBar } from './TopBar';

function computeBarChangePercent(candle: ChartCandle | null): number | null {
  if (!candle) {
    return null;
  }
  const open = Number(candle.open);
  const close = Number(candle.close);
  if (!Number.isFinite(open) || !Number.isFinite(close) || open === 0) {
    return null;
  }
  return ((close - open) / open) * 100;
}

export function TerminalShell() {
  const { t } = useTranslation();

  const [instruments, setInstruments] = useState<InstrumentDTO[]>([]);
  const [loadingInstruments, setLoadingInstruments] = useState<boolean>(true);
  const [activeSymbol, setActiveSymbol] = useState<string>('BTCUSDT');
  const [activeInterval, setActiveInterval] = useState<CandleInterval>('1m');
  const [timezoneMode, setTimezoneMode] = useState<TimezoneMode>('UTC');
  const [intelCollapsed, setIntelCollapsed] = useState<boolean>(() =>
    typeof window !== 'undefined' ? window.innerWidth < 1440 : false,
  );
  const [quotesBySymbol, setQuotesBySymbol] = useState<Record<string, WatchlistQuote>>({});
  const [activeBarChange, setActiveBarChange] = useState<number | null>(null);
  const [loadedLatestPrice, setLoadedLatestPrice] = useState<string | null>(null);
  const [loadedLatestTime, setLoadedLatestTime] = useState<number | null>(null);

  const chartTickHandlerRef = useRef<((msg: WsCandleMessage) => void) | null>(null);
  const lastUiQuoteFlushRef = useRef<number>(0);

  // Load instruments and initial 1m snapshot for watchlist
  useEffect(() => {
    const controller = new AbortController();
    setLoadingInstruments(true);

    fetchInstruments(controller.signal)
      .then((res) => {
        if (controller.signal.aborted) {
          return;
        }
        setInstruments(res.instruments);
        setLoadingInstruments(false);

        const first = res.instruments[0];
        if (first && !res.instruments.some((item) => item.symbol === activeSymbol)) {
          setActiveSymbol(first.symbol);
        }

        // Seed latest candle snapshot for each instrument in watchlist
        void Promise.allSettled(
          res.instruments.map(async (inst) => {
            const snap = await fetchCandles(inst.symbol, '1m', 1, controller.signal);
            const latest = snap.candles.at(-1) ?? null;
            if (controller.signal.aborted || !latest) {
              return;
            }
            setQuotesBySymbol((prev) => ({
              ...prev,
              [inst.symbol]: {
                price: prev[inst.symbol]?.price ?? latest.close,
                changePercent:
                  prev[inst.symbol]?.changePercent ?? computeBarChangePercent(latest),
                status: prev[inst.symbol]?.status ?? 'STALE',
              },
            }));
          }),
        );
      })
      .catch((err: unknown) => {
        if (err instanceof DOMException && err.name === 'AbortError') {
          return;
        }
        if (!controller.signal.aborted) {
          setLoadingInstruments(false);
        }
      });

    return () => {
      controller.abort();
    };
  }, []);

  // Keyboard shortcut ']' toggles Intelligence Panel immediately (0ms)
  useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      if (
        target &&
        (target.tagName === 'INPUT' ||
          target.tagName === 'TEXTAREA' ||
          target.tagName === 'SELECT' ||
          target.isContentEditable)
      ) {
        return;
      }
      if (event.key === ']') {
        setIntelCollapsed((prev) => !prev);
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, []);

  const handleLiveCandle = useCallback((msg: WsCandleMessage) => {
    // 1. Imperatively push into lightweight-charts canvas on the same frame
    chartTickHandlerRef.current?.(msg);

    // 2. Throttle React quote updates for TopBar % / Watchlist row
    const now = Date.now();
    if (now - lastUiQuoteFlushRef.current < 150) {
      return;
    }
    lastUiQuoteFlushRef.current = now;

    const pct = computeBarChangePercent(msg.candle);
    setActiveBarChange(pct);
    setQuotesBySymbol((prev) => ({
      ...prev,
      [msg.symbol]: {
        price: msg.candle.close,
        changePercent: pct,
        status: msg.status,
      },
    }));
  }, []);

  const streamState = useMarketStream({
    symbol: activeSymbol,
    onCandle: handleLiveCandle,
  });

  // Sync stream feed status for active symbol in watchlist
  useEffect(() => {
    setQuotesBySymbol((prev) => {
      const current = prev[activeSymbol];
      if (
        current &&
        current.status === streamState.feedStatus &&
        (streamState.lastPrice === null || current.price === streamState.lastPrice)
      ) {
        return prev;
      }
      return {
        ...prev,
        [activeSymbol]: {
          price: streamState.lastPrice ?? current?.price ?? null,
          changePercent: current?.changePercent ?? null,
          status: streamState.feedStatus,
        },
      };
    });
  }, [activeSymbol, streamState.feedStatus, streamState.lastPrice]);

  const handleLatestBarLoaded = useCallback(
    (latest: ChartCandle | null) => {
      setLoadedLatestPrice(latest?.close ?? null);
      setLoadedLatestTime(latest?.time ?? null);
      const pct = computeBarChangePercent(latest);
      setActiveBarChange(pct);

      if (latest) {
        setQuotesBySymbol((prev) => ({
          ...prev,
          [activeSymbol]: {
            price: prev[activeSymbol]?.price ?? latest.close,
            changePercent: pct,
            status: prev[activeSymbol]?.status ?? 'RECONNECTING',
          },
        }));
      }
    },
    [activeSymbol],
  );

  const handleSelectSymbol = useCallback((symbol: string) => {
    setActiveSymbol(symbol);
    setLoadedLatestPrice(null);
    setLoadedLatestTime(null);
    setActiveBarChange(null);
  }, []);

  const handleToggleTimezone = useCallback(() => {
    setTimezoneMode((prev) => (prev === 'UTC' ? 'LOCAL' : 'UTC'));
  }, []);

  const handleToggleIntel = useCallback(() => {
    setIntelCollapsed((prev) => !prev);
  }, []);

  const effectivePrice = useMemo(
    () => streamState.lastPrice ?? loadedLatestPrice,
    [streamState.lastPrice, loadedLatestPrice],
  );

  const effectiveTickTime = useMemo(
    () => streamState.lastTickTime ?? loadedLatestTime,
    [streamState.lastTickTime, loadedLatestTime],
  );

  return (
    <div className="scryer-shell" data-intel-collapsed={intelCollapsed ? 'true' : 'false'}>
      <LeftRail />

      <TopBar
        instruments={instruments}
        activeSymbol={activeSymbol}
        activeInterval={activeInterval}
        livePrice={effectivePrice}
        barChangePercent={activeBarChange}
        feedStatus={streamState.feedStatus}
        intelCollapsed={intelCollapsed}
        onSelectSymbol={handleSelectSymbol}
        onSelectInterval={setActiveInterval}
        onToggleIntel={handleToggleIntel}
      />

      <main className="scryer-main flex flex-col overflow-hidden bg-canvas">
        <CandleChart
          symbol={activeSymbol}
          interval={activeInterval}
          timezoneMode={timezoneMode}
          feedStatus={streamState.feedStatus}
          liveTickHandlerRef={chartTickHandlerRef}
          onLatestBarLoaded={handleLatestBarLoaded}
        />

        {/* v1.A Architectural Bottom Dock Slot */}
        <section
          aria-label={t('dock.title')}
          className="shrink-0 border-t border-border bg-surface px-3 py-2.5"
        >
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border pb-2">
            <div className="flex items-center gap-2">
              <span className="border-b-2 border-accent pb-1 text-xs font-semibold text-text-primary">
                {t('dock.v1SlotLabel')}
              </span>
              <span className="pb-1 text-xs font-medium text-text-disabled">
                {t('dock.portfolioSlot')}
              </span>
              <span className="hidden pb-1 text-xs font-medium text-text-disabled sm:inline">
                {t('dock.riskSlot')}
              </span>
            </div>
            <span className="num-mono text-[11px] uppercase tracking-[0.06em] text-text-muted">
              {activeSymbol} · {activeInterval}
            </span>
          </div>
          <p className="mt-2 text-xs leading-[1.4] text-text-secondary">
            {t('dock.slotDescription')}
          </p>
        </section>
      </main>

      {!intelCollapsed && (
        <div
          aria-hidden="true"
          onClick={() => setIntelCollapsed(true)}
          className="fixed inset-0 z-20 bg-canvas/60 min-[1440px]:hidden"
        />
      )}

      <IntelligencePanel
        instruments={instruments}
        loadingInstruments={loadingInstruments}
        activeSymbol={activeSymbol}
        quotesBySymbol={quotesBySymbol}
        onSelectSymbol={handleSelectSymbol}
        onCloseDrawer={() => setIntelCollapsed(true)}
      />

      <SystemStatusBar
        feedStatus={streamState.feedStatus}
        lastTickTime={effectiveTickTime}
        timezoneMode={timezoneMode}
        onToggleTimezone={handleToggleTimezone}
      />
    </div>
  );
}
