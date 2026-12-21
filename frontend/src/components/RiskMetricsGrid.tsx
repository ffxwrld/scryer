import { RefreshCw } from 'lucide-react';
import type { FormEvent } from 'react';
import { useTranslation } from 'react-i18next';
import type { ApiErrorState } from '../hooks/usePortfolioSummary';
import {
  formatCurrencyAmount,
  formatPercent,
  formatPrice,
  formatTimestamp,
  normalizeLocale,
  signOfDecimalString,
} from '../lib/formatters';
import type { TimezoneMode } from '../types/market';
import type { PortfolioRiskResponse } from '../types/risk';

export interface RiskMetricsGridProps {
  risk: PortfolioRiskResponse | null;
  loading: boolean;
  error: ApiErrorState | null;
  timezoneMode: TimezoneMode;
  seedInput: string;
  seedError: string | null;
  onSeedInputChange: (value: string) => void;
  onApplySeed: (event: FormEvent<HTMLFormElement>) => void;
  onRefresh: () => void;
}

function formatErrorText(
  error: ApiErrorState,
  t: (key: string, options?: Record<string, unknown>) => string,
): string {
  const pair = typeof error.meta.pair === 'string' ? error.meta.pair : '—';
  const symbols = Array.isArray(error.meta.symbols)
    ? error.meta.symbols.filter((item): item is string => typeof item === 'string').join(', ')
    : '—';
  const status =
    typeof error.meta.status === 'number' || typeof error.meta.status === 'string'
      ? String(error.meta.status)
      : '';
  return t(`errors.${error.code}`, {
    pair,
    symbols: symbols || '—',
    status,
    defaultValue: t('errors.ERR_UNKNOWN'),
  });
}

function getRatioColor(value: string | null): string {
  if (value === null) return 'text-text-muted';
  const sign = signOfDecimalString(value);
  if (sign === 1) return 'text-up';
  if (sign === -1) return 'text-down';
  return 'text-text-primary';
}

export function RiskMetricsGrid({
  risk,
  loading,
  error,
  timezoneMode,
  seedInput,
  seedError,
  onSeedInputChange,
  onApplySeed,
  onRefresh,
}: RiskMetricsGridProps) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language;
  const bcp47 = normalizeLocale(lang);
  const intFmt = new Intl.NumberFormat(bcp47);

  const sharpe = risk?.sharpe_ratio ?? null;
  const sortino = risk?.sortino_ratio ?? null;
  const beta = risk?.beta_vs_benchmark ?? null;
  const maxDrawdown = risk?.max_drawdown_pct ?? null;
  const annVolatility = risk?.annualized_volatility_pct ?? null;
  const histVar95Pct = risk?.historical_var_95_pct ?? null;
  const histVar95Base = risk?.historical_var_95_base ?? null;
  const histVar99Pct = risk?.historical_var_99_pct ?? null;
  const histVar99Base = risk?.historical_var_99_base ?? null;
  const mcVar95Pct = risk?.monte_carlo_var_95_pct ?? null;
  const mcVar95Base = risk?.monte_carlo_var_95_base ?? null;
  const mcVar99Pct = risk?.monte_carlo_var_99_pct ?? null;
  const mcVar99Base = risk?.monte_carlo_var_99_base ?? null;
  const mcSeed = risk?.monte_carlo_seed ?? null;

  const renderVarValue = (pct: string | null, base: string | null, currency: string) => {
    if (pct === null || base === null) {
      return <span className="num-mono text-[17px] font-semibold text-text-muted">—</span>;
    }
    return (
      <div className="mt-0.5 flex flex-wrap items-baseline gap-1.5">
        <span className="num-mono text-[17px] font-semibold leading-[1.2] text-down">
          {formatPrice(pct, lang, 2)}%
        </span>
        <span className="num-mono text-[11px] text-text-secondary">
          {formatCurrencyAmount(base, currency, lang, 2)}
        </span>
      </div>
    );
  };

  return (
    <section aria-label={t('risk.metrics.sectionTitle')} className="border-b border-border bg-surface">
      {/* Header & Controls */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border bg-surface-elevated px-3 py-2">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="text-[13px] font-semibold leading-[1.25] text-text-primary">
            {t('risk.metrics.sectionTitle')}
          </h3>

          {risk && (
            <>
              <span
                data-testid="risk-cache-badge"
                className={`num-mono rounded-xs border px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-[0.04em] ${
                  risk.cache_hit
                    ? 'border-up/40 bg-up-tint text-up'
                    : 'border-accent/40 bg-accent-tint text-accent'
                }`}
              >
                {risk.cache_hit ? t('risk.metrics.cacheHit') : t('risk.metrics.cacheMiss')}
              </span>
              <span
                data-testid="risk-obs-days"
                className="num-mono rounded-xs border border-border bg-canvas px-1.5 py-0.5 text-[10px] font-medium text-text-secondary"
              >
                {t('risk.metrics.observationDays', {
                  value: intFmt.format(risk.observation_days),
                })}
              </span>
              <span className="num-mono text-[11px] text-text-muted">
                {t('risk.metrics.rfRate', {
                  rate: formatPrice(risk.risk_free_rate_annual_pct, lang, 2),
                })}{' '}
                ·{' '}
                {t('risk.metrics.simulations', {
                  value: intFmt.format(risk.monte_carlo_simulations),
                })}
              </span>
            </>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {risk && (
            <span className="num-mono hidden text-[11px] text-text-muted xl:inline">
              {formatTimestamp(risk.as_of, lang, timezoneMode)}
            </span>
          )}

          <form onSubmit={onApplySeed} className="flex items-center gap-1.5" data-testid="risk-seed-form">
            <label
              htmlFor="risk-seed-input"
              className="text-[11px] font-medium uppercase tracking-[0.06em] text-text-secondary"
            >
              {t('risk.metrics.seedLabel')}
            </label>
            <input
              id="risk-seed-input"
              data-testid="risk-seed-input"
              type="text"
              inputMode="numeric"
              value={seedInput}
              onChange={(e) => onSeedInputChange(e.target.value)}
              placeholder={t('risk.metrics.seedPlaceholder')}
              className="num-mono h-7 w-24 rounded-xs border border-border-strong bg-canvas px-2 text-xs text-text-primary placeholder:text-text-muted focus-visible:outline-2 focus-visible:outline-accent"
            />
            <button
              type="submit"
              data-testid="risk-seed-apply-btn"
              className="btn-terminal hover-surface h-7 rounded-sm border border-border bg-surface px-2.5 text-xs font-medium text-text-primary"
            >
              {t('risk.metrics.applySeed')}
            </button>
          </form>

          <button
            type="button"
            data-testid="risk-refresh-btn"
            onClick={onRefresh}
            className="btn-terminal hover-surface inline-flex h-7 items-center gap-1 rounded-sm border border-border bg-surface px-2.5 text-xs font-medium text-text-secondary hover:text-text-primary"
          >
            <RefreshCw size={13} strokeWidth={1.75} aria-hidden="true" />
            <span>{t('risk.metrics.refresh')}</span>
          </button>
        </div>
      </div>

      {seedError && (
        <div
          role="alert"
          data-testid="risk-seed-error"
          className="border-b border-down/30 bg-down-tint px-3 py-1 text-xs text-down"
        >
          {seedError}
        </div>
      )}

      {error && (
        <div
          role="alert"
          data-testid="risk-error-banner"
          className="m-3 flex items-center justify-between gap-3 rounded-xs border border-down/40 bg-down-tint px-3 py-1.5 text-xs text-down"
        >
          <span>{formatErrorText(error, t)}</span>
          <button
            type="button"
            data-testid="risk-retry-btn"
            onClick={onRefresh}
            className="btn-terminal shrink-0 rounded-xs border border-down/50 bg-surface px-2.5 py-1 text-xs font-medium text-text-primary hover:bg-surface-hover"
          >
            {t('risk.metrics.retry')}
          </button>
        </div>
      )}

      {loading && !risk && (
        <div
          aria-busy="true"
          aria-label={t('risk.metrics.loading')}
          data-testid="risk-metrics-skeleton"
          className="grid grid-cols-2 gap-2 p-3 sm:grid-cols-3 lg:grid-cols-5"
        >
          {Array.from({ length: 10 }, (_, idx) => (
            <div key={idx} className="h-14 animate-pulse rounded-xs bg-surface-hover" />
          ))}
        </div>
      )}

      {!loading && !error && !risk && (
        <div className="px-3 py-6 text-center text-xs text-text-secondary">
          {t('risk.metrics.emptyTitle')}
        </div>
      )}

      {risk && (
        <div
          data-testid="risk-kpi-grid"
          className="grid grid-cols-2 divide-x divide-y divide-border bg-canvas/40 sm:grid-cols-3 lg:grid-cols-5"
        >
          <div className="px-3 py-2">
            <div className="text-[11px] font-medium uppercase tracking-[0.06em] text-text-secondary">
              {t('risk.metrics.sharpe')}
            </div>
            <div
              data-testid="risk-kpi-sharpe"
              className={`num-mono mt-0.5 text-[18px] font-semibold leading-[1.2] ${getRatioColor(sharpe)}`}
            >
              {sharpe !== null ? formatPrice(sharpe, lang, 2) : '—'}
            </div>
          </div>

          <div className="px-3 py-2">
            <div className="text-[11px] font-medium uppercase tracking-[0.06em] text-text-secondary">
              {t('risk.metrics.sortino')}
            </div>
            <div
              data-testid="risk-kpi-sortino"
              className={`num-mono mt-0.5 text-[18px] font-semibold leading-[1.2] ${getRatioColor(sortino)}`}
            >
              {sortino !== null ? formatPrice(sortino, lang, 2) : '—'}
            </div>
          </div>

          <div className="px-3 py-2">
            <div className="text-[11px] font-medium uppercase tracking-[0.06em] text-text-secondary">
              {t('risk.metrics.beta', { symbol: risk.benchmark_symbol })}
            </div>
            <div
              data-testid="risk-kpi-beta"
              className="num-mono mt-0.5 text-[18px] font-semibold leading-[1.2] text-text-primary"
            >
              {beta !== null ? formatPrice(beta, lang, 2) : '—'}
            </div>
          </div>

          <div className="px-3 py-2">
            <div className="text-[11px] font-medium uppercase tracking-[0.06em] text-text-secondary">
              {t('risk.metrics.maxDrawdown')}
            </div>
            <div
              data-testid="risk-kpi-max-drawdown"
              className={`num-mono mt-0.5 text-[18px] font-semibold leading-[1.2] ${
                maxDrawdown !== null ? 'text-down' : 'text-text-muted'
              }`}
            >
              {maxDrawdown !== null ? formatPercent(maxDrawdown, lang) : '—'}
            </div>
          </div>

          <div className="px-3 py-2">
            <div className="text-[11px] font-medium uppercase tracking-[0.06em] text-text-secondary">
              {t('risk.metrics.volatility')}
            </div>
            <div
              data-testid="risk-kpi-volatility"
              className={`num-mono mt-0.5 text-[18px] font-semibold leading-[1.2] ${
                annVolatility !== null ? 'text-text-primary' : 'text-text-muted'
              }`}
            >
              {annVolatility !== null ? `${formatPrice(annVolatility, lang, 2)}%` : '—'}
            </div>
          </div>

          <div className="px-3 py-2">
            <div className="text-[11px] font-medium uppercase tracking-[0.06em] text-text-secondary">
              {t('risk.metrics.histVar95')}
            </div>
            <div data-testid="risk-kpi-hist-var-95">
              {renderVarValue(histVar95Pct, histVar95Base, risk.base_currency)}
            </div>
          </div>

          <div className="px-3 py-2">
            <div className="text-[11px] font-medium uppercase tracking-[0.06em] text-text-secondary">
              {t('risk.metrics.histVar99')}
            </div>
            <div data-testid="risk-kpi-hist-var-99">
              {renderVarValue(histVar99Pct, histVar99Base, risk.base_currency)}
            </div>
          </div>

          <div className="px-3 py-2">
            <div className="text-[11px] font-medium uppercase tracking-[0.06em] text-text-secondary">
              {t('risk.metrics.mcVar95')}
            </div>
            <div data-testid="risk-kpi-mc-var-95">
              {renderVarValue(mcVar95Pct, mcVar95Base, risk.base_currency)}
            </div>
          </div>

          <div className="px-3 py-2">
            <div className="text-[11px] font-medium uppercase tracking-[0.06em] text-text-secondary">
              {t('risk.metrics.mcVar99')}
            </div>
            <div data-testid="risk-kpi-mc-var-99">
              {renderVarValue(mcVar99Pct, mcVar99Base, risk.base_currency)}
            </div>
          </div>

          <div className="px-3 py-2">
            <div className="text-[11px] font-medium uppercase tracking-[0.06em] text-text-secondary">
              {t('risk.metrics.seedLabel')}
            </div>
            <div
              data-testid="risk-kpi-seed"
              className="num-mono mt-0.5 text-[18px] font-semibold leading-[1.2] text-text-secondary"
            >
              {mcSeed !== null ? intFmt.format(mcSeed) : t('risk.metrics.seedPlaceholder')}
            </div>
          </div>
        </div>
      )}
    </section>
  );
}
