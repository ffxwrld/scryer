import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { formatPrice } from '../lib/formatters';
import type { CorrelationMatrixDTO } from '../types/risk';

export interface CorrelationHeatmapProps {
  correlation: CorrelationMatrixDTO | null;
  baseCurrency: string;
  loading: boolean;
}

function getCorrelationCellStyle(
  value: string | null,
  isDiagonal: boolean,
): { backgroundColor: string; textClass: string } {
  if (value === null) {
    return { backgroundColor: 'rgba(6, 28, 46, 0.7)', textClass: 'text-text-muted' };
  }
  if (isDiagonal) {
    return { backgroundColor: 'rgba(43, 156, 174, 0.20)', textClass: 'text-text-primary' };
  }
  const numeric = Number(value);
  if (!Number.isFinite(numeric)) {
    return { backgroundColor: 'rgba(6, 28, 46, 0.7)', textClass: 'text-text-muted' };
  }
  const mag = Math.min(1, Math.abs(numeric));
  const alpha = (0.08 + mag * 0.34).toFixed(3);
  if (numeric > 0.05) {
    return {
      backgroundColor: `rgba(34, 197, 139, ${alpha})`,
      textClass: 'text-text-primary',
    };
  }
  if (numeric < -0.05) {
    return {
      backgroundColor: `rgba(239, 83, 80, ${alpha})`,
      textClass: 'text-text-primary',
    };
  }
  return {
    backgroundColor: 'rgba(11, 42, 66, 0.65)',
    textClass: 'text-text-secondary',
  };
}

export function CorrelationHeatmap({
  correlation,
  baseCurrency,
  loading,
}: CorrelationHeatmapProps) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language;
  const [hoveredPair, setHoveredPair] = useState<{
    row: string;
    col: string;
    value: string | null;
  } | null>(null);

  const symbols = correlation?.symbols ?? [];
  const matrix = correlation?.matrix ?? [];

  return (
    <section
      aria-label={t('risk.correlation.title')}
      data-testid="correlation-heatmap-section"
      className="flex flex-col bg-surface"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border bg-surface-elevated px-3 py-2">
        <div>
          <h3 className="text-[13px] font-semibold leading-[1.25] text-text-primary">
            {t('risk.correlation.title')}
          </h3>
          <p className="text-[11px] text-text-secondary">
            {t('risk.correlation.subtitle', { currency: baseCurrency })}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-3 text-[11px]">
          <span
            data-testid="corr-pair-detail"
            className="num-mono rounded-xs border border-border bg-canvas px-2 py-0.5 text-text-primary"
          >
            {hoveredPair
              ? t('risk.correlation.pairDetail', {
                  a: hoveredPair.row,
                  b: hoveredPair.col,
                  value:
                    hoveredPair.value !== null
                      ? formatPrice(hoveredPair.value, lang, 4)
                      : '—',
                })
              : t('risk.correlation.hoverHint')}
          </span>

          <div className="hidden items-center gap-2 text-[10px] text-text-secondary sm:flex">
            <span className="inline-flex items-center gap-1">
              <span className="h-2.5 w-2.5 rounded-xs bg-down/50" aria-hidden="true" />
              {t('risk.correlation.legendNegative')}
            </span>
            <span className="inline-flex items-center gap-1">
              <span className="h-2.5 w-2.5 rounded-xs bg-surface-hover" aria-hidden="true" />
              {t('risk.correlation.legendNeutral')}
            </span>
            <span className="inline-flex items-center gap-1">
              <span className="h-2.5 w-2.5 rounded-xs bg-up/50" aria-hidden="true" />
              {t('risk.correlation.legendPositive')}
            </span>
          </div>
        </div>
      </div>

      {loading && symbols.length === 0 ? (
        <div
          aria-busy="true"
          data-testid="correlation-skeleton"
          className="space-y-1.5 p-3"
        >
          <div className="h-8 animate-pulse rounded-xs bg-surface-hover" />
          <div className="h-8 animate-pulse rounded-xs bg-surface-hover" />
          <div className="h-8 animate-pulse rounded-xs bg-surface-hover" />
        </div>
      ) : symbols.length === 0 ? (
        <div
          data-testid="correlation-empty"
          className="flex flex-col items-center justify-center gap-1 px-4 py-8 text-center"
        >
          <p className="text-xs font-semibold text-text-primary">
            {t('risk.correlation.emptyTitle')}
          </p>
          <p className="max-w-md text-xs text-text-secondary">
            {t('risk.correlation.emptySubtitle')}
          </p>
        </div>
      ) : (
        <div className="overflow-x-auto p-3">
          <table
            data-testid="correlation-matrix-table"
            className="w-full border-collapse border border-border text-xs"
          >
            <thead>
              <tr className="h-8 border-b border-border bg-surface-elevated">
                <th className="border-r border-border px-2.5 text-left text-[11px] font-medium uppercase tracking-[0.06em] text-text-secondary">
                  {t('portfolio.columns.symbol')}
                </th>
                {symbols.map((colSym) => (
                  <th
                    key={colSym}
                    scope="col"
                    className="num-mono border-r border-border px-2 text-right text-[11px] font-semibold text-text-secondary last:border-r-0"
                  >
                    {colSym}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {symbols.map((rowSym, rIdx) => (
                <tr key={rowSym} className="h-9 border-b border-border last:border-b-0">
                  <th
                    scope="row"
                    className="num-mono border-r border-border bg-surface-elevated px-2.5 text-left text-xs font-semibold text-text-primary"
                  >
                    {rowSym}
                  </th>
                  {symbols.map((colSym, cIdx) => {
                    const cellVal = matrix[rIdx]?.[cIdx] ?? null;
                    const isDiag = rIdx === cIdx;
                    const style = getCorrelationCellStyle(cellVal, isDiag);
                    const formattedVal =
                      cellVal !== null ? formatPrice(cellVal, lang, 4) : '—';
                    const pairTitle = t('risk.correlation.pairDetail', {
                      a: rowSym,
                      b: colSym,
                      value: formattedVal,
                    });

                    return (
                      <td
                        key={`${rowSym}-${colSym}`}
                        data-testid={`corr-cell-${rowSym}-${colSym}`}
                        tabIndex={0}
                        title={pairTitle}
                        aria-label={pairTitle}
                        onMouseEnter={() =>
                          setHoveredPair({ row: rowSym, col: colSym, value: cellVal })
                        }
                        onFocus={() =>
                          setHoveredPair({ row: rowSym, col: colSym, value: cellVal })
                        }
                        style={{ backgroundColor: style.backgroundColor }}
                        className={`num-mono border-r border-border px-2 text-right font-medium last:border-r-0 focus-visible:outline-2 focus-visible:outline-accent ${style.textClass}`}
                      >
                        {formattedVal}
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
