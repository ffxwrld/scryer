import { type FormEvent, useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { usePortfolioRisk } from '../hooks/usePortfolioRisk';
import type { ApiErrorState } from '../hooks/usePortfolioSummary';
import { MarketApiError } from '../lib/marketApi';
import { deletePortfolio } from '../lib/riskApi';
import type { TimezoneMode } from '../types/market';
import type { PortfolioSummaryResponse } from '../types/portfolio';
import type { PortfolioListItemDTO } from '../types/risk';
import { CorrelationHeatmap } from './CorrelationHeatmap';
import { CsvImportModal } from './CsvImportModal';
import { PortfolioSelectorBar } from './PortfolioSelectorBar';
import { RiskMetricsGrid } from './RiskMetricsGrid';
import { StressTestLab } from './StressTestLab';
import { TaxAwareRebalancer } from './TaxAwareRebalancer';

export type RiskLabTab = 'overview' | 'stress' | 'rebalance';

export interface RiskLabViewProps {
  portfolios: PortfolioListItemDTO[];
  portfoliosLoading: boolean;
  portfoliosError: ApiErrorState | null;
  activePortfolioId: string | null;
  summary: PortfolioSummaryResponse | null;
  timezoneMode: TimezoneMode;
  onSelectPortfolio: (portfolioId: string) => void;
  onRefreshPortfolios: () => void;
  onPortfolioImported: (portfolioId: string) => void;
  onPortfolioDeleted?: (portfolioId: string) => void;
}

const MAX_SEED = 2_147_483_647;

export function RiskLabView({
  portfolios,
  portfoliosLoading,
  portfoliosError,
  activePortfolioId,
  summary,
  timezoneMode,
  onSelectPortfolio,
  onRefreshPortfolios,
  onPortfolioImported,
  onPortfolioDeleted,
}: RiskLabViewProps) {
  const { t } = useTranslation();

  const [activeTab, setActiveTab] = useState<RiskLabTab>('overview');
  const [importModalOpen, setImportModalOpen] = useState<boolean>(false);
  const [seedInput, setSeedInput] = useState<string>('42');
  const [appliedSeed, setAppliedSeed] = useState<number | null>(42);
  const [seedError, setSeedError] = useState<string | null>(null);
  const [deletingPortfolio, setDeletingPortfolio] = useState<boolean>(false);
  const [deleteError, setDeleteError] = useState<ApiErrorState | null>(null);

  const effectivePortfolioId = activePortfolioId ?? portfolios[0]?.id ?? null;
  const activePortfolio =
    portfolios.find((p) => p.id === effectivePortfolioId) ?? portfolios[0] ?? null;
  const baseCurrency = summary?.base_currency ?? activePortfolio?.base_currency ?? 'PLN';

  const riskState = usePortfolioRisk(effectivePortfolioId, appliedSeed);

  useEffect(() => {
    setDeleteError(null);
  }, [effectivePortfolioId]);

  const handleDeletePortfolio = async (portfolioId: string) => {
    if (deletingPortfolio) {
      return;
    }
    setDeletingPortfolio(true);
    setDeleteError(null);
    try {
      await deletePortfolio(portfolioId);
      setDeletingPortfolio(false);
      if (onPortfolioDeleted) {
        onPortfolioDeleted(portfolioId);
      } else {
        onRefreshPortfolios();
      }
    } catch (err: unknown) {
      setDeletingPortfolio(false);
      if (err instanceof MarketApiError) {
        setDeleteError({ code: err.errorCode, meta: err.meta });
      } else {
        setDeleteError({ code: 'ERR_UNKNOWN', meta: {} });
      }
    }
  };

  const handleApplySeed = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const trimmed = seedInput.trim();
    if (trimmed === '') {
      setSeedError(null);
      setAppliedSeed(null);
      return;
    }
    if (!/^\d+$/.test(trimmed)) {
      setSeedError(t('risk.metrics.invalidSeed'));
      return;
    }
    const parsed = Number(trimmed);
    if (!Number.isSafeInteger(parsed) || parsed < 0 || parsed > MAX_SEED) {
      setSeedError(t('risk.metrics.invalidSeed'));
      return;
    }
    setSeedError(null);
    if (parsed === appliedSeed) {
      riskState.refresh();
    } else {
      setAppliedSeed(parsed);
    }
  };

  return (
    <div
      data-testid="risk-lab-view"
      className="flex min-h-0 flex-1 flex-col overflow-hidden bg-canvas"
    >
      <PortfolioSelectorBar
        portfolios={portfolios}
        activePortfolioId={effectivePortfolioId}
        loading={portfoliosLoading}
        deleting={deletingPortfolio}
        onSelectPortfolio={onSelectPortfolio}
        onOpenImportModal={() => setImportModalOpen(true)}
        onRefreshPortfolios={onRefreshPortfolios}
        onDeletePortfolio={(portfolioId) => {
          void handleDeletePortfolio(portfolioId);
        }}
      />

      {deleteError && (
        <div
          role="alert"
          data-testid="portfolio-delete-error-banner"
          className="flex items-center justify-between border-b border-down/40 bg-down-tint px-3 py-1.5 text-xs text-down"
        >
          <span>{t(`errors.${deleteError.code}`, { defaultValue: t('errors.ERR_UNKNOWN') })}</span>
          <button
            type="button"
            onClick={() => setDeleteError(null)}
            className="btn-terminal rounded-xs border border-down/50 bg-surface px-2 py-0.5 text-xs font-medium text-text-primary"
          >
            {t('risk.selector.deleteDismissBtn')}
          </button>
        </div>
      )}

      {portfoliosError && (
        <div
          role="alert"
          data-testid="portfolios-error-banner"
          className="flex items-center justify-between border-b border-down/40 bg-down-tint px-3 py-1.5 text-xs text-down"
        >
          <span>{t(`errors.${portfoliosError.code}`, { defaultValue: t('errors.ERR_UNKNOWN') })}</span>
          <button
            type="button"
            onClick={onRefreshPortfolios}
            className="btn-terminal rounded-xs border border-down/50 bg-surface px-2 py-0.5 text-xs font-medium text-text-primary"
          >
            {t('portfolio.retry')}
          </button>
        </div>
      )}

      {/* Sub-Tabs Bar (0ms tab switches) */}
      <div
        role="tablist"
        aria-label={t('risk.tabsAriaLabel')}
        className="flex shrink-0 items-center gap-1 border-b border-border bg-surface px-3"
      >
        {(
          [
            { id: 'overview', labelKey: 'risk.tabs.overview' },
            { id: 'stress', labelKey: 'risk.tabs.stress' },
            { id: 'rebalance', labelKey: 'risk.tabs.rebalance' },
          ] as const
        ).map((tab) => {
          const isSelected = activeTab === tab.id;
          return (
            <button
              key={tab.id}
              type="button"
              role="tab"
              aria-selected={isSelected}
              data-testid={`risk-tab-${tab.id}`}
              onClick={() => setActiveTab(tab.id)}
              className={`h-9 border-b-2 px-3 text-xs font-semibold ${
                isSelected
                  ? 'border-accent bg-surface-selected text-text-primary'
                  : 'hover-surface border-transparent text-text-secondary hover:text-text-primary'
              }`}
            >
              {t(tab.labelKey)}
            </button>
          );
        })}
      </div>

      {/* Tab Content */}
      <div className="min-h-0 flex-1 overflow-y-auto">
        {activeTab === 'overview' && (
          <div>
            <RiskMetricsGrid
              risk={riskState.data}
              loading={riskState.loading}
              error={riskState.error}
              timezoneMode={timezoneMode}
              seedInput={seedInput}
              seedError={seedError}
              onSeedInputChange={setSeedInput}
              onApplySeed={handleApplySeed}
              onRefresh={riskState.refresh}
            />
            <CorrelationHeatmap
              correlation={riskState.data?.correlation_matrix ?? null}
              baseCurrency={riskState.data?.base_currency ?? baseCurrency}
              loading={riskState.loading}
            />
          </div>
        )}

        {activeTab === 'stress' && (
          <StressTestLab portfolioId={effectivePortfolioId} baseCurrency={baseCurrency} />
        )}

        {activeTab === 'rebalance' && (
          <TaxAwareRebalancer
            portfolioId={effectivePortfolioId}
            summary={summary}
            baseCurrency={baseCurrency}
          />
        )}
      </div>

      <CsvImportModal
        open={importModalOpen}
        timezoneMode={timezoneMode}
        onClose={() => setImportModalOpen(false)}
        onImported={(newPortfolioId) => {
          onPortfolioImported(newPortfolioId);
        }}
      />
    </div>
  );
}
