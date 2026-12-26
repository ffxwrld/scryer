import { ExternalLink, RefreshCw } from 'lucide-react';
import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import type { ApiErrorState } from '../hooks/usePortfolioSummary';
import {
  formatCurrencyAmount,
  formatQuantity,
  formatTimestamp,
  normalizeLocale,
} from '../lib/formatters';
import type { TimezoneMode } from '../types/market';
import type { SecForm4TransactionDTO, SecInsiderClusterDTO } from '../types/sec';

export interface SecRadarTabProps {
  clusters: readonly SecInsiderClusterDTO[];
  transactions: readonly SecForm4TransactionDTO[];
  windowDays?: number;
  minInsiders?: number;
  minTotalValueUsd?: string;
  loading: boolean;
  error: ApiErrorState | null;
  activeSymbol: string;
  timezoneMode: TimezoneMode;
  onSelectSymbol: (symbol: string) => void;
  onRetry: () => void;
}

type CodeFilter = 'ALL' | 'P';
type SymbolFilter = 'ALL' | 'ACTIVE';

export function isValidSecGovUrl(url: string): boolean {
  return typeof url === 'string' && url.startsWith('https://www.sec.gov/');
}

function formatSecError(
  error: ApiErrorState,
  t: (key: string, options?: Record<string, unknown>) => string,
): string {
  const status =
    typeof error.meta.status === 'number' || typeof error.meta.status === 'string'
      ? String(error.meta.status)
      : '';
  return t(`errors.${error.code}`, {
    status,
    defaultValue: t('errors.ERR_UNKNOWN'),
  });
}

function getCodeBadgeStyle(code: string): string {
  const normalized = code.trim().toUpperCase();
  if (normalized === 'P') {
    return 'border-insider/60 bg-insider-tint text-insider';
  }
  if (normalized === 'S') {
    return 'border-down/45 bg-down-tint text-down';
  }
  return 'border-border-strong bg-surface-elevated text-text-secondary';
}

export function SecRadarTab({
  clusters,
  transactions,
  windowDays = 14,
  minInsiders = 2,
  minTotalValueUsd = '50000',
  loading,
  error,
  activeSymbol,
  timezoneMode,
  onSelectSymbol,
  onRetry,
}: SecRadarTabProps) {
  const { t, i18n } = useTranslation();
  const [codeFilter, setCodeFilter] = useState<CodeFilter>('ALL');
  const [symbolFilter, setSymbolFilter] = useState<SymbolFilter>('ALL');

  const lang = i18n.language;
  const bcp47 = normalizeLocale(lang);
  const intFmt = useMemo(() => new Intl.NumberFormat(bcp47), [bcp47]);
  const normalizedActiveSymbol = activeSymbol.trim().toUpperCase();
  const translatedError = error ? formatSecError(error, t) : null;

  const filteredTransactions = useMemo(() => {
    return transactions.filter((tx) => {
      if (
        codeFilter === 'P' &&
        (tx.transaction_code.trim().toUpperCase() !== 'P' || tx.is_derivative)
      ) {
        return false;
      }
      if (
        symbolFilter === 'ACTIVE' &&
        tx.symbol.trim().toUpperCase() !== normalizedActiveSymbol
      ) {
        return false;
      }
      return true;
    });
  }, [transactions, codeFilter, symbolFilter, normalizedActiveSymbol]);

  const hasActiveFilters = codeFilter !== 'ALL' || symbolFilter !== 'ALL';
  const showInitialSkeleton = loading && clusters.length === 0 && transactions.length === 0;
  const showOverallEmpty = !loading && clusters.length === 0 && transactions.length === 0;

  return (
    <div data-testid="sec-radar-tab" className="flex flex-col">
      {/* Header Strip */}
      <div className="flex items-center justify-between gap-2 border-b border-border bg-canvas/40 px-3 py-2 text-[11px]">
        <div className="flex min-w-0 items-center gap-2">
          <span className="h-2 w-2 shrink-0 rounded-full bg-insider" aria-hidden="true" />
          <span className="truncate font-medium uppercase tracking-[0.06em] text-text-secondary">
            {t('sec.title')}
          </span>
        </div>
        <button
          type="button"
          data-testid="sec-refresh-btn"
          onClick={onRetry}
          disabled={loading}
          aria-label={t('sec.refresh')}
          title={t('sec.refresh')}
          className="btn-terminal hover-surface inline-flex shrink-0 items-center gap-1 rounded-xs border border-border bg-canvas px-1.5 py-0.5 text-[10px] font-medium text-text-secondary disabled:cursor-not-allowed disabled:text-text-disabled"
        >
          <RefreshCw
            size={11}
            strokeWidth={1.75}
            aria-hidden="true"
            className={loading ? 'animate-spin motion-reduce:animate-none' : ''}
          />
          <span>{t('sec.refresh')}</span>
        </button>
      </div>

      {/* Inline Error Banner */}
      {translatedError && (
        <div
          role="alert"
          data-testid="sec-error-banner"
          className="mx-3 mt-2 flex items-center justify-between gap-2 rounded-xs border border-down/40 bg-down-tint px-3 py-2 text-xs text-down"
        >
          <span className="truncate">{translatedError}</span>
          <button
            type="button"
            data-testid="sec-retry-btn"
            onClick={onRetry}
            className="btn-terminal shrink-0 rounded-xs border border-down/50 bg-surface px-2.5 py-1 text-xs font-medium text-text-primary hover:bg-surface-hover"
          >
            {t('sec.retry')}
          </button>
        </div>
      )}

      {/* Loading Skeleton */}
      {showInitialSkeleton ? (
        <div
          aria-busy="true"
          aria-label={t('sec.loading')}
          data-testid="sec-loading-skeleton"
          className="space-y-1.5 p-3"
        >
          <div className="h-14 rounded-xs bg-surface-hover animate-pulse" />
          <div className="h-12 rounded-xs bg-surface-hover animate-pulse" />
          <div className="h-12 rounded-xs bg-surface-hover animate-pulse" />
        </div>
      ) : showOverallEmpty ? (
        !translatedError && (
          <div
            data-testid="sec-empty-state"
            className="flex flex-col items-center justify-center gap-1 px-4 py-6 text-center"
          >
            <p className="text-xs font-semibold text-text-primary">{t('sec.emptyTitle')}</p>
            <p className="text-xs text-text-secondary">{t('sec.emptySubtitle')}</p>
          </div>
        )
      ) : (
        <>
          {/* Top Section: Cluster-Buy Signals */}
          <section
            aria-label={t('sec.clustersAriaLabel')}
            className="border-b border-border bg-surface/40 px-3 py-2"
          >
            <div className="mb-1.5 flex items-center justify-between gap-2">
              <span className="text-[11px] font-medium uppercase tracking-[0.06em] text-text-secondary">
                {t('sec.clustersTitle')}
              </span>
              {clusters.length > 0 && (
                <span className="num-mono rounded-xs border border-insider/50 bg-insider-tint px-1.5 py-0.5 text-[10px] font-semibold text-insider">
                  {intFmt.format(clusters.length)}
                </span>
              )}
            </div>

            {clusters.length === 0 ? (
              <p
                data-testid="sec-clusters-empty"
                className="rounded-xs border border-border bg-canvas/50 px-2.5 py-2 text-[11px] text-text-muted"
              >
                {t('sec.emptyClusters', {
                  minInsiders: intFmt.format(minInsiders),
                  minValue: formatCurrencyAmount(minTotalValueUsd, 'USD', lang, 0),
                  windowDays: intFmt.format(windowDays),
                })}
              </p>
            ) : (
              <div className="flex flex-col gap-1.5">
                {clusters.map((cluster) => {
                  const clusterSym = cluster.symbol.trim().toUpperCase();
                  const isSelected = clusterSym === normalizedActiveSymbol;
                  return (
                    <button
                      key={`${clusterSym}-${cluster.window_start}-${cluster.window_end}`}
                      type="button"
                      data-testid={`sec-cluster-card-${clusterSym}`}
                      aria-label={t('sec.labels.switchToSymbol', { symbol: clusterSym })}
                      onClick={() => onSelectSymbol(clusterSym)}
                      className={`btn-terminal flex w-full cursor-pointer flex-col gap-1 rounded-sm border px-2.5 py-2 text-left ${
                        isSelected
                          ? 'border-insider/70 bg-surface-selected'
                          : 'hover-surface border-border bg-canvas/70'
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex min-w-0 items-center gap-1.5">
                          <span className="num-mono text-xs font-semibold text-text-primary">
                            {clusterSym}
                          </span>
                          <span className="num-mono rounded-xs border border-insider/60 bg-insider-tint px-1.5 py-0.5 text-[10px] font-semibold text-insider">
                            {t('sec.labels.insidersCount', {
                              count: cluster.unique_insiders_count,
                            })}
                          </span>
                        </div>
                        <span className="num-mono text-xs font-semibold text-insider">
                          {formatCurrencyAmount(cluster.total_value_usd, 'USD', lang, 2)}
                        </span>
                      </div>

                      <div className="flex items-center justify-between gap-2 text-[10px] text-text-muted">
                        <span className="num-mono">
                          {cluster.window_start} – {cluster.window_end}
                        </span>
                        <span className="num-mono text-text-secondary">
                          {t('sec.labels.txCount', {
                            count: cluster.transaction_count,
                          })}
                        </span>
                      </div>
                    </button>
                  );
                })}
              </div>
            )}
          </section>

          {/* Bottom Section: Recent Form 4 Filings + Filters */}
          <div className="flex flex-col gap-1.5 border-b border-border bg-surface/60 px-3 py-2">
            <div className="flex items-center justify-between">
              <span className="text-[11px] font-medium uppercase tracking-[0.06em] text-text-secondary">
                {t('sec.filingsTitle')}
              </span>
            </div>

            <div
              role="group"
              aria-label={t('sec.filters.codeAria')}
              className="flex flex-wrap items-center gap-1"
            >
              <span className="mr-1 text-[10px] font-medium uppercase tracking-[0.06em] text-text-muted">
                {t('sec.filters.codeLabel')}
              </span>
              <button
                type="button"
                data-testid="sec-filter-code-ALL"
                aria-pressed={codeFilter === 'ALL'}
                onClick={() => setCodeFilter('ALL')}
                className={`btn-terminal rounded-xs border px-1.5 py-0.5 num-mono text-[10px] font-semibold ${
                  codeFilter === 'ALL'
                    ? 'border-accent bg-surface-selected text-text-primary'
                    : 'hover-surface border-border bg-canvas text-text-secondary'
                }`}
              >
                {t('sec.filters.all')}
              </button>
              <button
                type="button"
                data-testid="sec-filter-code-P"
                aria-pressed={codeFilter === 'P'}
                onClick={() => setCodeFilter('P')}
                className={`btn-terminal rounded-xs border px-1.5 py-0.5 num-mono text-[10px] font-semibold ${
                  codeFilter === 'P'
                    ? 'border-insider/70 bg-insider-tint text-insider'
                    : 'hover-surface border-border bg-canvas text-text-secondary'
                }`}
              >
                {t('sec.filters.buysOnly')}
              </button>
            </div>

            <div
              role="group"
              aria-label={t('sec.filters.symbolAria')}
              className="flex items-center gap-1"
            >
              <span className="mr-1 text-[10px] font-medium uppercase tracking-[0.06em] text-text-muted">
                {t('sec.filters.symbolLabel')}
              </span>
              <button
                type="button"
                data-testid="sec-filter-symbol-ALL"
                aria-pressed={symbolFilter === 'ALL'}
                onClick={() => setSymbolFilter('ALL')}
                className={`btn-terminal rounded-xs border px-1.5 py-0.5 num-mono text-[10px] font-semibold ${
                  symbolFilter === 'ALL'
                    ? 'border-accent bg-surface-selected text-text-primary'
                    : 'hover-surface border-border bg-canvas text-text-secondary'
                }`}
              >
                {t('sec.filters.all')}
              </button>
              <button
                type="button"
                data-testid="sec-filter-symbol-ACTIVE"
                aria-pressed={symbolFilter === 'ACTIVE'}
                onClick={() => setSymbolFilter('ACTIVE')}
                className={`btn-terminal rounded-xs border px-1.5 py-0.5 num-mono text-[10px] font-semibold ${
                  symbolFilter === 'ACTIVE'
                    ? 'border-accent bg-surface-selected text-text-primary'
                    : 'hover-surface border-border bg-canvas text-text-secondary'
                }`}
              >
                {t('sec.filters.activeSymbol', { symbol: normalizedActiveSymbol })}
              </button>
            </div>
          </div>

          {filteredTransactions.length === 0 ? (
            <div
              data-testid="sec-filtered-empty-state"
              className="flex flex-col items-center justify-center gap-2 px-4 py-6 text-center"
            >
              <p className="text-xs text-text-secondary">{t('sec.emptyFiltered')}</p>
              {hasActiveFilters && (
                <button
                  type="button"
                  data-testid="sec-reset-filters-btn"
                  onClick={() => {
                    setCodeFilter('ALL');
                    setSymbolFilter('ALL');
                  }}
                  className="btn-terminal rounded-xs border border-border-strong bg-surface-elevated px-2.5 py-1 text-xs font-medium text-text-primary hover:bg-surface-hover"
                >
                  {t('sec.resetFilters')}
                </button>
              )}
            </div>
          ) : (
            <ul aria-label={t('sec.tableAriaLabel')} className="divide-y divide-border">
              {filteredTransactions.map((tx) => {
                const txSym = tx.symbol.trim().toUpperCase();
                const isSelected = txSym === normalizedActiveSymbol;
                const normalizedCode = tx.transaction_code.trim().toUpperCase();
                const hasValidSecLink = isValidSecGovUrl(tx.source_url);
                const isFootnotePrice = tx.price_per_share === null || tx.total_value_usd === null;

                return (
                  <li key={tx.id}>
                    <div
                      data-testid={`sec-form4-row-${tx.id}`}
                      onClick={() => onSelectSymbol(txSym)}
                      className={`w-full cursor-pointer px-3 py-2 text-left ${
                        isSelected ? 'bg-surface-selected' : 'hover-surface'
                      }`}
                    >
                      {/* Top Line: Symbol, Badges, Code */}
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex min-w-0 items-center gap-1.5">
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation();
                              onSelectSymbol(txSym);
                            }}
                            aria-label={t('sec.labels.switchToSymbol', { symbol: txSym })}
                            title={t('sec.labels.switchToSymbol', { symbol: txSym })}
                            className="num-mono cursor-pointer text-xs font-semibold text-text-primary hover:underline"
                          >
                            {txSym}
                          </button>
                          {tx.is_amendment && (
                            <span className="num-mono rounded-xs border border-border-strong bg-surface-elevated px-1 py-0.5 text-[10px] font-medium text-text-secondary">
                              {t('sec.labels.amendmentBadge')}
                            </span>
                          )}
                          {tx.is_derivative && (
                            <span className="num-mono rounded-xs border border-border bg-canvas px-1 py-0.5 text-[10px] font-medium text-text-muted">
                              {t('sec.labels.derivativeBadge')}
                            </span>
                          )}
                        </div>

                        <span
                          className={`num-mono shrink-0 rounded-xs border px-1.5 py-0.5 text-[10px] font-semibold ${getCodeBadgeStyle(normalizedCode)}`}
                        >
                          {t(`sec.codes.${normalizedCode}`, { defaultValue: normalizedCode })}
                        </span>
                      </div>

                      {/* Middle Line: Insider Name & Title */}
                      <div className="mt-1 flex items-baseline justify-between gap-2 text-[11px]">
                        <span className="truncate font-medium text-text-primary">
                          {tx.insider_name}
                        </span>
                        {tx.insider_title && (
                          <span className="shrink-0 truncate text-[10px] text-text-muted">
                            {tx.insider_title}
                          </span>
                        )}
                      </div>

                      {/* Metrics Line: Shares & Total USD (or Footnote badge) */}
                      <div className="mt-1 flex items-center justify-between gap-2 text-[11px]">
                        <span className="inline-flex items-center gap-1 text-text-muted">
                          <span>{t('sec.labels.shares')}</span>
                          <span className="num-mono font-semibold text-text-primary">
                            {formatQuantity(tx.shares, lang, 4)}
                          </span>
                        </span>

                        {isFootnotePrice ? (
                          <span
                            data-testid={`sec-form4-footnote-${tx.id}`}
                            title={tx.footnote_text ?? t('sec.labels.footnotePrice')}
                            className="num-mono rounded-xs border border-insider/40 bg-insider-tint px-1.5 py-0.5 text-[10px] font-medium text-insider"
                          >
                            {t('sec.labels.footnotePrice')}
                          </span>
                        ) : (
                          <span className="num-mono font-semibold text-text-primary">
                            {formatCurrencyAmount(tx.total_value_usd as string, 'USD', lang, 2)}
                          </span>
                        )}
                      </div>

                      {/* Bottom Line: Dates & Safe External SEC Link */}
                      <div className="mt-1 flex items-center justify-between gap-2 text-[10px]">
                        <span className="num-mono truncate text-text-muted">
                          {tx.transaction_date} ·{' '}
                          {formatTimestamp(tx.filing_accepted_at, lang, timezoneMode)}
                        </span>

                        {hasValidSecLink && (
                          <a
                            href={tx.source_url}
                            target="_blank"
                            rel="noopener noreferrer"
                            data-testid={`sec-form4-link-${tx.id}`}
                            aria-label={t('sec.labels.externalLinkAria', {
                              symbol: txSym,
                              accession: tx.accession_number,
                            })}
                            onClick={(e) => e.stopPropagation()}
                            className="inline-flex shrink-0 items-center gap-1 rounded-xs border border-border px-1.5 py-0.5 font-medium text-accent hover:border-accent hover:bg-surface-hover"
                          >
                            <span>{t('sec.labels.externalLink')}</span>
                            <ExternalLink size={10} strokeWidth={1.75} aria-hidden="true" />
                          </a>
                        )}
                      </div>
                    </div>
                  </li>
                );
              })}
            </ul>
          )}
        </>
      )}
    </div>
  );
}
