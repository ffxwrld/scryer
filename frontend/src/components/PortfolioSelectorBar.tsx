import { FileUp, RefreshCw, Trash2 } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { normalizeLocale } from '../lib/formatters';
import type { PortfolioListItemDTO } from '../types/risk';

export interface PortfolioSelectorBarProps {
  portfolios: PortfolioListItemDTO[];
  activePortfolioId: string | null;
  loading: boolean;
  deleting?: boolean;
  onSelectPortfolio: (portfolioId: string) => void;
  onOpenImportModal: () => void;
  onRefreshPortfolios: () => void;
  onDeletePortfolio?: (portfolioId: string) => void;
}

export function PortfolioSelectorBar({
  portfolios,
  activePortfolioId,
  loading,
  deleting = false,
  onSelectPortfolio,
  onOpenImportModal,
  onRefreshPortfolios,
  onDeletePortfolio,
}: PortfolioSelectorBarProps) {
  const { t, i18n } = useTranslation();
  const bcp47 = normalizeLocale(i18n.language);
  const intFmt = new Intl.NumberFormat(bcp47);

  const [confirmingDeleteId, setConfirmingDeleteId] = useState<string | null>(null);

  const activePortfolio =
    portfolios.find((p) => p.id === activePortfolioId) ?? portfolios[0] ?? null;

  const canDelete = Boolean(
    activePortfolio &&
      !activePortfolio.is_demo &&
      activePortfolio.is_owned_by_current_user &&
      onDeletePortfolio,
  );
  const isConfirmingDelete =
    canDelete && activePortfolio !== null && confirmingDeleteId === activePortfolio.id;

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
                setConfirmingDeleteId(null);
                onSelectPortfolio(e.target.value);
              }
            }}
            disabled={portfolios.length === 0 || deleting}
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

      <div className="flex shrink-0 flex-wrap items-center gap-2">
        {canDelete && activePortfolio && (
          isConfirmingDelete ? (
            <div
              data-testid="delete-portfolio-confirm-group"
              className="inline-flex items-center gap-1.5 rounded-sm border border-down/40 bg-down-tint px-2 py-0.5"
            >
              <span className="text-[11px] font-medium text-down">
                {t('risk.selector.deleteConfirmPrompt')}
              </span>
              <button
                type="button"
                data-testid="confirm-delete-portfolio-btn"
                disabled={deleting}
                onClick={() => {
                  setConfirmingDeleteId(null);
                  onDeletePortfolio?.(activePortfolio.id);
                }}
                className="btn-terminal h-6 rounded-xs border border-down bg-down/20 px-2 text-[11px] font-semibold text-text-primary hover:bg-down/30 disabled:cursor-not-allowed disabled:text-text-disabled"
              >
                {deleting ? t('risk.selector.deletingBtn') : t('risk.selector.deleteConfirmBtn')}
              </button>
              <button
                type="button"
                data-testid="cancel-delete-portfolio-btn"
                disabled={deleting}
                onClick={() => setConfirmingDeleteId(null)}
                className="btn-terminal hover-surface h-6 rounded-xs border border-border bg-surface px-2 text-[11px] font-medium text-text-secondary hover:text-text-primary disabled:cursor-not-allowed disabled:text-text-disabled"
              >
                {t('risk.selector.deleteCancelBtn')}
              </button>
            </div>
          ) : (
            <button
              type="button"
              data-testid="delete-portfolio-btn"
              disabled={deleting}
              onClick={() => setConfirmingDeleteId(activePortfolio.id)}
              aria-label={t('risk.selector.deleteBtn')}
              title={t('risk.selector.deleteBtn')}
              className="btn-terminal inline-flex h-7 items-center gap-1.5 rounded-sm border border-down/40 bg-surface px-2.5 text-xs font-medium text-down hover:bg-down-tint disabled:cursor-not-allowed disabled:border-border disabled:text-text-disabled"
            >
              <Trash2 size={13} strokeWidth={1.75} aria-hidden="true" />
              <span className="hidden sm:inline">
                {deleting ? t('risk.selector.deletingBtn') : t('risk.selector.deleteBtn')}
              </span>
            </button>
          )
        )}

        <button
          type="button"
          data-testid="refresh-portfolios-btn"
          disabled={deleting}
          onClick={onRefreshPortfolios}
          aria-label={t('risk.selector.refreshBtn')}
          title={t('risk.selector.refreshBtn')}
          className="btn-terminal hover-surface inline-flex h-7 items-center gap-1.5 rounded-sm border border-border bg-surface px-2.5 text-xs font-medium text-text-secondary hover:text-text-primary disabled:cursor-not-allowed disabled:text-text-disabled"
        >
          <RefreshCw size={13} strokeWidth={1.75} aria-hidden="true" />
          <span className="hidden sm:inline">{t('risk.selector.refreshBtn')}</span>
        </button>

        <button
          type="button"
          data-testid="open-csv-import-btn"
          disabled={deleting}
          onClick={onOpenImportModal}
          className="btn-terminal inline-flex h-7 items-center gap-1.5 rounded-sm border border-accent bg-accent-tint px-2.5 text-xs font-semibold text-text-primary hover:bg-accent/25 disabled:cursor-not-allowed disabled:border-border disabled:bg-surface disabled:text-text-disabled"
        >
          <FileUp size={13} strokeWidth={1.75} aria-hidden="true" />
          <span>{t('risk.selector.importCsvBtn')}</span>
        </button>
      </div>
    </div>
  );
}
