import {
  AlertTriangle,
  BrainCircuit,
  ChevronDown,
  ChevronUp,
  ExternalLink,
  Info,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  TrendingDown,
  TrendingUp,
} from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import type { ApiErrorState } from '../hooks/usePortfolioSummary';
import { formatTimestamp } from '../lib/formatters';
import type { TimezoneMode } from '../types/market';
import type {
  ClaimConfidence,
  EvidenceSourceType,
  ResearchBriefResponse,
  ResearchClaimDTO,
} from '../types/research';

export interface AiBriefTabProps {
  activeSymbol: string;
  brief: ResearchBriefResponse | null;
  loading: boolean;
  generating: boolean;
  error: ApiErrorState | null;
  timezoneMode: TimezoneMode;
  onGenerate: (forceRefresh?: boolean) => void;
  onRetry: () => void;
}

export function isValidSecGovUrl(url: string | null | undefined): url is string {
  return typeof url === 'string' && url.startsWith('https://www.sec.gov/');
}

const CONFIDENCE_STYLES: Record<ClaimConfidence, string> = {
  high: 'border-up/40 bg-up-tint text-up',
  medium: 'border-accent/45 bg-accent-tint text-accent',
  low: 'border-stale/50 bg-stale-tint text-stale',
};

const SOURCE_TYPE_STYLES: Record<EvidenceSourceType, string> = {
  market_metrics: 'border-accent/40 bg-accent-tint text-accent',
  anomaly_event: 'border-anomaly/45 bg-anomaly-tint text-anomaly',
  sec_cluster: 'border-insider/50 bg-insider-tint text-insider',
  sec_form4: 'border-insider/40 bg-insider-tint text-insider',
  sec_filing: 'border-fx/45 bg-fx-tint text-fx',
};

function formatResearchError(
  error: ApiErrorState,
  activeSymbol: string,
  t: (key: string, options?: Record<string, unknown>) => string,
): string {
  const status =
    typeof error.meta.status === 'number' || typeof error.meta.status === 'string'
      ? String(error.meta.status)
      : '';
  const symbol =
    typeof error.meta.symbol === 'string' && error.meta.symbol.length > 0
      ? error.meta.symbol
      : activeSymbol.trim().toUpperCase();
  const seconds =
    typeof error.meta.retry_after_seconds === 'number' ||
    typeof error.meta.retry_after_seconds === 'string'
      ? String(error.meta.retry_after_seconds)
      : '60';

  return t(`errors.${error.code}`, {
    status,
    symbol,
    seconds,
    defaultValue: t('errors.ERR_UNKNOWN'),
  });
}

export function AiBriefTab({
  activeSymbol,
  brief,
  loading,
  generating,
  error,
  timezoneMode,
  onGenerate,
  onRetry,
}: AiBriefTabProps) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language;
  const normalizedSymbol = activeSymbol.trim().toUpperCase();

  const briefSignature = brief
    ? `${brief.symbol}:${brief.lang}:${brief.evidence_hash}:${brief.mode}:${brief.generated_at}`
    : '';
  const [prevSignature, setPrevSignature] = useState<string>(briefSignature);
  const [sourcesExpanded, setSourcesExpanded] = useState<boolean>(
    brief?.mode === 'EVIDENCE_ONLY',
  );
  const [highlightedSourceId, setHighlightedSourceId] = useState<string | null>(null);

  if (briefSignature !== prevSignature) {
    setPrevSignature(briefSignature);
    setHighlightedSourceId(null);
    setSourcesExpanded(brief?.mode === 'EVIDENCE_ONLY');
  }

  const sourceRefs = useRef<Record<string, HTMLLIElement | null>>({});

  useEffect(() => {
    if (!highlightedSourceId || !sourcesExpanded) {
      return;
    }
    const target = sourceRefs.current[highlightedSourceId];
    if (!target || typeof target.scrollIntoView !== 'function') {
      return;
    }
    const prefersReduced =
      typeof window !== 'undefined' &&
      typeof window.matchMedia === 'function' &&
      window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    target.scrollIntoView({
      behavior: prefersReduced ? 'auto' : 'smooth',
      block: 'nearest',
    });
  }, [highlightedSourceId, sourcesExpanded]);

  const handleCitationClick = (sourceId: string) => {
    setSourcesExpanded(true);
    setHighlightedSourceId(sourceId);
  };

  const translatedError = error ? formatResearchError(error, normalizedSymbol, t) : null;
  const isBusy = loading || generating;
  const showEmptyState = !isBusy && brief === null && !translatedError;

  const renderClaimList = (
    claims: readonly ResearchClaimDTO[],
    insufficient: boolean,
    emptyText: string,
    side: 'bull' | 'bear',
  ) => {
    if (insufficient || claims.length === 0) {
      return (
        <p
          data-testid={`ai-brief-${side}-insufficient`}
          className="text-xs leading-[1.45] text-text-muted"
        >
          {emptyText}
        </p>
      );
    }

    return (
      <ul className="space-y-2.5">
        {claims.map((item, idx) => {
          const confLabel = t(`research.confidence.${item.confidence}`);
          return (
            <li
              key={`${side}-${idx}`}
              data-testid={`ai-brief-${side}-claim-${idx}`}
              className="border-t border-border/70 pt-2 first:border-t-0 first:pt-0"
            >
              <p className="max-w-[70ch] text-[14px] leading-[1.55] text-text-primary">
                {item.claim}
              </p>
              <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
                <span
                  aria-label={t('research.confidenceAria', { level: confLabel })}
                  className={`num-mono rounded-xs border px-1.5 py-0.5 text-[10px] font-semibold ${CONFIDENCE_STYLES[item.confidence]}`}
                >
                  {confLabel}
                </span>
                {item.source_ids.map((srcId) => {
                  const isActivePill = highlightedSourceId === srcId && sourcesExpanded;
                  return (
                    <button
                      key={`${side}-${idx}-${srcId}`}
                      type="button"
                      data-testid={`ai-citation-pill-${srcId}`}
                      aria-label={t('research.citationAria', { sourceId: srcId })}
                      onClick={() => handleCitationClick(srcId)}
                      className={`btn-terminal num-mono cursor-pointer rounded-xs border px-1.5 py-0.5 text-[10px] font-semibold ${
                        isActivePill
                          ? 'border-accent bg-accent-tint text-text-primary'
                          : 'hover-surface border-border-strong bg-surface-elevated text-accent'
                      }`}
                    >
                      [{srcId}]
                    </button>
                  );
                })}
              </div>
            </li>
          );
        })}
      </ul>
    );
  };

  return (
    <div data-testid="ai-brief-tab" className="flex flex-col">
      {/* Header Strip */}
      <div className="flex items-center justify-between gap-2 border-b border-border bg-canvas/40 px-3 py-2 text-[11px]">
        <div className="flex min-w-0 items-center gap-2">
          <BrainCircuit size={13} strokeWidth={1.75} className="shrink-0 text-accent" aria-hidden="true" />
          <span className="truncate font-medium uppercase tracking-[0.06em] text-text-secondary">
            {t('research.title')}
          </span>
          {normalizedSymbol && (
            <span className="num-mono shrink-0 rounded-xs border border-border bg-surface-elevated px-1.5 py-0.5 text-[10px] font-semibold text-text-primary">
              {normalizedSymbol}
            </span>
          )}
        </div>
        {brief !== null && (
          <button
            type="button"
            data-testid="ai-brief-refresh-btn"
            disabled={isBusy}
            onClick={() => onGenerate(true)}
            aria-label={t('research.refreshBtn')}
            title={t('research.refreshBtn')}
            className="btn-terminal hover-surface inline-flex shrink-0 cursor-pointer items-center gap-1 rounded-xs border border-border bg-canvas px-1.5 py-0.5 text-[10px] font-medium text-text-secondary disabled:cursor-not-allowed disabled:text-text-disabled"
          >
            <RefreshCw
              size={11}
              strokeWidth={1.75}
              aria-hidden="true"
              className={generating ? 'animate-spin motion-reduce:animate-none' : ''}
            />
            <span>{generating ? t('research.generatingBtn') : t('research.refreshBtn')}</span>
          </button>
        )}
      </div>

      {/* Inline Error Banner */}
      {translatedError && (
        <div
          role="alert"
          data-testid="ai-brief-error-banner"
          className="mx-3 mt-2.5 flex items-center justify-between gap-2 rounded-xs border border-down/40 bg-down-tint px-3 py-2 text-xs text-down"
        >
          <span className="min-w-0 break-words">{translatedError}</span>
          <button
            type="button"
            data-testid="ai-brief-retry-btn"
            onClick={onRetry}
            className="btn-terminal shrink-0 cursor-pointer rounded-xs border border-down/50 bg-surface px-2.5 py-1 text-xs font-medium text-text-primary hover:bg-surface-hover"
          >
            {t('research.retry')}
          </button>
        </div>
      )}

      {/* Non-blocking Loading / Generating Skeleton */}
      {isBusy ? (
        <div
          aria-busy="true"
          aria-label={generating ? t('research.generatingStatus', { symbol: normalizedSymbol }) : t('research.loading')}
          data-testid="ai-brief-loading-skeleton"
          className="space-y-2.5 p-3"
        >
          {generating && (
            <p className="text-[11px] font-medium text-accent">
              {t('research.generatingStatus', { symbol: normalizedSymbol })}
            </p>
          )}
          <div className="h-9 rounded-xs bg-surface-hover animate-pulse motion-reduce:animate-none" />
          <div className="h-24 rounded-sm bg-surface-hover animate-pulse motion-reduce:animate-none" />
          <div className="h-24 rounded-sm bg-surface-hover animate-pulse motion-reduce:animate-none" />
          <div className="h-10 rounded-xs bg-surface-hover animate-pulse motion-reduce:animate-none" />
        </div>
      ) : showEmptyState ? (
        <div
          data-testid="ai-brief-empty-state"
          className="flex flex-col items-start gap-2.5 px-3 py-5"
        >
          <div className="space-y-1">
            <p className="text-[13px] font-semibold leading-[1.25] text-text-primary">
              {t('research.emptyTitle', { symbol: normalizedSymbol })}
            </p>
            <p className="max-w-[70ch] text-xs leading-[1.45] text-text-secondary">
              {t('research.emptySubtitle')}
            </p>
          </div>
          <button
            type="button"
            data-testid="ai-brief-generate-btn"
            onClick={() => onGenerate(false)}
            className="btn-terminal inline-flex cursor-pointer items-center gap-1.5 rounded-sm bg-accent px-3 py-1.5 text-xs font-semibold text-canvas hover:bg-accent-hover"
          >
            <Sparkles size={13} strokeWidth={2} aria-hidden="true" />
            <span>{t('research.generateBtn')}</span>
          </button>
        </div>
      ) : brief !== null ? (
        <div className="flex flex-col gap-2.5 p-3">
          {/* Metadata Strip */}
          <div className="flex flex-wrap items-center justify-between gap-1.5 text-[10px]">
            <div className="flex flex-wrap items-center gap-1.5">
              <span
                data-testid="ai-brief-mode-badge"
                className={`num-mono inline-flex items-center gap-1 rounded-xs border px-1.5 py-0.5 font-semibold ${
                  brief.mode === 'AI_VERIFIED'
                    ? 'border-up/40 bg-up-tint text-up'
                    : 'border-stale/55 bg-stale-tint text-stale'
                }`}
              >
                <ShieldCheck size={10} strokeWidth={2} aria-hidden="true" />
                <span>{t(`research.modes.${brief.mode}`)}</span>
              </span>
              <span
                data-testid="ai-brief-cache-badge"
                className="num-mono rounded-xs border border-border bg-canvas px-1.5 py-0.5 font-semibold text-text-secondary"
              >
                {brief.cached ? t('research.cachedBadge') : t('research.liveBadge')}
              </span>
              {brief.model && (
                <span
                  title={t('research.modelLabel')}
                  className="num-mono rounded-xs border border-border bg-surface-elevated px-1.5 py-0.5 text-text-muted"
                >
                  {brief.model}
                </span>
              )}
            </div>

            <span className="num-mono text-text-muted">
              {t('research.generatedAt')}{' '}
              {formatTimestamp(brief.generated_at, lang, timezoneMode)}
            </span>
          </div>

          {brief.rejected_claims_count > 0 && (
            <div className="num-mono rounded-xs border border-border bg-surface-elevated px-2 py-1 text-[10px] text-text-secondary">
              {t('research.rejectedClaims', { count: brief.rejected_claims_count })}
            </div>
          )}

          {/* Mandatory Decision-Support Disclaimer */}
          <div
            data-testid="ai-brief-disclaimer"
            className="flex items-start gap-2 rounded-xs border border-border-strong bg-surface-elevated px-2.5 py-2 text-[11px] leading-[1.4] text-text-secondary"
          >
            <Info size={13} strokeWidth={1.75} className="mt-0.5 shrink-0 text-accent" aria-hidden="true" />
            <p className="max-w-[70ch]">
              {brief.disclaimer_code === 'DECISION_SUPPORT_ONLY'
                ? t('research.disclaimer')
                : t(`research.disclaimerCodes.${brief.disclaimer_code}`, {
                    defaultValue: t('research.disclaimer'),
                  })}
            </p>
          </div>

          {/* EVIDENCE_ONLY Fallback Banner */}
          {brief.mode === 'EVIDENCE_ONLY' && (
            <div
              role="status"
              data-testid="ai-brief-evidence-only-banner"
              className="flex items-start gap-2 rounded-xs border border-stale/55 bg-stale-tint px-2.5 py-2 text-xs leading-[1.4] text-stale"
            >
              <AlertTriangle size={14} strokeWidth={1.75} className="mt-0.5 shrink-0" aria-hidden="true" />
              <p className="max-w-[70ch]">
                {brief.reason_code != null
                  ? t(`research.reasons.${brief.reason_code}`)
                  : t('research.reasons.NO_EVIDENCE_SOURCES', { symbol: brief.symbol })}
              </p>
            </div>
          )}

          {/* Bull vs. Bear Thesis Cards (AI_VERIFIED) */}
          {brief.mode === 'AI_VERIFIED' && (
            <div className="flex flex-col gap-2.5">
              {/* Bull Card */}
              <section
                data-testid="ai-brief-bull-card"
                aria-label={t('research.bullTitle')}
                className="rounded-sm border border-up/45 bg-canvas/60 px-3 py-2.5"
              >
                <div className="mb-2 flex items-center justify-between gap-2">
                  <div className="flex items-center gap-1.5 text-up">
                    <TrendingUp size={14} strokeWidth={2} aria-hidden="true" />
                    <h3 className="text-[11px] font-semibold uppercase tracking-[0.06em]">
                      {t('research.bullTitle')}
                    </h3>
                  </div>
                  <span className="num-mono rounded-xs border border-up/35 bg-up-tint px-1.5 py-0.5 text-[10px] font-semibold text-up">
                    {brief.bull_points.length}
                  </span>
                </div>
                {renderClaimList(
                  brief.bull_points,
                  brief.bull_insufficient_evidence,
                  t('research.insufficientBull'),
                  'bull',
                )}
              </section>

              {/* Bear Card */}
              <section
                data-testid="ai-brief-bear-card"
                aria-label={t('research.bearTitle')}
                className="rounded-sm border border-down/45 bg-canvas/60 px-3 py-2.5"
              >
                <div className="mb-2 flex items-center justify-between gap-2">
                  <div className="flex items-center gap-1.5 text-down">
                    <TrendingDown size={14} strokeWidth={2} aria-hidden="true" />
                    <h3 className="text-[11px] font-semibold uppercase tracking-[0.06em]">
                      {t('research.bearTitle')}
                    </h3>
                  </div>
                  <span className="num-mono rounded-xs border border-down/35 bg-down-tint px-1.5 py-0.5 text-[10px] font-semibold text-down">
                    {brief.bear_points.length}
                  </span>
                </div>
                {renderClaimList(
                  brief.bear_points,
                  brief.bear_insufficient_evidence,
                  t('research.insufficientBear'),
                  'bear',
                )}
              </section>
            </div>
          )}

          {/* Expandable Verified Sources */}
          <section
            data-testid="ai-brief-sources"
            aria-label={t('research.sourcesTitle')}
            className="rounded-sm border border-border bg-canvas/50"
          >
            <button
              type="button"
              data-testid="ai-brief-sources-toggle"
              aria-expanded={sourcesExpanded}
              onClick={() => setSourcesExpanded((prev) => !prev)}
              className="hover-surface flex w-full cursor-pointer items-center justify-between gap-2 px-2.5 py-2 text-left text-[11px]"
            >
              <span className="font-semibold uppercase tracking-[0.06em] text-text-secondary">
                {t('research.sourcesTitle')}
              </span>
              <span className="inline-flex items-center gap-1.5 num-mono text-[10px] font-medium text-accent">
                <span>
                  {sourcesExpanded
                    ? t('research.collapseSources', { count: brief.sources.length })
                    : t('research.expandSources', { count: brief.sources.length })}
                </span>
                {sourcesExpanded ? (
                  <ChevronUp size={13} strokeWidth={1.75} aria-hidden="true" />
                ) : (
                  <ChevronDown size={13} strokeWidth={1.75} aria-hidden="true" />
                )}
              </span>
            </button>

            {sourcesExpanded && (
              <div className="border-t border-border">
                {brief.sources.length === 0 ? (
                  <p className="px-2.5 py-3 text-xs text-text-muted">
                    {t('research.sourcesEmpty')}
                  </p>
                ) : (
                  <ul className="divide-y divide-border">
                    {brief.sources.map((src) => {
                      const isHighlighted = highlightedSourceId === src.source_id;
                      const validSecUrl = isValidSecGovUrl(src.source_url)
                        ? src.source_url
                        : null;

                      return (
                        <li
                          key={src.source_id}
                          ref={(el) => {
                            sourceRefs.current[src.source_id] = el;
                          }}
                          data-testid={`ai-source-item-${src.source_id}`}
                          data-highlighted={isHighlighted ? 'true' : 'false'}
                          className={`px-2.5 py-2 text-xs transition-colors duration-150 ${
                            isHighlighted
                              ? 'bg-surface-selected ring-1 ring-inset ring-accent'
                              : 'bg-transparent'
                          }`}
                        >
                          <div className="flex flex-wrap items-center justify-between gap-1.5">
                            <div className="flex items-center gap-1.5">
                              <span className="num-mono rounded-xs border border-accent/50 bg-accent-tint px-1.5 py-0.5 text-[10px] font-semibold text-text-primary">
                                [{src.source_id}]
                              </span>
                              <span
                                className={`num-mono rounded-xs border px-1.5 py-0.5 text-[10px] font-semibold ${SOURCE_TYPE_STYLES[src.source_type]}`}
                              >
                                {t(`research.sourceTypes.${src.source_type}`)}
                              </span>
                            </div>
                            {typeof src.published_at === 'number' && (
                              <span className="num-mono text-[10px] text-text-muted">
                                {formatTimestamp(src.published_at, lang, timezoneMode)}
                              </span>
                            )}
                          </div>

                          <p className="mt-1.5 text-xs font-semibold leading-[1.35] text-text-primary">
                            {src.title}
                          </p>
                          <p className="mt-1 max-w-[70ch] text-xs leading-[1.45] text-text-secondary">
                            {src.summary}
                          </p>

                          {(src.accession_number || validSecUrl) && (
                            <div className="mt-1.5 flex flex-wrap items-center justify-between gap-2 text-[10px]">
                              {src.accession_number ? (
                                <span className="num-mono text-text-muted">
                                  {t('research.accessionLabel')}: {src.accession_number}
                                </span>
                              ) : (
                                <span />
                              )}

                              {validSecUrl && (
                                <a
                                  href={validSecUrl}
                                  target="_blank"
                                  rel="noopener noreferrer"
                                  data-testid={`ai-source-link-${src.source_id}`}
                                  aria-label={t('research.secLinkAria', {
                                    sourceId: src.source_id,
                                  })}
                                  className="inline-flex shrink-0 items-center gap-1 rounded-xs border border-border px-1.5 py-0.5 font-medium text-accent hover:border-accent hover:bg-surface-hover"
                                >
                                  <span>{t('research.secLink')}</span>
                                  <ExternalLink size={10} strokeWidth={1.75} aria-hidden="true" />
                                </a>
                              )}
                            </div>
                          )}
                        </li>
                      );
                    })}
                  </ul>
                )}
              </div>
            )}
          </section>
        </div>
      ) : null}
    </div>
  );
}
