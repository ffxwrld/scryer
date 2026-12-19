import { useTranslation } from 'react-i18next';
import type { ApiErrorState } from '../hooks/usePortfolioSummary';
import {
  formatCurrencyAmount,
  formatPercent,
  formatPrice,
  formatQuantity,
  formatSignedCurrency,
  formatTimestamp,
  signOfDecimalString,
} from '../lib/formatters';
import type { TimezoneMode } from '../types/market';
import type { PortfolioSummaryResponse } from '../types/portfolio';

export interface DemoPortfolioDockProps {
  summary: PortfolioSummaryResponse | null;
  loading: boolean;
  error: ApiErrorState | null;
  activeSymbol: string;
  timezoneMode: TimezoneMode;
  onSelectSymbol: (symbol: string) => void;
  onRetry: () => void;
}

function getSignedColorClass(value: string): string {
  const sign = signOfDecimalString(value);
  if (sign === -1) return 'text-down';
  if (sign === 1) return 'text-up';
  return 'text-text-secondary';
}

function formatErrorMessage(
  error: ApiErrorState,
  t: (key: string, options?: Record<string, unknown>) => string,
): string {
  const pair = typeof error.meta.pair === 'string' ? error.meta.pair : '—';
  const symbols = Array.isArray(error.meta.symbols)
    ? error.meta.symbols.filter((item): item is string => typeof item === 'string').join(', ')
    : typeof error.meta.symbol === 'string'
      ? error.meta.symbol
      : '—';
  const status =
    typeof error.meta.status === 'number' || typeof error.meta.status === 'string'
      ? String(error.meta.status)
      : '';

  return t(`errors.${error.code}`, {
    pair,
    symbols: symbols || '—',
    symbol: symbols || '—',
    status,
    defaultValue: t('errors.ERR_UNKNOWN'),
  });
}

export function DemoPortfolioDock({
  summary,
  loading,
  error,
  activeSymbol,
  timezoneMode,
  onSelectSymbol,
  onRetry,
}: DemoPortfolioDockProps) {
  const { t, i18n } = useTranslation();
  const baseCurrency = summary?.base_currency ?? 'PLN';
  const lang = i18n.language;
  const maxDrawdown = summary?.max_drawdown_pct ?? null;
  const annVolatility = summary?.annualized_volatility_pct ?? null;

  const translatedError = error ? formatErrorMessage(error, t) : null;

  return (
    <section
      aria-label={t('portfolio.dockAriaLabel')}
      data-testid="demo-portfolio-dock"
      className="flex h-[38%] min-h-[220px] max-h-[42%] shrink-0 flex-col overflow-hidden border-t border-border bg-surface"
    >
      {/* Dock Header */}
      <div className="flex h-9 shrink-0 items-center justify-between gap-2 border-b border-border bg-surface-elevated px-3">
        <div className="flex min-w-0 items-center gap-2">
          <h2 className="truncate text-[13px] font-semibold leading-[1.25] text-text-primary">
            {summary?.name ?? t('portfolio.title')}
          </h2>
          <span className="num-mono shrink-0 rounded-xs border border-border bg-canvas px-1.5 py-0.5 text-[10px] font-medium uppercase tracking-[0.06em] text-text-secondary">
            {t('portfolio.baseBadge', { currency: baseCurrency })}
          </span>
          {summary?.has_stale_prices && (
            <span
              data-testid="portfolio-stale-badge"
              title={t('portfolio.staleBanner')}
              className="num-mono shrink-0 rounded-xs border border-dashed border-stale/60 bg-stale-tint px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-[0.04em] text-stale"
            >
              {t('portfolio.staleBadge')}
            </span>
          )}
        </div>

        {summary && (
          <div className="flex shrink-0 items-center gap-1.5 text-[11px] text-text-muted">
            <span className="hidden sm:inline">{t('portfolio.asOfLabel')}</span>
            <span className="num-mono text-text-secondary" data-testid="portfolio-as-of">
              {formatTimestamp(summary.as_of, lang, timezoneMode)}
            </span>
          </div>
        )}
      </div>

      {/* Inline Error Banner */}
      {translatedError && (
        <div
          role="alert"
          data-testid="portfolio-error-banner"
          className="mx-3 mt-2 flex shrink-0 items-center justify-between gap-3 rounded-xs border border-down/40 bg-down-tint px-3 py-1.5 text-xs text-down"
        >
          <span className="truncate">{translatedError}</span>
          <button
            type="button"
            data-testid="portfolio-retry-btn"
            onClick={onRetry}
            className="btn-terminal shrink-0 rounded-xs border border-down/50 bg-surface px-2.5 py-1 text-xs font-medium text-text-primary hover:bg-surface-hover"
          >
            {t('portfolio.retry')}
          </button>
        </div>
      )}

      {/* Loading Skeleton (No Central Spinner) */}
      {loading && !summary && (
        <div
          aria-busy="true"
          aria-label={t('portfolio.loading')}
          data-testid="portfolio-loading-skeleton"
          className="flex min-h-0 flex-1 flex-col gap-2 p-3"
        >
          <div className="grid grid-cols-5 gap-2">
            <div className="h-10 rounded-xs bg-surface-hover animate-pulse" />
            <div className="h-10 rounded-xs bg-surface-hover animate-pulse" />
            <div className="h-10 rounded-xs bg-surface-hover animate-pulse" />
            <div className="h-10 rounded-xs bg-surface-hover animate-pulse" />
            <div className="h-10 rounded-xs bg-surface-hover animate-pulse" />
          </div>
          <div className="space-y-1">
            <div className="h-8 rounded-xs bg-surface-hover animate-pulse" />
            <div className="h-8 rounded-xs bg-surface-hover animate-pulse" />
            <div className="h-8 rounded-xs bg-surface-hover animate-pulse" />
          </div>
        </div>
      )}

      {/* Loaded KPI Strip + Positions Table */}
      {summary && (
        <>
          {/* 5-KPI Strip in 1 Row */}
          <div
            data-testid="portfolio-kpi-strip"
            className="grid shrink-0 grid-cols-2 divide-x divide-y divide-border border-b border-border bg-canvas/40 sm:grid-cols-5 sm:divide-y-0"
          >
            <div className="px-3 py-1.5">
              <div className="text-[11px] font-medium uppercase tracking-[0.06em] text-text-secondary">
                {t('portfolio.kpi.totalValue')}
              </div>
              <div className="mt-0.5 flex items-baseline gap-1">
                <span
                  data-testid="kpi-total-value"
                  className="num-mono text-[15px] font-semibold leading-[1.2] text-text-primary lg:text-[17px]"
                >
                  {formatCurrencyAmount(summary.total_value_base, '', lang)}
                </span>
                <span className="num-mono text-[11px] text-text-muted">{baseCurrency}</span>
              </div>
            </div>

            <div className="px-3 py-1.5">
              <div className="text-[11px] font-medium uppercase tracking-[0.06em] text-text-secondary">
                {t('portfolio.kpi.totalPnl')}
              </div>
              <div className="mt-0.5 flex flex-wrap items-baseline gap-1.5">
                <span
                  data-testid="kpi-total-pnl"
                  className={`num-mono text-[15px] font-semibold leading-[1.2] lg:text-[17px] ${getSignedColorClass(summary.total_pnl_base)}`}
                >
                  {formatSignedCurrency(summary.total_pnl_base, '', lang)}
                </span>
                <span className="num-mono text-[11px] text-text-muted">{baseCurrency}</span>
                <span
                  className={`num-mono text-[11px] font-medium ${getSignedColorClass(summary.total_pnl_pct)}`}
                >
                  {formatPercent(summary.total_pnl_pct, lang)}
                </span>
              </div>
            </div>

            <div className="px-3 py-1.5">
              <div className="text-[11px] font-medium uppercase tracking-[0.06em] text-text-secondary">
                {t('portfolio.kpi.fxImpact')}
              </div>
              <div className="mt-0.5 flex items-baseline gap-1">
                <span
                  data-testid="kpi-fx-impact"
                  className="num-mono text-[15px] font-semibold leading-[1.2] text-fx lg:text-[17px]"
                >
                  {formatSignedCurrency(summary.fx_impact_base, '', lang)}
                </span>
                <span className="num-mono text-[11px] text-text-muted">{baseCurrency}</span>
              </div>
            </div>

            <div className="px-3 py-1.5">
              <div className="text-[11px] font-medium uppercase tracking-[0.06em] text-text-secondary">
                {t('portfolio.kpi.maxDrawdown')}
              </div>
              <div className="mt-0.5">
                <span
                  data-testid="kpi-max-drawdown"
                  className={`num-mono text-[15px] font-semibold leading-[1.2] lg:text-[17px] ${
                    maxDrawdown !== null ? getSignedColorClass(maxDrawdown) : 'text-text-muted'
                  }`}
                >
                  {maxDrawdown !== null ? formatPercent(maxDrawdown, lang) : '—'}
                </span>
              </div>
            </div>

            <div className="px-3 py-1.5">
              <div className="text-[11px] font-medium uppercase tracking-[0.06em] text-text-secondary">
                {t('portfolio.kpi.annualizedVolatility')}
              </div>
              <div className="mt-0.5">
                <span
                  data-testid="kpi-volatility"
                  className={`num-mono text-[15px] font-semibold leading-[1.2] lg:text-[17px] ${
                    annVolatility !== null ? 'text-text-primary' : 'text-text-muted'
                  }`}
                >
                  {annVolatility !== null ? `${formatPrice(annVolatility, lang, 2)}%` : '—'}
                </span>
              </div>
            </div>
          </div>

          {/* Empty State or Dense Scrollable Positions Table */}
          {summary.positions.length === 0 ? (
            <div
              data-testid="portfolio-empty-state"
              className="flex min-h-0 flex-1 flex-col items-center justify-center gap-1 px-4 py-4 text-center"
            >
              <p className="text-xs font-semibold text-text-primary">{t('portfolio.emptyTitle')}</p>
              <p className="text-xs text-text-secondary">{t('portfolio.emptySubtitle')}</p>
            </div>
          ) : (
            <div className="min-h-0 flex-1 overflow-auto">
              <table className="w-full min-w-[780px] border-collapse">
                <thead className="sticky top-0 z-10 bg-surface-elevated">
                  <tr className="h-8 border-b border-border text-[11px] font-medium uppercase tracking-[0.06em] text-text-secondary">
                    <th className="px-3 text-left font-medium">{t('portfolio.columns.symbol')}</th>
                    <th className="px-2 text-right font-medium">{t('portfolio.columns.qty')}</th>
                    <th className="px-2 text-right font-medium">
                      {t('portfolio.columns.avgEntry')}
                    </th>
                    <th className="px-2 text-right font-medium">
                      {t('portfolio.columns.currentPrice')}
                    </th>
                    <th className="px-2 text-right font-medium">
                      {t('portfolio.columns.marketValue', { currency: baseCurrency })}
                    </th>
                    <th className="px-2 text-right font-medium">{t('portfolio.columns.weight')}</th>
                    <th className="px-2 text-right font-medium">
                      {t('portfolio.columns.assetPnl')}
                    </th>
                    <th className="px-2 text-right font-medium">
                      {t('portfolio.columns.fxImpact')}
                    </th>
                    <th className="px-3 text-right font-medium">
                      {t('portfolio.columns.totalPnl')}
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {summary.positions.map((pos) => {
                    const isSelected = pos.symbol === activeSymbol;
                    const isStale = pos.price_is_stale;

                    return (
                      <tr
                        key={pos.symbol}
                        tabIndex={0}
                        data-testid={`portfolio-row-${pos.symbol}`}
                        aria-selected={isSelected}
                        onClick={() => onSelectSymbol(pos.symbol)}
                        onKeyDown={(event) => {
                          if (event.key === 'Enter' || event.key === ' ') {
                            event.preventDefault();
                            onSelectSymbol(pos.symbol);
                          }
                        }}
                        className={`h-8 cursor-pointer border-b text-xs ${
                          isStale ? 'border-dashed border-stale/60' : 'border-border'
                        } ${
                          isSelected
                            ? 'bg-surface-selected shadow-[inset_2px_0_0_var(--color-accent)]'
                            : 'hover-surface'
                        }`}
                      >
                        <td className="px-3 text-left">
                          <div className="flex items-center gap-1.5">
                            <span className="num-mono font-semibold text-text-primary">
                              {pos.symbol}
                            </span>
                            <span className="num-mono text-[10px] text-text-muted">
                              {t(`portfolio.assetClass.${pos.asset_class}`)} · {pos.currency}
                            </span>
                            {isStale && (
                              <span
                                data-testid={`portfolio-row-stale-${pos.symbol}`}
                                className="num-mono rounded-xs border border-dashed border-stale/60 bg-stale-tint px-1 py-0.25 text-[10px] font-semibold text-stale"
                              >
                                {t('portfolio.staleBadge')}
                              </span>
                            )}
                          </div>
                        </td>
                        <td className="num-mono px-2 text-right text-text-secondary">
                          {formatQuantity(pos.quantity, lang)}
                        </td>
                        <td className="num-mono px-2 text-right text-text-secondary">
                          {formatPrice(pos.avg_entry_price, lang)}{' '}
                          <span className="text-[10px] text-text-muted">{pos.currency}</span>
                        </td>
                        <td
                          className={`num-mono px-2 text-right font-medium ${
                            isStale ? 'text-stale-text' : 'text-text-primary'
                          }`}
                        >
                          {formatPrice(pos.current_price, lang)}{' '}
                          <span className="text-[10px] text-text-muted">{pos.currency}</span>
                        </td>
                        <td className="num-mono px-2 text-right font-medium text-text-primary">
                          {formatCurrencyAmount(pos.market_value_base, '', lang)}
                        </td>
                        <td className="num-mono px-2 text-right text-text-secondary">
                          {formatPrice(pos.weight_pct, lang, 2)}%
                        </td>
                        <td
                          className={`num-mono px-2 text-right font-medium ${getSignedColorClass(pos.asset_pnl_base)}`}
                        >
                          {formatSignedCurrency(pos.asset_pnl_base, '', lang)}
                        </td>
                        <td className="num-mono px-2 text-right font-medium text-fx">
                          {formatSignedCurrency(pos.fx_impact_base, '', lang)}
                        </td>
                        <td className="num-mono px-3 text-right font-medium">
                          <span className={getSignedColorClass(pos.total_pnl_base)}>
                            {formatSignedCurrency(pos.total_pnl_base, '', lang)}
                          </span>{' '}
                          <span
                            className={`text-[11px] ${getSignedColorClass(pos.total_pnl_pct)}`}
                          >
                            {formatPercent(pos.total_pnl_pct, lang)}
                          </span>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}
    </section>
  );
}
