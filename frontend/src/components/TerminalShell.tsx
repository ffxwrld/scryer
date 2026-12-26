import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useAuth } from '../contexts/AuthContext';
import { useAnomalyStream } from '../hooks/useAnomalyStream';
import { useFxRates } from '../hooks/useFxRates';
import { useMarketStream } from '../hooks/useMarketStream';
import { usePortfolios } from '../hooks/usePortfolios';
import { usePortfolioSummary } from '../hooks/usePortfolioSummary';
import { useResearchBrief } from '../hooks/useResearchBrief';
import { useSecRadar } from '../hooks/useSecRadar';
import { fetchCandles, fetchInstruments } from '../lib/marketApi';
import type {
  CandleInterval,
  ChartCandle,
  InstrumentDTO,
  TimezoneMode,
  WsCandleMessage,
} from '../types/market';
import type { ResearchLang } from '../types/research';
import { AuthModal } from './AuthModal';
import { CandleChart } from './CandleChart';
import { DemoPortfolioDock } from './DemoPortfolioDock';
import { type IntelTabId, IntelligencePanel, type WatchlistQuote } from './IntelligencePanel';
import { type ActiveView, LeftRail } from './LeftRail';
import { RiskLabView } from './RiskLabView';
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
  const { i18n } = useTranslation();
  const currentLang: ResearchLang = i18n.language.toLowerCase().startsWith('pl') ? 'pl' : 'en';
  const auth = useAuth();

  const [activeView, setActiveView] = useState<ActiveView>('terminal');
  const [activePortfolioId, setActivePortfolioId] = useState<string | null>(null);
  const [instruments, setInstruments] = useState<InstrumentDTO[]>([]);
  const [loadingInstruments, setLoadingInstruments] = useState<boolean>(true);
  const [activeSymbol, setActiveSymbol] = useState<string>('BTCUSDT');
  const [activeInterval, setActiveInterval] = useState<CandleInterval>('1m');
  const [timezoneMode, setTimezoneMode] = useState<TimezoneMode>('UTC');
  const [intelCollapsed, setIntelCollapsed] = useState<boolean>(() =>
    typeof window !== 'undefined' ? window.innerWidth < 1440 : false,
  );
  const [activeIntelTab, setActiveIntelTab] = useState<IntelTabId>('watchlist');
  const [quotesBySymbol, setQuotesBySymbol] = useState<Record<string, WatchlistQuote>>({});
  const [activeBarChange, setActiveBarChange] = useState<number | null>(null);
  const [loadedLatestPrice, setLoadedLatestPrice] = useState<string | null>(null);
  const [loadedLatestTime, setLoadedLatestTime] = useState<number | null>(null);

  const portfoliosState = usePortfolios();
  const refreshPortfolios = portfoliosState.refresh;
  const currentUserId = auth.user?.id ?? null;
  const prevUserIdRef = useRef<string | null>(currentUserId);

  useEffect(() => {
    const prevUserId = prevUserIdRef.current;
    if (prevUserId !== currentUserId) {
      prevUserIdRef.current = currentUserId;
      if (prevUserId !== null && currentUserId === null) {
        setActivePortfolioId(null);
      }
      refreshPortfolios();
    }
  }, [currentUserId, refreshPortfolios]);

  const resolvedPortfolioId = useMemo(() => {
    if (activePortfolioId) {
      return activePortfolioId;
    }
    const demo = portfoliosState.portfolios.find((p) => p.is_demo);
    return demo?.id ?? portfoliosState.portfolios[0]?.id ?? null;
  }, [activePortfolioId, portfoliosState.portfolios]);

  const portfolioSummary = usePortfolioSummary(resolvedPortfolioId);
  const fxRates = useFxRates();
  const anomalyStream = useAnomalyStream();
  const { markAllRead: markAnomaliesRead } = anomalyStream;
  const secRadar = useSecRadar();
  const researchBrief = useResearchBrief(activeSymbol, currentLang);

  const activeSymbolAnomalies = useMemo(() => {
    const target = activeSymbol.trim().toUpperCase();
    return anomalyStream.anomalies.filter(
      (item) => item.symbol.trim().toUpperCase() === target,
    );
  }, [anomalyStream.anomalies, activeSymbol]);

  const activeSymbolSecTransactions = useMemo(() => {
    const target = activeSymbol.trim().toUpperCase();
    return secRadar.transactions.filter(
      (tx) => tx.symbol.trim().toUpperCase() === target,
    );
  }, [secRadar.transactions, activeSymbol]);

  useEffect(() => {
    if (!intelCollapsed && activeIntelTab === 'anomalies' && anomalyStream.unreadCount > 0) {
      markAnomaliesRead();
    }
  }, [intelCollapsed, activeIntelTab, anomalyStream.unreadCount, markAnomaliesRead]);

  const chartTickHandlerRef = useRef<((msg: WsCandleMessage) => void) | null>(null);
  const lastUiQuoteFlushRef = useRef<number>(0);

  // Load instruments and initial 1m snapshot (with 1d fallback for daily-only equities) for watchlist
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
            let snap = await fetchCandles(inst.symbol, '1m', 1, controller.signal);
            let latest = snap.candles.at(-1) ?? null;
            if (!latest && !controller.signal.aborted) {
              snap = await fetchCandles(inst.symbol, '1d', 1, controller.signal);
              latest = snap.candles.at(-1) ?? null;
            }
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

  const handleSelectSymbol = useCallback(
    (symbol: string) => {
      if (symbol === activeSymbol) {
        return;
      }
      setActiveSymbol(symbol);
      setLoadedLatestPrice(null);
      setLoadedLatestTime(null);
      setActiveBarChange(null);
    },
    [activeSymbol],
  );

  const handleToggleTimezone = useCallback(() => {
    setTimezoneMode((prev) => (prev === 'UTC' ? 'LOCAL' : 'UTC'));
  }, []);

  const handleSelectIntelTab = useCallback(
    (tab: IntelTabId) => {
      setActiveIntelTab(tab);
      if (tab === 'anomalies') {
        markAnomaliesRead();
      }
    },
    [markAnomaliesRead],
  );

  const handleOpenAnomalies = useCallback(() => {
    setActiveView('terminal');
    setIntelCollapsed(false);
    setActiveIntelTab('anomalies');
    markAnomaliesRead();
  }, [markAnomaliesRead]);

  const handleOpenSecRadar = useCallback(() => {
    setActiveView('terminal');
    setIntelCollapsed(false);
    setActiveIntelTab('sec');
  }, []);

  const handleOpenResearch = useCallback(() => {
    setActiveView('terminal');
    setIntelCollapsed(false);
    setActiveIntelTab('ai');
  }, []);

  const handleToggleIntel = useCallback(() => {
    setIntelCollapsed((prev) => {
      const next = !prev;
      if (!next && activeIntelTab === 'anomalies') {
        markAnomaliesRead();
      }
      return next;
    });
  }, [activeIntelTab, markAnomaliesRead]);

  const effectivePrice = useMemo(
    () => streamState.lastPrice ?? loadedLatestPrice,
    [streamState.lastPrice, loadedLatestPrice],
  );

  const effectiveTickTime = useMemo(
    () => streamState.lastTickTime ?? loadedLatestTime,
    [streamState.lastTickTime, loadedLatestTime],
  );

  const handlePortfolioImported = useCallback(
    (newPortfolioId: string) => {
      setActivePortfolioId(newPortfolioId);
      portfoliosState.refresh();
    },
    [portfoliosState],
  );

  const handlePortfolioDeleted = useCallback(
    (deletedPortfolioId: string) => {
      setActivePortfolioId((prev) => (prev === deletedPortfolioId ? null : prev));
      portfoliosState.refresh();
    },
    [portfoliosState],
  );

  const handleLogout = useCallback(async () => {
    setActivePortfolioId(null);
    await auth.logout();
  }, [auth]);

  return (
    <div className="scryer-shell" data-intel-collapsed={intelCollapsed ? 'true' : 'false'}>
      <LeftRail
        activeView={activeView}
        anomaliesActive={activeView === 'terminal' && !intelCollapsed && activeIntelTab === 'anomalies'}
        unreadAnomaliesCount={anomalyStream.unreadCount}
        secActive={activeView === 'terminal' && !intelCollapsed && activeIntelTab === 'sec'}
        secClustersCount={secRadar.clusters.length}
        researchActive={activeView === 'terminal' && !intelCollapsed && activeIntelTab === 'ai'}
        onSelectView={setActiveView}
        onOpenAnomalies={handleOpenAnomalies}
        onOpenSecRadar={handleOpenSecRadar}
        onOpenResearch={handleOpenResearch}
      />

      <TopBar
        instruments={instruments}
        activeSymbol={activeSymbol}
        activeInterval={activeInterval}
        livePrice={effectivePrice}
        barChangePercent={activeBarChange}
        feedStatus={streamState.feedStatus}
        intelCollapsed={intelCollapsed}
        user={auth.user}
        onSelectSymbol={handleSelectSymbol}
        onSelectInterval={setActiveInterval}
        onToggleIntel={handleToggleIntel}
        onOpenAuthModal={() => auth.openAuthModal('login')}
        onLogout={() => {
          void handleLogout();
        }}
      />

      <main className="scryer-main flex flex-col overflow-hidden bg-canvas">
        {activeView === 'terminal' ? (
          <>
            <CandleChart
              symbol={activeSymbol}
              interval={activeInterval}
              timezoneMode={timezoneMode}
              feedStatus={streamState.feedStatus}
              liveTickHandlerRef={chartTickHandlerRef}
              onLatestBarLoaded={handleLatestBarLoaded}
              anomalies={activeSymbolAnomalies}
              insiderTransactions={activeSymbolSecTransactions}
            />

            <DemoPortfolioDock
              summary={portfolioSummary.data}
              loading={portfolioSummary.loading}
              error={portfolioSummary.error}
              activeSymbol={activeSymbol}
              timezoneMode={timezoneMode}
              onSelectSymbol={handleSelectSymbol}
              onRetry={portfolioSummary.refresh}
            />
          </>
        ) : (
          <RiskLabView
            portfolios={portfoliosState.portfolios}
            portfoliosLoading={portfoliosState.loading}
            portfoliosError={portfoliosState.error}
            activePortfolioId={resolvedPortfolioId}
            summary={portfolioSummary.data}
            timezoneMode={timezoneMode}
            onSelectPortfolio={setActivePortfolioId}
            onRefreshPortfolios={portfoliosState.refresh}
            onPortfolioImported={handlePortfolioImported}
            onPortfolioDeleted={handlePortfolioDeleted}
          />
        )}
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
        fxData={fxRates.data}
        fxLoading={fxRates.loading}
        fxError={fxRates.error}
        anomalies={anomalyStream.anomalies}
        anomaliesLoading={anomalyStream.loading}
        anomaliesError={anomalyStream.error}
        anomaliesWsConnected={anomalyStream.wsConnected}
        unreadAnomaliesCount={anomalyStream.unreadCount}
        secClusters={secRadar.clusters}
        secTransactions={secRadar.transactions}
        secWindowDays={secRadar.windowDays}
        secMinInsiders={secRadar.minInsiders}
        secMinTotalValueUsd={secRadar.minTotalValueUsd}
        secLoading={secRadar.loading}
        secError={secRadar.error}
        researchBrief={researchBrief.brief}
        researchLoading={researchBrief.loading}
        researchGenerating={researchBrief.generating}
        researchError={researchBrief.error}
        activeTab={activeIntelTab}
        timezoneMode={timezoneMode}
        onSelectTab={handleSelectIntelTab}
        onSelectSymbol={handleSelectSymbol}
        onCloseDrawer={() => setIntelCollapsed(true)}
        onRetryFx={fxRates.refresh}
        onRetryAnomalies={anomalyStream.refresh}
        onRetrySec={secRadar.refresh}
        onGenerateResearchBrief={researchBrief.generate}
        onRetryResearchBrief={researchBrief.refresh}
      />

      <SystemStatusBar
        feedStatus={streamState.feedStatus}
        lastTickTime={effectiveTickTime}
        timezoneMode={timezoneMode}
        onToggleTimezone={handleToggleTimezone}
      />

      <AuthModal
        open={auth.authModalOpen}
        initialTab={auth.authModalInitialTab}
        onClose={auth.closeAuthModal}
      />
    </div>
  );
}
