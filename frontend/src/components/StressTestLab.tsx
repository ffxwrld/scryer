import { type FormEvent, useCallback, useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import type { ApiErrorState } from '../hooks/usePortfolioSummary';
import {
  formatCurrencyAmount,
  formatPercent,
  formatSignedCurrency,
  signOfDecimalString,
} from '../lib/formatters';
import { MarketApiError } from '../lib/marketApi';
import { runStressTest } from '../lib/riskApi';
import type { StressScenario, StressTestResponse } from '../types/risk';

export interface StressTestLabProps {
  portfolioId: string | null;
  baseCurrency: string;
}

const PRESET_SCENARIOS: readonly Exclude<StressScenario, 'custom'>[] = [
  'gfc_2008',
  'covid_2020',
  'rate_shock_2022',
  'fx_shock_usd_pln',
];

const DECIMAL_INPUT_RE = /^-?\d+(?:\.\d{1,2})?$/;

function normalizeDecimalInput(raw: string): string {
  return raw.trim().replace(/\s+/g, '').replace(',', '.');
}

function parseScaledPercent(raw: string): number | null {
  const norm = normalizeDecimalInput(raw);
  if (!DECIMAL_INPUT_RE.test(norm)) {
    return null;
  }
  const num = Number(norm);
  return Number.isFinite(num) ? num : null;
}

function getSignedColorClass(value: string): string {
  const sign = signOfDecimalString(value);
  if (sign === -1) return 'text-down';
  if (sign === 1) return 'text-up';
  return 'text-text-secondary';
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

export function StressTestLab({ portfolioId, baseCurrency }: StressTestLabProps) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language;

  const [scenario, setScenario] = useState<StressScenario>('gfc_2008');
  const [equityShock, setEquityShock] = useState<string>('-30.00');
  const [cryptoShock, setCryptoShock] = useState<string>('-55.00');
  const [fxShock, setFxShock] = useState<string>('12.00');
  const [customValidationError, setCustomValidationError] = useState<string | null>(null);

  const [result, setResult] = useState<StressTestResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(false);
  const [error, setError] = useState<ApiErrorState | null>(null);

  const controllerRef = useRef<AbortController | null>(null);

  const executeStressTest = useCallback(
    async (
      targetPortfolioId: string,
      targetScenario: StressScenario,
      customShocks?: {
        equity_shock_pct: string;
        crypto_shock_pct: string;
        fx_usd_pln_shock_pct: string;
      },
    ) => {
      controllerRef.current?.abort();
      const controller = new AbortController();
      controllerRef.current = controller;

      setLoading(true);
      setError(null);

      try {
        const res = await runStressTest(
          targetPortfolioId,
          {
            scenario: targetScenario,
            custom_shocks: targetScenario === 'custom' ? (customShocks ?? null) : null,
          },
          controller.signal,
        );
        if (controller.signal.aborted) {
          return;
        }
        setResult(res);
        setLoading(false);
      } catch (err: unknown) {
        if (err instanceof DOMException && err.name === 'AbortError') {
          return;
        }
        if (controller.signal.aborted) {
          return;
        }
        if (err instanceof MarketApiError) {
          setError({ code: err.errorCode, meta: err.meta });
        } else {
          setError({ code: 'ERR_UNKNOWN', meta: {} });
        }
        setLoading(false);
      }
    },
    [],
  );

  useEffect(() => {
    setResult(null);
    setError(null);

    if (!portfolioId) {
      return;
    }

    if (scenario !== 'custom') {
      void executeStressTest(portfolioId, scenario);
    }

    return () => {
      controllerRef.current?.abort();
    };
  }, [portfolioId, scenario, executeStressTest]);

  const handleSelectPreset = (preset: StressScenario) => {
    setCustomValidationError(null);
    setScenario(preset);
    if (preset !== 'custom' && portfolioId && preset === scenario) {
      void executeStressTest(portfolioId, preset);
    }
  };

  const handleCustomSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!portfolioId) {
      return;
    }
    const eqNorm = normalizeDecimalInput(equityShock);
    const crNorm = normalizeDecimalInput(cryptoShock);
    const fxNorm = normalizeDecimalInput(fxShock);

    const eqNum = parseScaledPercent(eqNorm);
    const crNum = parseScaledPercent(crNorm);
    const fxNum = parseScaledPercent(fxNorm);

    if (
      eqNum === null ||
      crNum === null ||
      fxNum === null ||
      eqNum < -100 ||
      eqNum > 500 ||
      crNum < -100 ||
      crNum > 500 ||
      fxNum < -99.99 ||
      fxNum > 500
    ) {
      setCustomValidationError(t('risk.stress.customInputs.boundsError'));
      return;
    }

    setCustomValidationError(null);
    void executeStressTest(portfolioId, 'custom', {
      equity_shock_pct: eqNorm,
      crypto_shock_pct: crNorm,
      fx_usd_pln_shock_pct: fxNorm,
    });
  };

  const displayCurrency = result?.base_currency ?? baseCurrency;

  return (
    <section
      aria-label={t('risk.stress.title')}
      data-testid="stress-test-lab"
      className="flex flex-col bg-surface"
    >
      {/* Header + Preset Selector */}
      <div className="border-b border-border bg-surface-elevated px-3 py-2.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h3 className="text-[13px] font-semibold leading-[1.25] text-text-primary">
              {t('risk.stress.title')}
            </h3>
            <p className="text-[11px] text-text-secondary">{t('risk.stress.subtitle')}</p>
          </div>
          <span className="num-mono rounded-xs border border-border bg-canvas px-2 py-0.5 text-[11px] text-text-secondary">
            {t(`risk.stress.presetDescriptions.${scenario}`)}
          </span>
        </div>

        <div
          role="group"
          aria-label={t('risk.stress.presetsLabel')}
          className="mt-2.5 flex flex-wrap items-center gap-1.5"
        >
          {PRESET_SCENARIOS.map((preset) => {
            const isActive = scenario === preset;
            return (
              <button
                key={preset}
                type="button"
                data-testid={`stress-preset-${preset}`}
                aria-pressed={isActive}
                onClick={() => handleSelectPreset(preset)}
                className={`btn-terminal rounded-sm border px-2.5 py-1 text-xs font-medium ${
                  isActive
                    ? 'border-accent bg-surface-selected text-text-primary'
                    : 'hover-surface border-border bg-surface text-text-secondary hover:text-text-primary'
                }`}
              >
                {t(`risk.stress.presets.${preset}`)}
              </button>
            );
          })}

          <button
            type="button"
            data-testid="stress-preset-custom"
            aria-pressed={scenario === 'custom'}
            onClick={() => handleSelectPreset('custom')}
            className={`btn-terminal rounded-sm border px-2.5 py-1 text-xs font-medium ${
              scenario === 'custom'
                ? 'border-accent bg-surface-selected text-text-primary'
                : 'hover-surface border-border bg-surface text-text-secondary hover:text-text-primary'
            }`}
          >
            {t('risk.stress.presets.custom')}
          </button>
        </div>

        {scenario === 'custom' && (
          <form
            onSubmit={handleCustomSubmit}
            data-testid="stress-custom-form"
            className="mt-2.5 grid grid-cols-1 gap-2 border-t border-border pt-2.5 sm:grid-cols-4 sm:items-end"
          >
            <div>
              <label
                htmlFor="stress-equity-input"
                className="block text-[11px] font-medium uppercase tracking-[0.06em] text-text-secondary"
              >
                {t('risk.stress.customInputs.equityLabel')}
              </label>
              <input
                id="stress-equity-input"
                data-testid="stress-equity-input"
                type="text"
                inputMode="decimal"
                value={equityShock}
                onChange={(e) => setEquityShock(e.target.value)}
                className="num-mono mt-1 h-7 w-full rounded-xs border border-border-strong bg-canvas px-2 text-xs text-text-primary focus-visible:outline-2 focus-visible:outline-accent"
              />
            </div>

            <div>
              <label
                htmlFor="stress-crypto-input"
                className="block text-[11px] font-medium uppercase tracking-[0.06em] text-text-secondary"
              >
                {t('risk.stress.customInputs.cryptoLabel')}
              </label>
              <input
                id="stress-crypto-input"
                data-testid="stress-crypto-input"
                type="text"
                inputMode="decimal"
                value={cryptoShock}
                onChange={(e) => setCryptoShock(e.target.value)}
                className="num-mono mt-1 h-7 w-full rounded-xs border border-border-strong bg-canvas px-2 text-xs text-text-primary focus-visible:outline-2 focus-visible:outline-accent"
              />
            </div>

            <div>
              <label
                htmlFor="stress-fx-input"
                className="block text-[11px] font-medium uppercase tracking-[0.06em] text-fx"
              >
                {t('risk.stress.customInputs.fxLabel')}
              </label>
              <input
                id="stress-fx-input"
                data-testid="stress-fx-input"
                type="text"
                inputMode="decimal"
                value={fxShock}
                onChange={(e) => setFxShock(e.target.value)}
                className="num-mono mt-1 h-7 w-full rounded-xs border border-border-strong bg-canvas px-2 text-xs text-text-primary focus-visible:outline-2 focus-visible:outline-accent"
              />
            </div>

            <div>
              <button
                type="submit"
                data-testid="stress-run-custom-btn"
                disabled={loading || !portfolioId}
                className="btn-terminal h-7 w-full rounded-sm border border-accent bg-accent-tint px-3 text-xs font-semibold text-text-primary hover:bg-accent/25 disabled:cursor-not-allowed disabled:text-text-disabled"
              >
                {t('risk.stress.customInputs.runCustom')}
              </button>
            </div>
          </form>
        )}

        {customValidationError && (
          <p
            role="alert"
            data-testid="stress-custom-error"
            className="mt-2 rounded-xs border border-down/40 bg-down-tint px-2.5 py-1 text-xs text-down"
          >
            {customValidationError}
          </p>
        )}
      </div>

      {error && (
        <div
          role="alert"
          data-testid="stress-error-banner"
          className="m-3 flex items-center justify-between gap-3 rounded-xs border border-down/40 bg-down-tint px-3 py-1.5 text-xs text-down"
        >
          <span>{formatErrorText(error, t)}</span>
          <button
            type="button"
            data-testid="stress-retry-btn"
            onClick={() => {
              if (portfolioId && scenario !== 'custom') {
                void executeStressTest(portfolioId, scenario);
              }
            }}
            className="btn-terminal shrink-0 rounded-xs border border-down/50 bg-surface px-2.5 py-1 text-xs font-medium text-text-primary hover:bg-surface-hover"
          >
            {t('risk.stress.retry')}
          </button>
        </div>
      )}

      {loading && !result && (
        <div
          aria-busy="true"
          aria-label={t('risk.stress.loading')}
          data-testid="stress-loading-skeleton"
          className="space-y-2 p-3"
        >
          <div className="grid grid-cols-5 gap-2">
            {Array.from({ length: 5 }, (_, idx) => (
              <div key={idx} className="h-12 animate-pulse rounded-xs bg-surface-hover" />
            ))}
          </div>
          <div className="h-8 animate-pulse rounded-xs bg-surface-hover" />
          <div className="h-8 animate-pulse rounded-xs bg-surface-hover" />
        </div>
      )}

      {result && (
        <>
          {/* Summary KPI Strip */}
          <div
            data-testid="stress-kpi-strip"
            className="grid grid-cols-2 divide-x divide-y divide-border border-b border-border bg-canvas/40 sm:grid-cols-5 sm:divide-y-0"
          >
            <div className="px-3 py-2">
              <div className="text-[11px] font-medium uppercase tracking-[0.06em] text-text-secondary">
                {t('risk.stress.kpi.currentValue')}
              </div>
              <div
                data-testid="stress-kpi-current"
                className="num-mono mt-0.5 text-[16px] font-semibold text-text-primary"
              >
                {formatCurrencyAmount(result.current_total_value_base, '', lang)}{' '}
                <span className="text-[11px] font-normal text-text-muted">{displayCurrency}</span>
              </div>
            </div>

            <div className="px-3 py-2">
              <div className="text-[11px] font-medium uppercase tracking-[0.06em] text-text-secondary">
                {t('risk.stress.kpi.stressedValue')}
              </div>
              <div
                data-testid="stress-kpi-stressed"
                className="num-mono mt-0.5 text-[16px] font-semibold text-text-primary"
              >
                {formatCurrencyAmount(result.stressed_total_value_base, '', lang)}{' '}
                <span className="text-[11px] font-normal text-text-muted">{displayCurrency}</span>
              </div>
            </div>

            <div className="px-3 py-2">
              <div className="text-[11px] font-medium uppercase tracking-[0.06em] text-text-secondary">
                {t('risk.stress.kpi.assetImpact')}
              </div>
              <div
                data-testid="stress-kpi-asset-impact"
                className={`num-mono mt-0.5 text-[16px] font-semibold ${getSignedColorClass(result.asset_shock_impact_base)}`}
              >
                {formatSignedCurrency(result.asset_shock_impact_base, '', lang)}{' '}
                <span className="text-[11px] font-normal text-text-muted">{displayCurrency}</span>
              </div>
            </div>

            <div className="px-3 py-2">
              <div className="text-[11px] font-medium uppercase tracking-[0.06em] text-text-secondary">
                {t('risk.stress.kpi.fxImpact')}
              </div>
              <div
                data-testid="stress-kpi-fx-impact"
                className="num-mono mt-0.5 text-[16px] font-semibold text-fx"
              >
                {formatSignedCurrency(result.fx_shock_impact_base, '', lang)}{' '}
                <span className="text-[11px] font-normal text-text-muted">{displayCurrency}</span>
              </div>
            </div>

            <div className="px-3 py-2">
              <div className="text-[11px] font-medium uppercase tracking-[0.06em] text-text-secondary">
                {t('risk.stress.kpi.totalImpact')}
              </div>
              <div
                data-testid="stress-kpi-total-impact"
                className={`num-mono mt-0.5 flex flex-wrap items-baseline gap-1.5 text-[16px] font-semibold ${getSignedColorClass(result.total_impact_base)}`}
              >
                <span>{formatSignedCurrency(result.total_impact_base, '', lang)}</span>
                <span className="text-[11px] font-normal text-text-muted">{displayCurrency}</span>
                <span className="text-[12px] font-medium">
                  {formatPercent(result.total_impact_pct, lang)}
                </span>
              </div>
            </div>
          </div>

          {/* Positions Breakdown */}
          {result.positions.length === 0 ? (
            <div className="px-3 py-6 text-center text-xs text-text-secondary">
              {t('risk.stress.emptyPositions')}
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table
                data-testid="stress-positions-table"
                className="w-full min-w-[780px] border-collapse"
              >
                <thead className="bg-surface-elevated">
                  <tr className="h-8 border-b border-border text-[11px] font-medium uppercase tracking-[0.06em] text-text-secondary">
                    <th className="px-3 text-left font-medium">{t('risk.stress.columns.symbol')}</th>
                    <th className="px-2 text-right font-medium">
                      {t('risk.stress.columns.assetShock')}
                    </th>
                    <th className="px-2 text-right font-medium">{t('risk.stress.columns.fxShock')}</th>
                    <th className="px-2 text-right font-medium">
                      {t('risk.stress.columns.currentValue', { currency: displayCurrency })}
                    </th>
                    <th className="px-2 text-right font-medium">
                      {t('risk.stress.columns.stressedValue', { currency: displayCurrency })}
                    </th>
                    <th className="px-2 text-right font-medium">
                      {t('risk.stress.columns.assetImpact')}
                    </th>
                    <th className="px-2 text-right font-medium">
                      {t('risk.stress.columns.fxImpact')}
                    </th>
                    <th className="px-3 text-right font-medium">
                      {t('risk.stress.columns.totalImpact')}
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {result.positions.map((pos) => (
                    <tr
                      key={pos.symbol}
                      data-testid={`stress-row-${pos.symbol}`}
                      className="hover-surface h-8 border-b border-border text-xs last:border-b-0"
                    >
                      <td className="px-3 text-left">
                        <span className="num-mono font-semibold text-text-primary">
                          {pos.symbol}
                        </span>{' '}
                        <span className="num-mono text-[10px] text-text-muted">
                          {t(`portfolio.assetClass.${pos.asset_class}`)} · {pos.currency}
                        </span>
                      </td>
                      <td
                        className={`num-mono px-2 text-right ${getSignedColorClass(pos.applied_asset_shock_pct)}`}
                      >
                        {formatPercent(pos.applied_asset_shock_pct, lang)}
                      </td>
                      <td className="num-mono px-2 text-right text-fx">
                        {formatPercent(pos.applied_fx_shock_pct, lang)}
                      </td>
                      <td className="num-mono px-2 text-right text-text-secondary">
                        {formatCurrencyAmount(pos.current_value_base, '', lang)}
                      </td>
                      <td className="num-mono px-2 text-right font-medium text-text-primary">
                        {formatCurrencyAmount(pos.stressed_value_base, '', lang)}
                      </td>
                      <td
                        className={`num-mono px-2 text-right font-medium ${getSignedColorClass(pos.asset_shock_impact_base)}`}
                      >
                        {formatSignedCurrency(pos.asset_shock_impact_base, '', lang)}
                      </td>
                      <td className="num-mono px-2 text-right font-medium text-fx">
                        {formatSignedCurrency(pos.fx_shock_impact_base, '', lang)}
                      </td>
                      <td className="num-mono px-3 text-right font-medium">
                        <span className={getSignedColorClass(pos.total_impact_base)}>
                          {formatSignedCurrency(pos.total_impact_base, '', lang)}
                        </span>{' '}
                        <span
                          className={`text-[11px] ${getSignedColorClass(pos.total_impact_pct)}`}
                        >
                          {formatPercent(pos.total_impact_pct, lang)}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}
    </section>
  );
}
