import { Plus, ShieldCheck, Trash2 } from 'lucide-react';
import { type FormEvent, useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import type { ApiErrorState } from '../hooks/usePortfolioSummary';
import {
  formatCurrencyAmount,
  formatPercent,
  formatPrice,
  signOfDecimalString,
} from '../lib/formatters';
import { MarketApiError } from '../lib/marketApi';
import { runRebalance } from '../lib/riskApi';
import type { PortfolioSummaryResponse } from '../types/portfolio';
import type { RebalanceResponse } from '../types/risk';

export interface TaxAwareRebalancerProps {
  portfolioId: string | null;
  summary: PortfolioSummaryResponse | null;
  baseCurrency: string;
}

const SYMBOL_RE = /^[A-Z0-9][A-Z0-9.-]{0,19}$/;
const POSITIVE_DEC_RE = /^\d+(?:\.\d{1,2})?$/;

function normalizeDecimalInput(raw: string): string {
  return raw.trim().replace(/\s+/g, '').replace(',', '.');
}

function parseScaledBigInt(raw: string, scale = 2): bigint | null {
  const norm = normalizeDecimalInput(raw);
  const re = new RegExp(`^(\\d+)(?:\\.(\\d{1,${scale}}))?$`);
  const match = re.exec(norm);
  if (!match) {
    return null;
  }
  const intPart = match[1] ?? '0';
  const fracPart = (match[2] ?? '').padEnd(scale, '0');
  return BigInt(`${intPart}${fracPart}`);
}

function formatBasisPointsAsPercentString(bp: bigint): string {
  const neg = bp < 0n;
  const abs = neg ? -bp : bp;
  const intPart = abs / 100n;
  const fracPart = (abs % 100n).toString().padStart(2, '0');
  return `${neg ? '-' : ''}${intPart.toString()}.${fracPart}`;
}

function buildEqualWeights(symbols: string[]): Record<string, string> {
  if (symbols.length === 0) {
    return {};
  }
  const count = BigInt(symbols.length);
  const baseShare = 10000n / count;
  const remainder = Number(10000n % count);
  const out: Record<string, string> = {};
  symbols.forEach((sym, idx) => {
    const bp = baseShare + (idx < remainder ? 1n : 0n);
    out[sym] = formatBasisPointsAsPercentString(bp);
  });
  return out;
}

function buildCurrentWeights(summary: PortfolioSummaryResponse | null): Record<string, string> {
  if (!summary || summary.positions.length === 0) {
    return {};
  }
  const out: Record<string, string> = {};
  let sumBp = 0n;
  const symbols: string[] = [];

  for (const pos of summary.positions) {
    const bp = parseScaledBigInt(pos.weight_pct, 2) ?? 0n;
    out[pos.symbol] = formatBasisPointsAsPercentString(bp);
    sumBp += bp;
    symbols.push(pos.symbol);
  }

  const diff = 10000n - sumBp;
  const firstSym = symbols[0];
  if (diff !== 0n && firstSym) {
    const firstBp = parseScaledBigInt(out[firstSym] ?? '0', 2) ?? 0n;
    const adjusted = firstBp + diff;
    if (adjusted >= 0n) {
      out[firstSym] = formatBasisPointsAsPercentString(adjusted);
    }
  }
  return out;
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

function getDriftColorClass(drift: string): string {
  const sign = signOfDecimalString(drift);
  if (sign === -1) return 'text-fx';
  if (sign === 1) return 'text-stale';
  return 'text-up';
}

export function TaxAwareRebalancer({
  portfolioId,
  summary,
  baseCurrency,
}: TaxAwareRebalancerProps) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language;

  const [depositInput, setDepositInput] = useState<string>('10000.00');
  const [weights, setWeights] = useState<Record<string, string>>(() =>
    buildCurrentWeights(summary),
  );
  const [newSymbolInput, setNewSymbolInput] = useState<string>('');
  const [result, setResult] = useState<RebalanceResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(false);
  const [error, setError] = useState<ApiErrorState | null>(null);

  const lastInitKeyRef = useRef<string | null>(null);
  const controllerRef = useRef<AbortController | null>(null);

  const heldSymbols = useMemo(
    () => new Set((summary?.positions ?? []).map((p) => p.symbol)),
    [summary],
  );

  useEffect(() => {
    const initKey = `${portfolioId ?? 'none'}:${(summary?.positions ?? []).map((p) => p.symbol).join(',')}`;
    if (lastInitKeyRef.current !== initKey) {
      lastInitKeyRef.current = initKey;
      setWeights(buildCurrentWeights(summary));
      setResult(null);
      setError(null);
    }
  }, [portfolioId, summary]);

  useEffect(() => {
    return () => {
      controllerRef.current?.abort();
    };
  }, []);

  const orderedSymbols = useMemo(() => Object.keys(weights), [weights]);

  const weightValidation = useMemo(() => {
    if (orderedSymbols.length === 0) {
      return { sumBp: 0n, hasInvalidEntry: true, isExact100: false };
    }
    let sumBp = 0n;
    let hasInvalidEntry = false;
    for (const sym of orderedSymbols) {
      const bp = parseScaledBigInt(weights[sym] ?? '', 2);
      if (bp === null || bp < 0n) {
        hasInvalidEntry = true;
      } else {
        sumBp += bp;
      }
    }
    return {
      sumBp,
      hasInvalidEntry,
      isExact100: !hasInvalidEntry && sumBp === 10000n,
    };
  }, [orderedSymbols, weights]);

  const depositValidation = useMemo(() => {
    const norm = normalizeDecimalInput(depositInput);
    if (!POSITIVE_DEC_RE.test(norm)) {
      return { valid: false, normalized: norm };
    }
    const cents = parseScaledBigInt(norm, 2);
    return {
      valid: cents !== null && cents >= 1n,
      normalized: norm,
    };
  }, [depositInput]);

  const handleAddSymbol = () => {
    const candidate = newSymbolInput.trim().toUpperCase();
    if (!SYMBOL_RE.test(candidate)) {
      return;
    }
    if (Object.prototype.hasOwnProperty.call(weights, candidate)) {
      setNewSymbolInput('');
      return;
    }
    setWeights((prev) => ({
      ...prev,
      [candidate]: '0.00',
    }));
    setNewSymbolInput('');
  };

  const handleRemoveSymbol = (symbol: string) => {
    setWeights((prev) => {
      const next = { ...prev };
      delete next[symbol];
      return next;
    });
  };

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!portfolioId || !depositValidation.valid || !weightValidation.isExact100) {
      return;
    }

    controllerRef.current?.abort();
    const controller = new AbortController();
    controllerRef.current = controller;

    setLoading(true);
    setError(null);

    const payloadWeights: Record<string, string> = {};
    for (const sym of orderedSymbols) {
      payloadWeights[sym] = normalizeDecimalInput(weights[sym] ?? '0');
    }

    try {
      const res = await runRebalance(
        portfolioId,
        {
          new_deposit_base: depositValidation.normalized,
          target_weights: payloadWeights,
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
  };

  const displayCurrency = result?.base_currency ?? summary?.base_currency ?? baseCurrency;
  const diffBp = weightValidation.sumBp - 10000n;
  const sumStr = formatBasisPointsAsPercentString(weightValidation.sumBp);
  const diffStr = formatBasisPointsAsPercentString(diffBp);

  return (
    <section
      aria-label={t('risk.rebalance.title')}
      data-testid="tax-aware-rebalancer"
      className="flex flex-col bg-surface"
    >
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border bg-surface-elevated px-3 py-2.5">
        <div>
          <h3 className="text-[13px] font-semibold leading-[1.25] text-text-primary">
            {t('risk.rebalance.title')}
          </h3>
          <p className="text-[11px] text-text-secondary">{t('risk.rebalance.subtitle')}</p>
        </div>

        <span
          data-testid="rebalance-zero-tax-badge"
          className="inline-flex items-center gap-1.5 rounded-xs border border-up/40 bg-up-tint px-2 py-0.5 text-[11px] font-semibold text-up"
        >
          <ShieldCheck size={13} strokeWidth={1.75} aria-hidden="true" />
          <span>{t('risk.rebalance.zeroTaxBadge')}</span>
        </span>
      </div>

      {/* Controls Form */}
      <form
        onSubmit={handleSubmit}
        data-testid="rebalance-form"
        className="border-b border-border bg-canvas/30 p-3"
      >
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div className="flex flex-wrap items-end gap-3">
            <div>
              <label
                htmlFor="rebalance-deposit-input"
                className="block text-[11px] font-medium uppercase tracking-[0.06em] text-text-secondary"
              >
                {t('risk.rebalance.depositLabel', { currency: displayCurrency })}
              </label>
              <input
                id="rebalance-deposit-input"
                data-testid="rebalance-deposit-input"
                type="text"
                inputMode="decimal"
                value={depositInput}
                onChange={(e) => setDepositInput(e.target.value)}
                className="num-mono mt-1 h-8 w-44 rounded-xs border border-border-strong bg-canvas px-2.5 text-xs font-medium text-text-primary focus-visible:outline-2 focus-visible:outline-accent"
              />
            </div>

            <div className="flex items-center gap-1.5">
              <button
                type="button"
                data-testid="rebalance-equal-weights-btn"
                onClick={() => setWeights(buildEqualWeights(orderedSymbols))}
                disabled={orderedSymbols.length === 0}
                className="btn-terminal hover-surface h-8 rounded-sm border border-border bg-surface px-2.5 text-xs font-medium text-text-secondary hover:text-text-primary disabled:cursor-not-allowed disabled:text-text-disabled"
              >
                {t('risk.rebalance.equalWeightsBtn')}
              </button>
              <button
                type="button"
                data-testid="rebalance-current-weights-btn"
                onClick={() => setWeights(buildCurrentWeights(summary))}
                disabled={!summary || summary.positions.length === 0}
                className="btn-terminal hover-surface h-8 rounded-sm border border-border bg-surface px-2.5 text-xs font-medium text-text-secondary hover:text-text-primary disabled:cursor-not-allowed disabled:text-text-disabled"
              >
                {t('risk.rebalance.currentWeightsBtn')}
              </button>
            </div>

            <div className="flex items-end gap-1.5">
              <input
                type="text"
                data-testid="rebalance-add-symbol-input"
                value={newSymbolInput}
                onChange={(e) => setNewSymbolInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') {
                    e.preventDefault();
                    handleAddSymbol();
                  }
                }}
                placeholder={t('risk.rebalance.addSymbolPlaceholder')}
                aria-label={t('risk.rebalance.addSymbolPlaceholder')}
                className="num-mono h-8 w-36 rounded-xs border border-border-strong bg-canvas px-2 text-xs uppercase text-text-primary placeholder:normal-case placeholder:text-text-muted focus-visible:outline-2 focus-visible:outline-accent"
              />
              <button
                type="button"
                data-testid="rebalance-add-symbol-btn"
                onClick={handleAddSymbol}
                className="btn-terminal hover-surface inline-flex h-8 items-center gap-1 rounded-sm border border-border bg-surface px-2.5 text-xs font-medium text-text-primary"
              >
                <Plus size={13} strokeWidth={1.75} aria-hidden="true" />
                <span>{t('risk.rebalance.addSymbolBtn')}</span>
              </button>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-3">
            <div className="flex items-center gap-2 text-xs">
              <span className="text-[11px] font-medium uppercase tracking-[0.06em] text-text-secondary">
                {t('risk.rebalance.targetSumLabel')}:
              </span>
              <span
                data-testid="rebalance-weight-sum"
                className={`num-mono rounded-xs border px-2 py-0.5 font-semibold ${
                  weightValidation.isExact100
                    ? 'border-up/40 bg-up-tint text-up'
                    : 'border-down/40 bg-down-tint text-down'
                }`}
              >
                {formatPrice(sumStr, lang, 2)}% ·{' '}
                {weightValidation.isExact100
                  ? t('risk.rebalance.targetSumValid')
                  : t('risk.rebalance.targetSumInvalid', {
                      diff: formatPercent(diffStr, lang).replace('%', ''),
                    })}
              </span>
            </div>

            <button
              type="submit"
              data-testid="rebalance-submit-btn"
              disabled={
                loading ||
                !portfolioId ||
                !depositValidation.valid ||
                !weightValidation.isExact100
              }
              className="btn-terminal h-8 rounded-sm border border-accent bg-accent-tint px-3.5 text-xs font-semibold text-text-primary hover:bg-accent/25 disabled:cursor-not-allowed disabled:border-border disabled:bg-surface disabled:text-text-disabled"
            >
              {loading ? t('risk.rebalance.calculating') : t('risk.rebalance.submitBtn')}
            </button>
          </div>
        </div>

        {!depositValidation.valid && (
          <p
            role="alert"
            data-testid="rebalance-deposit-error"
            className="mt-2 text-xs text-down"
          >
            {t('risk.rebalance.invalidDepositHint', { currency: displayCurrency })}
          </p>
        )}

        {/* Editable Target Weights Grid */}
        {orderedSymbols.length === 0 ? (
          <div className="mt-3 rounded-xs border border-border bg-surface px-3 py-4 text-center">
            <p className="text-xs font-semibold text-text-primary">
              {t('risk.rebalance.noHoldingsTitle')}
            </p>
            <p className="mt-0.5 text-xs text-text-secondary">
              {t('risk.rebalance.noHoldingsHint')}
            </p>
          </div>
        ) : (
          <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-6">
            {orderedSymbols.map((sym) => {
              const currentPos = summary?.positions.find((p) => p.symbol === sym);
              const isHeld = heldSymbols.has(sym);
              return (
                <div
                  key={sym}
                  className="flex flex-col gap-1 rounded-xs border border-border bg-surface p-2"
                >
                  <div className="flex items-center justify-between gap-1">
                    <span className="num-mono text-xs font-semibold text-text-primary">
                      {sym}
                    </span>
                    <div className="flex items-center gap-1">
                      <span className="num-mono text-[10px] text-text-muted">
                        {currentPos ? `${formatPrice(currentPos.weight_pct, lang, 2)}%` : '0%'}
                      </span>
                      {!isHeld && (
                        <button
                          type="button"
                          onClick={() => handleRemoveSymbol(sym)}
                          aria-label={t('risk.rebalance.removeSymbolAria', { symbol: sym })}
                          className="text-text-muted hover:text-down"
                        >
                          <Trash2 size={12} strokeWidth={1.75} aria-hidden="true" />
                        </button>
                      )}
                    </div>
                  </div>
                  <div className="relative flex items-center">
                    <input
                      type="text"
                      inputMode="decimal"
                      data-testid={`rebalance-weight-input-${sym}`}
                      aria-label={`${sym} ${t('risk.rebalance.columns.targetWeight')}`}
                      value={weights[sym] ?? '0.00'}
                      onChange={(e) =>
                        setWeights((prev) => ({
                          ...prev,
                          [sym]: e.target.value,
                        }))
                      }
                      className="num-mono h-7 w-full rounded-xs border border-border-strong bg-canvas pl-2 pr-6 text-right text-xs text-text-primary focus-visible:outline-2 focus-visible:outline-accent"
                    />
                    <span className="num-mono pointer-events-none absolute right-2 text-[11px] text-text-muted">
                      %
                    </span>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </form>

      {error && (
        <div
          role="alert"
          data-testid="rebalance-error-banner"
          className="m-3 flex items-center justify-between gap-3 rounded-xs border border-down/40 bg-down-tint px-3 py-1.5 text-xs text-down"
        >
          <span>{formatErrorText(error, t)}</span>
        </div>
      )}

      {!result && !error && (
        <div className="px-3 py-6 text-center text-xs text-text-secondary">
          {t('risk.rebalance.emptyHint')}
        </div>
      )}

      {result && (
        <>
          {/* Result Summary Strip */}
          <div
            data-testid="rebalance-kpi-strip"
            className="grid grid-cols-2 divide-x divide-y divide-border border-b border-border bg-canvas/40 sm:grid-cols-5 sm:divide-y-0"
          >
            <div className="px-3 py-2">
              <div className="text-[11px] font-medium uppercase tracking-[0.06em] text-text-secondary">
                {t('risk.rebalance.kpi.currentTotal')}
              </div>
              <div className="num-mono mt-0.5 text-[15px] font-semibold text-text-primary">
                {formatCurrencyAmount(result.current_total_value_base, '', lang)}{' '}
                <span className="text-[11px] font-normal text-text-muted">{displayCurrency}</span>
              </div>
            </div>

            <div className="px-3 py-2">
              <div className="text-[11px] font-medium uppercase tracking-[0.06em] text-text-secondary">
                {t('risk.rebalance.kpi.newDeposit')}
              </div>
              <div className="num-mono mt-0.5 text-[15px] font-semibold text-accent">
                {formatCurrencyAmount(result.new_deposit_base, '', lang)}{' '}
                <span className="text-[11px] font-normal text-text-muted">{displayCurrency}</span>
              </div>
            </div>

            <div className="px-3 py-2">
              <div className="text-[11px] font-medium uppercase tracking-[0.06em] text-text-secondary">
                {t('risk.rebalance.kpi.postTotal')}
              </div>
              <div className="num-mono mt-0.5 text-[15px] font-semibold text-text-primary">
                {formatCurrencyAmount(result.post_total_value_base, '', lang)}{' '}
                <span className="text-[11px] font-normal text-text-muted">{displayCurrency}</span>
              </div>
            </div>

            <div className="px-3 py-2">
              <div className="text-[11px] font-medium uppercase tracking-[0.06em] text-text-secondary">
                {t('risk.rebalance.kpi.allocatedTotal')}
              </div>
              <div
                data-testid="rebalance-kpi-allocated"
                className="num-mono mt-0.5 text-[15px] font-semibold text-up"
              >
                {formatCurrencyAmount(result.allocated_total_base, '', lang)}{' '}
                <span className="text-[11px] font-normal text-text-muted">{displayCurrency}</span>
              </div>
            </div>

            <div className="px-3 py-2">
              <div className="text-[11px] font-medium uppercase tracking-[0.06em] text-text-secondary">
                {t('risk.rebalance.kpi.taxEvents')}
              </div>
              <div
                data-testid="rebalance-kpi-tax-events"
                className="num-mono mt-0.5 text-[15px] font-semibold text-up"
              >
                {result.tax_events_count}
              </div>
            </div>
          </div>

          {/* Allocation Orders Table */}
          <div className="overflow-x-auto">
            <table
              data-testid="rebalance-allocations-table"
              className="w-full min-w-[780px] border-collapse"
            >
              <thead className="bg-surface-elevated">
                <tr className="h-8 border-b border-border text-[11px] font-medium uppercase tracking-[0.06em] text-text-secondary">
                  <th className="px-3 text-left font-medium">
                    {t('risk.rebalance.columns.symbol')}
                  </th>
                  <th className="px-2 text-right font-medium">
                    {t('risk.rebalance.columns.currentValue', { currency: displayCurrency })}
                  </th>
                  <th className="px-2 text-right font-medium">
                    {t('risk.rebalance.columns.currentWeight')}
                  </th>
                  <th className="px-2 text-right font-medium">
                    {t('risk.rebalance.columns.targetWeight')}
                  </th>
                  <th className="px-2 text-right font-medium">
                    {t('risk.rebalance.columns.buyAmount', { currency: displayCurrency })}
                  </th>
                  <th className="px-2 text-right font-medium">
                    {t('risk.rebalance.columns.postValue', { currency: displayCurrency })}
                  </th>
                  <th className="px-2 text-right font-medium">
                    {t('risk.rebalance.columns.postWeight')}
                  </th>
                  <th className="px-3 text-right font-medium">
                    {t('risk.rebalance.columns.drift')}
                  </th>
                </tr>
              </thead>
              <tbody>
                {result.allocations.map((row) => {
                  const hasBuy = signOfDecimalString(row.buy_amount_base) === 1;
                  return (
                    <tr
                      key={row.symbol}
                      data-testid={`rebalance-row-${row.symbol}`}
                      className="hover-surface h-8 border-b border-border text-xs last:border-b-0"
                    >
                      <td className="num-mono px-3 text-left font-semibold text-text-primary">
                        {row.symbol}
                      </td>
                      <td className="num-mono px-2 text-right text-text-secondary">
                        {formatCurrencyAmount(row.current_value_base, '', lang)}
                      </td>
                      <td className="num-mono px-2 text-right text-text-secondary">
                        {formatPrice(row.current_weight_pct, lang, 2)}%
                      </td>
                      <td className="num-mono px-2 text-right text-text-primary">
                        {formatPrice(row.target_weight_pct, lang, 2)}%
                      </td>
                      <td
                        data-testid={`rebalance-buy-${row.symbol}`}
                        className={`num-mono px-2 text-right font-semibold ${
                          hasBuy ? 'text-up' : 'text-text-muted'
                        }`}
                      >
                        {formatCurrencyAmount(row.buy_amount_base, '', lang)}
                      </td>
                      <td className="num-mono px-2 text-right font-medium text-text-primary">
                        {formatCurrencyAmount(row.post_value_base, '', lang)}
                      </td>
                      <td className="num-mono px-2 text-right text-text-primary">
                        {formatPrice(row.post_weight_pct, lang, 2)}%
                      </td>
                      <td className="num-mono px-3 text-right">
                        <span className={getDriftColorClass(row.drift_before_pct)}>
                          {formatPercent(row.drift_before_pct, lang)}
                        </span>
                        <span className="mx-1 text-text-muted">→</span>
                        <span className={getDriftColorClass(row.drift_after_pct)}>
                          {formatPercent(row.drift_after_pct, lang)}
                        </span>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </>
      )}
    </section>
  );
}
