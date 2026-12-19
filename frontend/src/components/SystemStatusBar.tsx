import { useCallback, useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import '../i18n';
import { formatTimestamp } from '../lib/formatters';
import { fetchReadyHealth } from '../lib/healthApi';
import type { ReadyResponse } from '../types/health';
import type { FeedStatus, TimezoneMode } from '../types/market';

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
  const [health, setHealth] = useState<ReadyResponse | null>(null);
  const [healthError, setHealthError] = useState<boolean>(false);
  const [internalTz, setInternalTz] = useState<TimezoneMode>('UTC');

  const activeTz: TimezoneMode = timezoneMode ?? internalTz;
  const activeLang: 'en' | 'pl' = i18n.language.toLowerCase().startsWith('pl') ? 'pl' : 'en';

  const checkHealth = useCallback(async (signal?: AbortSignal) => {
    try {
      const data = await fetchReadyHealth(signal);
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

  const timescaledb = health?.dependencies.timescaledb;
  const redis = health?.dependencies.redis;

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

  const renderDependency = (label: string, status?: 'up' | 'down', latencyMs?: number | null) => {
    const statusText =
      status === 'up'
        ? t('status.depUp')
        : status === 'down'
          ? t('status.depDown')
          : healthError
            ? t('status.depDown')
            : t('status.depChecking');

    const statusColor =
      status === 'up'
        ? 'text-up'
        : status === 'down' || healthError
          ? 'text-down'
          : 'text-text-muted';

    return (
      <span className="inline-flex items-center gap-1 whitespace-nowrap text-text-secondary">
        <span className="text-text-muted">{label}</span>
        <span className={`num-mono font-semibold ${statusColor}`}>{statusText}</span>
        {latencyMs !== null && latencyMs !== undefined && (
          <span className="num-mono hidden text-text-muted sm:inline">
            {t('status.latencyMs', { ms: Math.round(latencyMs) })}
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
    </footer>
  );
}
