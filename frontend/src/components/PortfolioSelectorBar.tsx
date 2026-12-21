import { FileUp, RefreshCw } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { normalizeLocale } from '../lib/formatters';
import type { PortfolioListItemDTO } from '../types/risk';

export interface PortfolioSelectorBarProps {
  portfolios: PortfolioListItemDTO[];
  activePortfolioId: string | null;
  loading: boolean;
  onSelectPortfolio: (portfolioId: string) => void;
  onOpenImportModal: () => void;
  onRefreshPortfolios: () => void;
}

export function PortfolioSelectorBar({
  portfolios,
  activePortfolioId,
  loading,
  onSelectPortfolio,
  onOpenImportModal,
  onRefreshPortfolios,
}: PortfolioSelectorBarProps) {
  const { t, i18n } = useTranslation();
  const bcp47 = normalizeLocale(i18n.language);
  const intFmt = new Intl.NumberFormat(bcp47);

  const activePortfolio =
    portfolios.find((p) => p.id === activePortfolioId) ?? portfolios[0] ?? null;

  return (
    <div
      data-testid="portfolio-selector-bar"
      className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-border bg-surface-elevated px-3 py-2"
    >
      <div className="flex min-w-0 flex-wrap items-center gap-2">
        <label
          htmlFor="risk-portfolio-select"
          className="text-[11px] font-medium uppercase tracking-[0.06em] text-text-secondary"
        >
          {t('risk.selector.label')}
        </label>

        {loading && portfolios.length === 0 ? (
          <div
            aria-busy="true"
            className="h-7 w-56 animate-pulse rounded-xs border border-border bg-surface-hover"
          />
        ) : (
          <select
            id="risk-portfolio-select"
            data-testid="portfolio-select"
            aria-label={t('risk.selector.selectAria')}
            value={activePortfolio?.id ?? ''}
            onChange={(e) => {
              if (e.target.value) {
                onSelectPortfolio(e.target.value);
              }
            }}
            disabled={portfolios.length === 0}
            className="h-7 min-w-[210px] max-w-[340px] rounded-xs border border-border-strong bg-canvas px-2 text-xs font-medium text-text-primary focus-visible:outline-2 focus-visible:outline-accent disabled:cursor-not-allowed disabled:text-text-disabled"
          >
            {portfolios.length === 0 ? (
              <option value="">{t('risk.selector.empty')}</option>
            ) : (
              portfolios.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.name} ({t(`risk.selector.brokers.${item.source_broker}`)})
                </option>
              ))
            )}
          </select>
        )}

        {activePortfolio && (
          <div className="flex items-center gap-1.5">
            <span
              data-testid="portfolio-broker-badge"
              className="num-mono rounded-xs border border-border bg-canvas px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-[0.06em] text-accent"
            >
              {t(`risk.selector.brokers.${activePortfolio.source_broker}`)}
            </span>
            <span className="num-mono rounded-xs border border-border bg-canvas px-1.5 py-0.5 text-[10px] font-medium uppercase tracking-[0.06em] text-text-secondary">
              {t('portfolio.baseBadge', { currency: activePortfolio.base_currency })}
            </span>
            <span className="num-mono text-[11px] text-text-muted">
              {t('risk.selector.txCount', { value: intFmt.format(activePortfolio.transaction_count) })}
            </span>
          </div>
        )}
      </div>

      <div className="flex shrink-0 items-center gap-2">
        <button
          type="button"
          data-testid="refresh-portfolios-btn"
          onClick={onRefreshPortfolios}
          aria-label={t('risk.selector.refreshBtn')}
          title={t('risk.selector.refreshBtn')}
          className="btn-terminal hover-surface inline-flex h-7 items-center gap-1.5 rounded-sm border border-border bg-surface px-2.5 text-xs font-medium text-text-secondary hover:text-text-primary"
        >
          <RefreshCw size={13} strokeWidth={1.75} aria-hidden="true" />
          <span className="hidden sm:inline">{t('risk.selector.refreshBtn')}</span>
        </button>

        <button
          type="button"
          data-testid="open-csv-import-btn"
          onClick={onOpenImportModal}
          className="btn-terminal inline-flex h-7 items-center gap-1.5 rounded-sm border border-accent bg-accent-tint px-2.5 text-xs font-semibold text-text-primary hover:bg-accent/25"
        >
          <FileUp size={13} strokeWidth={1.75} aria-hidden="true" />
          <span>{t('risk.selector.importCsvBtn')}</span>
        </button>
      </div>
    </div>
  );
}
