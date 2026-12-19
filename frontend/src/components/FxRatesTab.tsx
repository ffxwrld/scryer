import { useTranslation } from 'react-i18next';
import type { ApiErrorState } from '../hooks/usePortfolioSummary';
import { formatCurrencyAmount, formatTimestamp } from '../lib/formatters';
import type { TimezoneMode } from '../types/market';
import type { FxLatestResponse } from '../types/portfolio';

export interface FxRatesTabProps {
  data: FxLatestResponse | null;
  loading: boolean;
  error: ApiErrorState | null;
  timezoneMode: TimezoneMode;
  onRetry: () => void;
}

function formatFxError(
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

export function FxRatesTab({ data, loading, error, timezoneMode, onRetry }: FxRatesTabProps) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language;
  const translatedError = error ? formatFxError(error, t) : null;

  return (
    <div data-testid="fx-rates-tab" className="flex flex-col">
      <div className="flex items-center justify-between border-b border-border bg-canvas/40 px-3 py-2 text-[11px]">
        <span className="font-medium uppercase tracking-[0.06em] text-text-secondary">
          {t('fx.title')}
        </span>
        <span className="num-mono text-text-muted">
          {t('fx.baseCurrencyLabel', { currency: data?.base_currency ?? 'PLN' })}
        </span>
      </div>

      {translatedError && (
        <div
          role="alert"
          data-testid="fx-error-banner"
          className="mx-3 mt-2 flex items-center justify-between gap-2 rounded-xs border border-down/40 bg-down-tint px-3 py-2 text-xs text-down"
        >
          <span className="truncate">{translatedError}</span>
          <button
            type="button"
            data-testid="fx-retry-btn"
            onClick={onRetry}
            className="btn-terminal shrink-0 rounded-xs border border-down/50 bg-surface px-2.5 py-1 text-xs font-medium text-text-primary hover:bg-surface-hover"
          >
            {t('fx.retry')}
          </button>
        </div>
      )}

      {loading && !data ? (
        <div
          aria-busy="true"
          aria-label={t('fx.loading')}
          data-testid="fx-loading-skeleton"
          className="space-y-1 p-3"
        >
          <div className="h-9 rounded-xs bg-surface-hover animate-pulse" />
          <div className="h-9 rounded-xs bg-surface-hover animate-pulse" />
        </div>
      ) : !data || data.rates.length === 0 ? (
        !translatedError && (
          <div
            data-testid="fx-empty-state"
            className="flex flex-col items-center justify-center gap-1 px-4 py-6 text-center"
          >
            <p className="text-xs font-semibold text-text-primary">{t('fx.emptyTitle')}</p>
            <p className="text-xs text-text-secondary">{t('fx.emptySubtitle')}</p>
          </div>
        )
      ) : (
        <table aria-label={t('fx.tableAriaLabel')} className="w-full border-collapse">
          <thead className="sticky top-0 bg-surface-elevated">
            <tr className="h-8 border-b border-border text-[11px] font-medium uppercase tracking-[0.06em] text-text-secondary">
              <th className="px-3 text-left font-medium">{t('fx.columns.pair')}</th>
              <th className="px-2 text-right font-medium">{t('fx.columns.rate')}</th>
              <th className="px-3 text-right font-medium">{t('fx.columns.status')}</th>
            </tr>
          </thead>
          <tbody>
            {data.rates.map((item) => (
              <tr
                key={item.pair}
                data-testid={`fx-row-${item.pair}`}
                className={`h-11 border-b text-xs ${
                  item.is_stale
                    ? 'border-dashed border-stale/60 text-stale-text'
                    : 'border-border'
                }`}
              >
                <td className="px-3 text-left">
                  <div className="flex flex-col leading-tight">
                    <span className="num-mono font-semibold text-text-primary">{item.pair}</span>
                    <span className="text-[10px] text-text-muted">{t('fx.sourceNbp')}</span>
                  </div>
                </td>
                <td className="px-2 text-right">
                  <div className="flex flex-col items-end leading-tight">
                    <span
                      data-testid={`fx-rate-${item.pair}`}
                      className={`num-mono font-semibold ${
                        item.is_stale ? 'text-stale-text' : 'text-fx'
                      }`}
                    >
                      {formatCurrencyAmount(item.rate, '', lang, 4)}
                    </span>
                    <span
                      data-testid={`fx-time-${item.pair}`}
                      className="num-mono text-[10px] text-text-muted"
                    >
                      {formatTimestamp(item.timestamp, lang, timezoneMode)}
                    </span>
                  </div>
                </td>
                <td className="px-3 text-right">
                  {item.is_stale ? (
                    <span
                      data-testid={`fx-stale-${item.pair}`}
                      className="num-mono inline-flex items-center rounded-xs border border-dashed border-stale/60 bg-stale-tint px-1.5 py-0.5 text-[10px] font-semibold text-stale"
                    >
                      {t('fx.staleBadge')}
                    </span>
                  ) : (
                    <span className="num-mono inline-flex items-center rounded-xs border border-up/35 bg-up-tint px-1.5 py-0.5 text-[10px] font-semibold text-up">
                      {t('fx.status.fresh')}
                    </span>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}
