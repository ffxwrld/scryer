import { ChevronUp } from 'lucide-react';
import { useCallback, useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import '../i18n';
import { formatTimestamp, normalizeLocale } from '../lib/formatters';
import { fetchSystemHealth } from '../lib/healthApi';
import type { SystemHealthResponse, SystemStatus } from '../types/health';
import type { FeedStatus, TimezoneMode } from '../types/market';
import { SystemHealthPopover } from './SystemHealthPopover';

export interface SystemStatusBarProps {
  feedStatus?: FeedStatus;
  lastTickTime?: number | null;
  timezoneMode?: TimezoneMode;
  onToggleTimezone?: () => void;
}

const POLL_INTERVAL_MS = 15_000;

export function SystemStatusBar({
  feedStatus = 'STALE',
  lastTickTime = null,
  timezoneMode,
  onToggleTimezone,
}: SystemStatusBarProps) {
  const { t, i18n } = useTranslation();
  const [health, setHealth] = useState<SystemHealthResponse | null>(null);
  const [healthError, setHealthError] = useState<boolean>(false);
  const [popoverOpen, setPopoverOpen] = useState<boolean>(false);
  const [internalTz, setInternalTz] = useState<TimezoneMode>('UTC');
  const triggerRef = useRef<HTMLButtonElement | null>(null);

  const activeTz: TimezoneMode = timezoneMode ?? internalTz;
  const activeLang: 'en' | 'pl' = i18n.language.toLowerCase().startsWith('pl') ? 'pl' : 'en';
  const latencyFmt = new Intl.NumberFormat(normalizeLocale(activeLang), {
    maximumFractionDigits: 1,
  });

  const checkHealth = useCallback(async (signal?: AbortSignal) => {
    try {
      const data = await fetchSystemHealth(signal);
      setHealth(data);
      setHealthError(false);
    } catch (err) {
      if (err instanceof DOMException && err.name === 'AbortError') {
        return;
      }
      setHealth(null);
      setHealthError(true);
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void checkHealth(controller.signal);

    const timer = window.setInterval(() => {
      void checkHealth();
    }, POLL_INTERVAL_MS);

    return () => {
      controller.abort();
      window.clearInterval(timer);
    };
  }, [checkHealth]);

  const handleToggleTimezone = () => {
    if (onToggleTimezone) {
      onToggleTimezone();
    } else {
      setInternalTz((prev) => (prev === 'UTC' ? 'LOCAL' : 'UTC'));
    }
  };

  const handleSetLanguage = (lng: 'en' | 'pl') => {
    if (lng === activeLang) {
      return;
    }
    void i18n.changeLanguage(lng);
  };

  const handleClosePopover = useCallback(() => {
    setPopoverOpen(false);
  }, []);

  const timescaledb = health?.dependencies.timescaledb;
  const redis = health?.dependencies.redis;

  const sysState: SystemStatus | 'CHECKING' = health
    ? health.status
    : healthError
      ? 'DOWN'
      : 'CHECKING';

  const sysDotStyles: Record<SystemStatus | 'CHECKING', string> = {
    OK: 'bg-up',
    DEGRADED: 'bg-stale',
    DOWN: 'bg-down',
    CHECKING: 'bg-text-muted',
  };

  const sysTextStyles: Record<SystemStatus | 'CHECKING', string> = {
    OK: 'text-up',
    DEGRADED: 'text-stale',
    DOWN: 'text-down',
    CHECKING: 'text-text-muted',
  };

  const feedBadgeStyles: Record<FeedStatus, string> = {
    LIVE: 'border-up/35 bg-up-tint text-up',
    RECONNECTING: 'border-stale/45 bg-stale-tint text-stale',
    STALE: 'border-dashed border-stale/60 bg-stale-tint text-stale',
  };

  const feedDotStyles: Record<FeedStatus, string> = {
    LIVE: 'bg-up',
    RECONNECTING: 'bg-stale animate-pulse',
    STALE: 'bg-stale',
  };

  const renderDependency = (label: string, status?: SystemStatus, latencyMs?: number | null) => {
    const statusText =
      status === 'OK'
        ? t('status.depUp')
        : status === 'DEGRADED'
          ? t('status.sysState.DEGRADED')
          : status === 'DOWN' || healthError
            ? t('status.depDown')
            : t('status.depChecking');

    const statusColor =
      status === 'OK'
        ? 'text-up'
        : status === 'DEGRADED'
          ? 'text-stale'
          : status === 'DOWN' || healthError
            ? 'text-down'
            : 'text-text-muted';

    return (
      <span className="inline-flex items-center gap-1 whitespace-nowrap text-text-secondary">
        <span className="text-text-muted">{label}</span>
        <span className={`num-mono font-semibold ${statusColor}`}>{statusText}</span>
        {latencyMs !== null && latencyMs !== undefined && (
          <span className="num-mono hidden text-text-muted sm:inline">
            {t('status.latencyMs', { ms: latencyFmt.format(latencyMs) })}
          </span>
        )}
      </span>
    );
  };

  const formattedTick =
    lastTickTime !== null && lastTickTime !== undefined
      ? formatTimestamp(lastTickTime, activeLang, activeTz)
      : t('status.noTickYet');

  return (
    <footer className="scryer-health flex h-7 items-center justify-between gap-3 border-t border-border bg-surface px-3 text-[11px] leading-none">
      <div className="flex min-w-0 items-center gap-3 overflow-x-auto">
        <button
          ref={triggerRef}
          type="button"
          data-testid="system-health-trigger"
          aria-expanded={popoverOpen}
          aria-haspopup="dialog"
          onClick={() => setPopoverOpen((prev) => !prev)}
          className={`btn-terminal hover-surface inline-flex shrink-0 items-center gap-1.5 rounded-xs border px-1.5 py-0.5 num-mono text-[11px] font-semibold tracking-[0.04em] ${
            popoverOpen
              ? 'border-accent bg-surface-selected text-text-primary'
              : 'border-border bg-canvas text-text-secondary'
          }`}
        >
          <span className={`h-1.5 w-1.5 rounded-full ${sysDotStyles[sysState]}`} aria-hidden="true" />
          <span>{t('status.systemLabel')}</span>
          <span className={sysTextStyles[sysState]}>{t(`status.sysState.${sysState}`)}</span>
          <ChevronUp
            size={12}
            strokeWidth={2}
            aria-hidden="true"
            className={`text-text-muted transition-transform duration-150 motion-reduce:transition-none ${
              popoverOpen ? 'rotate-180' : ''
            }`}
          />
        </button>

        <span className="h-3 w-px shrink-0 bg-border" aria-hidden="true" />

        <span
          data-testid="feed-status-badge"
          className={`inline-flex shrink-0 items-center gap-1.5 rounded-xs border px-1.5 py-0.5 num-mono text-[11px] font-semibold tracking-[0.04em] ${feedBadgeStyles[feedStatus]}`}
        >
          <span className={`h-1.5 w-1.5 rounded-full ${feedDotStyles[feedStatus]}`} />
          <span>{t('status.wsPrefix')}</span>
          <span>{t(`status.feed.${feedStatus}`)}</span>
        </span>

        <span className="h-3 w-px shrink-0 bg-border" aria-hidden="true" />

        {renderDependency(t('status.dbLabel'), timescaledb?.status, timescaledb?.latency_ms)}

        <span className="h-3 w-px shrink-0 bg-border" aria-hidden="true" />

        {renderDependency(t('status.redisLabel'), redis?.status, redis?.latency_ms)}

        <span className="hidden h-3 w-px shrink-0 bg-border md:inline-block" aria-hidden="true" />

        <span className="hidden items-center gap-1.5 whitespace-nowrap md:inline-flex">
          <span className="text-text-muted">{t('status.lastTickLabel')}</span>
          <span className="num-mono text-text-secondary" data-testid="last-tick-value">
            {formattedTick}
          </span>
        </span>
      </div>

      <div className="flex shrink-0 items-center gap-2">
        <button
          type="button"
          data-testid="tz-toggle-btn"
          title={t('status.timezoneLabel')}
          onClick={handleToggleTimezone}
          className="hover-surface num-mono rounded-xs border border-border bg-canvas px-1.5 py-0.5 text-[11px] font-semibold text-text-primary"
        >
          {activeTz === 'UTC' ? t('status.tzUtc') : t('status.tzLocal')}
        </button>

        <span className="h-3 w-px bg-border" aria-hidden="true" />

        <div
          role="group"
          aria-label={t('status.languageLabel')}
          className="inline-flex items-center rounded-xs border border-border bg-canvas p-0.5"
        >
          <button
            type="button"
            data-testid="lang-en-btn"
            aria-pressed={activeLang === 'en'}
            onClick={() => handleSetLanguage('en')}
            className={`num-mono rounded-xs px-1.5 py-0.5 text-[11px] ${
              activeLang === 'en'
                ? 'bg-surface-selected font-semibold text-text-primary'
                : 'hover-surface text-text-muted'
            }`}
          >
            {t('status.langEn')}
          </button>
          <button
            type="button"
            data-testid="lang-pl-btn"
            aria-pressed={activeLang === 'pl'}
            onClick={() => handleSetLanguage('pl')}
            className={`num-mono rounded-xs px-1.5 py-0.5 text-[11px] ${
              activeLang === 'pl'
                ? 'bg-surface-selected font-semibold text-text-primary'
                : 'hover-surface text-text-muted'
            }`}
          >
            {t('status.langPl')}
          </button>
        </div>
      </div>

      <SystemHealthPopover
        open={popoverOpen}
        health={health}
        healthError={healthError}
        timezoneMode={activeTz}
        triggerRef={triggerRef}
        onClose={handleClosePopover}
      />
    </footer>
  );
}
