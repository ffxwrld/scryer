import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import type { ApiErrorState } from '../hooks/usePortfolioSummary';
import {
  formatQuantity,
  formatTimestamp,
  formatVolume,
  normalizeLocale,
} from '../lib/formatters';
import type {
  AnomalyEventDTO,
  AnomalySeverity,
  DeliveryStatus,
} from '../types/anomaly';
import type { TimezoneMode } from '../types/market';

export interface AnomaliesTabProps {
  anomalies: readonly AnomalyEventDTO[];
  loading: boolean;
  error: ApiErrorState | null;
  activeSymbol: string;
  timezoneMode: TimezoneMode;
  wsConnected?: boolean;
  onSelectSymbol: (symbol: string) => void;
  onRetry: () => void;
}

type SeverityFilter = 'ALL' | AnomalySeverity;
type SymbolFilter = 'ALL' | 'ACTIVE';

const SEVERITY_OPTIONS: readonly SeverityFilter[] = ['ALL', 'CRITICAL', 'HIGH', 'MEDIUM'];

const SEVERITY_BADGE_STYLES: Record<AnomalySeverity, string> = {
  CRITICAL: 'border-anomaly/70 bg-anomaly-tint text-anomaly',
  HIGH: 'border-anomaly/40 bg-anomaly-tint text-anomaly',
  MEDIUM: 'border-stale/50 bg-stale-tint text-stale',
};

const DELIVERY_BADGE_STYLES: Record<DeliveryStatus, string> = {
  SENT: 'border-up/35 bg-up-tint text-up',
  PENDING: 'border-stale/45 bg-stale-tint text-stale',
  SKIPPED: 'border-border bg-canvas text-text-muted',
  FAILED: 'border-down/45 bg-down-tint text-down',
};

function formatAnomalyError(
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

function formatZScore(zScore: string | null, locale: 'en-US' | 'pl-PL'): string | null {
  if (!zScore) {
    return null;
  }
  const num = Number(zScore);
  if (!Number.isFinite(num)) {
    return null;
  }
  return new Intl.NumberFormat(locale, {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
    signDisplay: 'exceptZero',
  }).format(num);
}

function formatMetricDisplay(
  anomaly: AnomalyEventDTO,
  lang: string,
  locale: 'en-US' | 'pl-PL',
): string {
  if (anomaly.anomaly_type === 'PRICE_MOVE') {
    const num = Number(anomaly.metric_value);
    if (!Number.isFinite(num)) {
      return '—';
    }
    return new Intl.NumberFormat(locale, {
      style: 'percent',
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
      signDisplay: 'exceptZero',
    }).format(num);
  }

  if (
    anomaly.anomaly_type === 'PORTFOLIO_DRAWDOWN' ||
    anomaly.anomaly_type === 'WEIGHT_DRIFT'
  ) {
    const num = Number(anomaly.metric_value);
    if (!Number.isFinite(num)) {
      return '—';
    }
    const formatted = new Intl.NumberFormat(locale, {
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    }).format(num);
    return `${formatted}%`;
  }

  return formatVolume(anomaly.metric_value, lang);
}

export function AnomaliesTab({
  anomalies,
  loading,
  error,
  activeSymbol,
  timezoneMode,
  wsConnected,
  onSelectSymbol,
  onRetry,
}: AnomaliesTabProps) {
  const { t, i18n } = useTranslation();
  const [severityFilter, setSeverityFilter] = useState<SeverityFilter>('ALL');
  const [symbolFilter, setSymbolFilter] = useState<SymbolFilter>('ALL');

  const lang = i18n.language;
  const bcp47 = normalizeLocale(lang);
  const normalizedActiveSymbol = activeSymbol.trim().toUpperCase();
  const translatedError = error ? formatAnomalyError(error, t) : null;

  const filteredAnomalies = useMemo(() => {
    return anomalies.filter((item) => {
      if (severityFilter !== 'ALL' && item.severity !== severityFilter) {
        return false;
      }
      if (
        symbolFilter === 'ACTIVE' &&
        item.symbol.trim().toUpperCase() !== normalizedActiveSymbol
      ) {
        return false;
      }
      return true;
    });
  }, [anomalies, severityFilter, symbolFilter, normalizedActiveSymbol]);

  const hasActiveFilters = severityFilter !== 'ALL' || symbolFilter !== 'ALL';

  return (
    <div data-testid="anomalies-tab" className="flex flex-col">
      {/* Header Strip */}
      <div className="flex items-center justify-between gap-2 border-b border-border bg-canvas/40 px-3 py-2 text-[11px]">
        <div className="flex min-w-0 items-center gap-2">
          <span className="h-2 w-2 shrink-0 rounded-full bg-anomaly" aria-hidden="true" />
          <span className="truncate font-medium uppercase tracking-[0.06em] text-text-secondary">
            {t('anomalies.title')}
          </span>
        </div>
        {wsConnected !== undefined && (
          <span
            data-testid="anomalies-ws-status"
            className={`num-mono shrink-0 rounded-xs border px-1.5 py-0.5 text-[10px] font-semibold ${
              wsConnected
                ? 'border-up/35 bg-up-tint text-up'
                : 'border-stale/45 bg-stale-tint text-stale'
            }`}
          >
            {wsConnected ? t('anomalies.wsStatus.live') : t('anomalies.wsStatus.reconnecting')}
          </span>
        )}
      </div>

      {/* Compact Filters */}
      <div className="flex flex-col gap-1.5 border-b border-border bg-surface/60 px-3 py-2">
        <div
          role="group"
          aria-label={t('anomalies.filters.severityAria')}
          className="flex flex-wrap items-center gap-1"
        >
          <span className="mr-1 text-[10px] font-medium uppercase tracking-[0.06em] text-text-muted">
            {t('anomalies.filters.severityLabel')}
          </span>
          {SEVERITY_OPTIONS.map((opt) => {
            const active = severityFilter === opt;
            const label =
              opt === 'ALL' ? t('anomalies.filters.all') : t(`anomalies.severity.${opt}`);
            return (
              <button
                key={opt}
                type="button"
                data-testid={`anomaly-filter-severity-${opt}`}
                aria-pressed={active}
                onClick={() => setSeverityFilter(opt)}
                className={`btn-terminal rounded-xs border px-1.5 py-0.5 num-mono text-[10px] font-semibold ${
                  active
                    ? opt === 'ALL'
                      ? 'border-accent bg-surface-selected text-text-primary'
                      : 'border-anomaly/70 bg-anomaly-tint text-anomaly'
                    : 'hover-surface border-border bg-canvas text-text-secondary'
                }`}
              >
                {label}
              </button>
            );
          })}
        </div>

        <div
          role="group"
          aria-label={t('anomalies.filters.symbolAria')}
          className="flex items-center gap-1"
        >
          <span className="mr-1 text-[10px] font-medium uppercase tracking-[0.06em] text-text-muted">
            {t('anomalies.filters.symbolLabel')}
          </span>
          <button
            type="button"
            data-testid="anomaly-filter-symbol-ALL"
            aria-pressed={symbolFilter === 'ALL'}
            onClick={() => setSymbolFilter('ALL')}
            className={`btn-terminal rounded-xs border px-1.5 py-0.5 num-mono text-[10px] font-semibold ${
              symbolFilter === 'ALL'
                ? 'border-accent bg-surface-selected text-text-primary'
                : 'hover-surface border-border bg-canvas text-text-secondary'
            }`}
          >
            {t('anomalies.filters.all')}
          </button>
          <button
            type="button"
            data-testid="anomaly-filter-symbol-ACTIVE"
            aria-pressed={symbolFilter === 'ACTIVE'}
            onClick={() => setSymbolFilter('ACTIVE')}
            className={`btn-terminal rounded-xs border px-1.5 py-0.5 num-mono text-[10px] font-semibold ${
              symbolFilter === 'ACTIVE'
                ? 'border-accent bg-surface-selected text-text-primary'
                : 'hover-surface border-border bg-canvas text-text-secondary'
            }`}
          >
            {t('anomalies.filters.activeSymbol', { symbol: normalizedActiveSymbol })}
          </button>
        </div>
      </div>

      {/* Inline Error Banner */}
      {translatedError && (
        <div
          role="alert"
          data-testid="anomalies-error-banner"
          className="mx-3 mt-2 flex items-center justify-between gap-2 rounded-xs border border-down/40 bg-down-tint px-3 py-2 text-xs text-down"
        >
          <span className="truncate">{translatedError}</span>
          <button
            type="button"
            data-testid="anomalies-retry-btn"
            onClick={onRetry}
            className="btn-terminal shrink-0 rounded-xs border border-down/50 bg-surface px-2.5 py-1 text-xs font-medium text-text-primary hover:bg-surface-hover"
          >
            {t('anomalies.retry')}
          </button>
        </div>
      )}

      {/* Loading Skeleton */}
      {loading && anomalies.length === 0 ? (
        <div
          aria-busy="true"
          aria-label={t('anomalies.loading')}
          data-testid="anomalies-loading-skeleton"
          className="space-y-1 p-3"
        >
          <div className="h-12 rounded-xs bg-surface-hover animate-pulse" />
          <div className="h-12 rounded-xs bg-surface-hover animate-pulse" />
          <div className="h-12 rounded-xs bg-surface-hover animate-pulse" />
        </div>
      ) : anomalies.length === 0 ? (
        !translatedError && (
          <div
            data-testid="anomalies-empty-state"
            className="flex flex-col items-center justify-center gap-1 px-4 py-6 text-center"
          >
            <p className="text-xs font-semibold text-text-primary">
              {t('anomalies.emptyTitle')}
            </p>
            <p className="text-xs text-text-secondary">{t('anomalies.emptySubtitle')}</p>
          </div>
        )
      ) : filteredAnomalies.length === 0 ? (
        <div
          data-testid="anomalies-filtered-empty-state"
          className="flex flex-col items-center justify-center gap-2 px-4 py-6 text-center"
        >
          <p className="text-xs text-text-secondary">{t('anomalies.emptyFiltered')}</p>
          {hasActiveFilters && (
            <button
              type="button"
              data-testid="anomalies-reset-filters-btn"
              onClick={() => {
                setSeverityFilter('ALL');
                setSymbolFilter('ALL');
              }}
              className="btn-terminal rounded-xs border border-border-strong bg-surface-elevated px-2.5 py-1 text-xs font-medium text-text-primary hover:bg-surface-hover"
            >
              {t('anomalies.resetFilters')}
            </button>
          )}
        </div>
      ) : (
        <ul aria-label={t('anomalies.tableAriaLabel')} className="divide-y divide-border">
          {filteredAnomalies.map((anomaly) => {
            const normalizedSym = anomaly.symbol.trim().toUpperCase();
            const isPortfolio = normalizedSym === 'PORTFOLIO';
            const isSelected = !isPortfolio && normalizedSym === normalizedActiveSymbol;
            const zDisplay = formatZScore(anomaly.z_score, bcp47);
            const metricDisplay = formatMetricDisplay(anomaly, lang, bcp47);
            const baselineDisplay =
              anomaly.baseline_mean !== null
                ? anomaly.anomaly_type === 'VOLUME_SPIKE'
                  ? formatVolume(anomaly.baseline_mean, lang)
                  : formatQuantity(anomaly.baseline_mean, lang, 4)
                : null;
            const rawDirection = anomaly.metadata?.direction;
            const directionBadge =
              rawDirection === 'UP'
                ? t('anomalies.labels.directionUp')
                : rawDirection === 'DOWN'
                  ? t('anomalies.labels.directionDown')
                  : null;

            const content = (
              <>
                {/* Top Line: Symbol, Type, Severity */}
                <div className="flex items-center justify-between gap-2">
                  <div className="flex min-w-0 items-center gap-1.5">
                    <span
                      className={`num-mono text-xs font-semibold ${
                        isPortfolio ? 'text-anomaly' : 'text-text-primary'
                      }`}
                    >
                      {isPortfolio ? t('anomalies.labels.portfolioSymbol') : normalizedSym}
                    </span>
                    <span className="truncate text-[11px] font-medium text-text-secondary">
                      {t(`anomalies.types.${anomaly.anomaly_type}`)}
                    </span>
                    {directionBadge && (
                      <span
                        className={`num-mono rounded-xs px-1 py-0.5 text-[10px] font-semibold ${
                          rawDirection === 'UP'
                            ? 'bg-up-tint text-up'
                            : 'bg-down-tint text-down'
                        }`}
                      >
                        {directionBadge}
                      </span>
                    )}
                  </div>

                  <span
                    className={`num-mono shrink-0 rounded-xs border px-1.5 py-0.5 text-[10px] font-semibold ${SEVERITY_BADGE_STYLES[anomaly.severity]}`}
                  >
                    {t(`anomalies.severity.${anomaly.severity}`)}
                  </span>
                </div>

                {/* Middle Line: Z-score, Metric, Baseline */}
                <div className="mt-1 flex items-center justify-between gap-2 text-[11px]">
                  <div className="flex items-center gap-2">
                    {zDisplay && (
                      <span className="num-mono rounded-xs border border-anomaly/40 bg-anomaly-tint px-1.5 py-0.5 text-[10px] font-semibold text-anomaly">
                        {t('anomalies.labels.zScore', { value: zDisplay })}
                      </span>
                    )}
                    <span className="inline-flex items-center gap-1 text-text-muted">
                      <span>{t('anomalies.labels.metric')}</span>
                      <span className="num-mono font-semibold text-text-primary">
                        {metricDisplay}
                      </span>
                    </span>
                    {baselineDisplay && (
                      <span className="inline-flex items-center gap-1 text-text-muted">
                        <span>{t('anomalies.labels.baseline')}</span>
                        <span className="num-mono text-text-secondary">{baselineDisplay}</span>
                      </span>
                    )}
                  </div>
                </div>

                {/* Bottom Line: Timestamp & Delivery Status */}
                <div className="mt-1 flex items-center justify-between gap-2 text-[10px]">
                  <span className="num-mono text-text-muted">
                    {formatTimestamp(anomaly.detected_at, lang, timezoneMode)}
                  </span>
                  <span
                    className={`num-mono rounded-xs border px-1.5 py-0.5 font-semibold ${DELIVERY_BADGE_STYLES[anomaly.delivery_status]}`}
                  >
                    {t(`anomalies.delivery.${anomaly.delivery_status}`)}
                  </span>
                </div>
              </>
            );

            return (
              <li key={anomaly.id}>
                {isPortfolio ? (
                  <div
                    data-testid={`anomaly-row-${anomaly.id}`}
                    className="w-full px-3 py-2 text-left"
                  >
                    {content}
                  </div>
                ) : (
                  <button
                    type="button"
                    data-testid={`anomaly-row-${anomaly.id}`}
                    aria-label={t('anomalies.labels.switchToSymbol', { symbol: normalizedSym })}
                    title={t('anomalies.labels.switchToSymbol', { symbol: normalizedSym })}
                    onClick={() => onSelectSymbol(normalizedSym)}
                    className={`btn-terminal block w-full cursor-pointer px-3 py-2 text-left ${
                      isSelected ? 'bg-surface-selected' : 'hover-surface'
                    }`}
                  >
                    {content}
                  </button>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
