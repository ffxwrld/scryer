import { useState } from 'react';
import { X } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import type { ApiErrorState } from '../hooks/usePortfolioSummary';
import { formatPercent, formatPrice } from '../lib/formatters';
import type { FeedStatus, InstrumentDTO, TimezoneMode } from '../types/market';
import type { FxLatestResponse } from '../types/portfolio';
import { FxRatesTab } from './FxRatesTab';

export interface WatchlistQuote {
  price: string | null;
  changePercent: number | null;
  status: FeedStatus;
}

export interface IntelligencePanelProps {
  instruments: readonly InstrumentDTO[];
  loadingInstruments: boolean;
  activeSymbol: string;
  quotesBySymbol: Record<string, WatchlistQuote>;
  fxData?: FxLatestResponse | null;
  fxLoading?: boolean;
  fxError?: ApiErrorState | null;
  timezoneMode?: TimezoneMode;
  onSelectSymbol: (symbol: string) => void;
  onCloseDrawer: () => void;
  onRetryFx?: () => void;
}

interface IntelTab {
  id: 'watchlist' | 'fx' | 'sec' | 'ai';
  labelKey: string;
  enabled: boolean;
}

const INTEL_TABS: readonly IntelTab[] = [
  { id: 'watchlist', labelKey: 'intel.tabs.watchlist', enabled: true },
  { id: 'fx', labelKey: 'intel.tabs.fx', enabled: true },
  { id: 'sec', labelKey: 'intel.tabs.sec', enabled: false },
  { id: 'ai', labelKey: 'intel.tabs.ai', enabled: false },
];

export function IntelligencePanel({
  instruments,
  loadingInstruments,
  activeSymbol,
  quotesBySymbol,
  fxData = null,
  fxLoading = false,
  fxError = null,
  timezoneMode = 'UTC',
  onSelectSymbol,
  onCloseDrawer,
  onRetryFx = () => {},
}: IntelligencePanelProps) {
  const { t, i18n } = useTranslation();
  const [activeTab, setActiveTab] = useState<'watchlist' | 'fx'>('watchlist');

  const statusStyles: Record<FeedStatus, string> = {
    LIVE: 'border-up/35 bg-up-tint text-up',
    RECONNECTING: 'border-stale/45 bg-stale-tint text-stale',
    STALE: 'border-dashed border-stale/60 bg-stale-tint text-stale',
  };

  return (
    <aside
      aria-label={t('intel.title')}
      className="scryer-intel flex flex-col overflow-hidden border-l border-border bg-surface"
    >
      <div className="flex h-9 shrink-0 items-center justify-between border-b border-border bg-surface-elevated px-3">
        <h2 className="text-[13px] font-semibold leading-[1.25] text-text-primary">
          {t('intel.title')}
        </h2>
        <button
          type="button"
          onClick={onCloseDrawer}
          aria-label={t('intel.closeDrawer')}
          title={t('intel.closeDrawer')}
          className="btn-terminal hover-surface flex h-6 w-6 items-center justify-center rounded-xs text-text-secondary min-[1440px]:hidden"
        >
          <X size={14} strokeWidth={1.75} aria-hidden="true" />
        </button>
      </div>

      <div
        role="tablist"
        aria-label={t('intel.title')}
        className="flex h-9 shrink-0 items-center gap-1 border-b border-border px-2"
      >
        {INTEL_TABS.map((tab) => {
          const label = t(tab.labelKey);
          const isSelected = tab.enabled && activeTab === tab.id;
          return (
            <button
              key={tab.id}
              type="button"
              role="tab"
              data-testid={`intel-tab-${tab.id}`}
              aria-selected={isSelected}
              disabled={!tab.enabled}
              onClick={() => {
                if (tab.id === 'watchlist' || tab.id === 'fx') {
                  setActiveTab(tab.id);
                }
              }}
              title={tab.enabled ? label : t('intel.tabDisabledTooltip', { label })}
              className={
                !tab.enabled
                  ? 'cursor-not-allowed px-2.5 py-1.5 text-xs font-medium text-text-disabled'
                  : isSelected
                    ? 'border-b-2 border-accent bg-surface-selected px-2.5 py-1.5 text-xs font-semibold text-text-primary'
                    : 'hover-surface px-2.5 py-1.5 text-xs font-medium text-text-secondary'
              }
            >
              {label}
            </button>
          );
        })}
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto">
        {activeTab === 'fx' ? (
          <FxRatesTab
            data={fxData}
            loading={fxLoading}
            error={fxError}
            timezoneMode={timezoneMode}
            onRetry={onRetryFx}
          />
        ) : loadingInstruments ? (
          <div className="space-y-1 p-3" aria-busy="true" aria-label={t('intel.watchlist.loading')}>
            <div className="h-9 rounded-xs bg-surface-hover animate-pulse" />
            <div className="h-9 rounded-xs bg-surface-hover animate-pulse" />
          </div>
        ) : instruments.length === 0 ? (
          <div className="px-3 py-6 text-center text-xs text-text-muted">
            {t('intel.watchlist.empty')}
          </div>
        ) : (
          <table className="w-full border-collapse">
            <thead className="sticky top-0 bg-surface-elevated">
              <tr className="h-8 border-b border-border text-[11px] font-medium uppercase tracking-[0.06em] text-text-secondary">
                <th className="px-3 text-left font-medium">{t('intel.watchlist.headerSymbol')}</th>
                <th className="px-2 text-right font-medium">{t('intel.watchlist.headerPrice')}</th>
                <th className="px-2 text-right font-medium">{t('intel.watchlist.headerChange')}</th>
                <th className="px-3 text-right font-medium">{t('intel.watchlist.headerStatus')}</th>
              </tr>
            </thead>
            <tbody>
              {instruments.map((inst) => {
                const isSelected = inst.symbol === activeSymbol;
                const quote = quotesBySymbol[inst.symbol];
                const status: FeedStatus = quote?.status ?? 'STALE';
                const priceDisplay = quote?.price
                  ? formatPrice(quote.price, i18n.language)
                  : '—';
                const changeVal = quote?.changePercent ?? null;
                const changeDisplay =
                  changeVal !== null ? formatPercent(changeVal, i18n.language) : '—';
                const changeColor =
                  changeVal === null
                    ? 'text-text-muted'
                    : changeVal >= 0
                      ? 'text-up'
                      : 'text-down';
                const sourceLabel =
                  inst.asset_class === 'equity'
                    ? t('intel.watchlist.sources.equity')
                    : inst.asset_class === 'fx'
                      ? t('intel.watchlist.sources.fx')
                      : t('intel.watchlist.sources.crypto');

                return (
                  <tr
                    key={inst.symbol}
                    onClick={() => onSelectSymbol(inst.symbol)}
                    data-testid={`watchlist-row-${inst.symbol}`}
                    className={`h-9 cursor-pointer border-b border-border text-xs ${
                      isSelected
                        ? 'bg-surface-selected shadow-[inset_2px_0_0_var(--color-accent)]'
                        : 'hover-surface'
                    } ${status === 'STALE' ? 'text-stale-text' : ''}`}
                  >
                    <td className="px-3 text-left">
                      <div className="flex flex-col leading-tight">
                        <span className="num-mono font-semibold text-text-primary">
                          {inst.symbol}
                        </span>
                        <span className="text-[10px] text-text-muted">{sourceLabel}</span>
                      </div>
                    </td>
                    <td className="num-mono px-2 text-right font-medium text-text-primary">
                      {priceDisplay}
                    </td>
                    <td className={`num-mono px-2 text-right font-medium ${changeColor}`}>
                      {changeDisplay}
                    </td>
                    <td className="px-3 text-right">
                      <span
                        className={`inline-flex items-center rounded-xs border px-1.5 py-0.5 num-mono text-[10px] font-semibold ${statusStyles[status]}`}
                      >
                        {t(`status.feed.${status}`)}
                      </span>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </div>
    </aside>
  );
}
