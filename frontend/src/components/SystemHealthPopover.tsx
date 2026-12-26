import { X } from 'lucide-react';
import { type RefObject, useEffect, useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { formatTimestamp, normalizeLocale } from '../lib/formatters';
import type {
  DependencyHealthV1,
  SystemHealthResponse,
  SystemStatus,
  WorkerHealthDTO,
  WorkerName,
} from '../types/health';
import type { TimezoneMode } from '../types/market';

export interface SystemHealthPopoverProps {
  open: boolean;
  health: SystemHealthResponse | null;
  healthError: boolean;
  timezoneMode: TimezoneMode;
  triggerRef: RefObject<HTMLButtonElement | null>;
  onClose: () => void;
}

type DisplayStatus = SystemStatus | 'CHECKING';

const WORKER_ORDER: readonly WorkerName[] = [
  'binance_ws',
  'equity_feed',
  'nbp_fx',
  'anomaly_engine',
  'alert_dispatcher',
  'sec_edgar',
];

const STATUS_BADGE_STYLES: Record<DisplayStatus, string> = {
  OK: 'border-up/40 bg-up-tint text-up',
  DEGRADED: 'border-stale/45 bg-stale-tint text-stale',
  DOWN: 'border-down/45 bg-down-tint text-down',
  CHECKING: 'border-border bg-surface text-text-muted',
};

const STATUS_DOT_STYLES: Record<DisplayStatus, string> = {
  OK: 'bg-up',
  DEGRADED: 'bg-stale',
  DOWN: 'bg-down',
  CHECKING: 'bg-text-muted',
};

function formatUptime(
  seconds: number,
  locale: 'en-US' | 'pl-PL',
  t: (key: string, options?: Record<string, unknown>) => string,
): string {
  const safe = Math.max(0, Math.floor(seconds));
  const days = Math.floor(safe / 86_400);
  const hours = Math.floor((safe % 86_400) / 3_600);
  const minutes = Math.floor((safe % 3_600) / 60);
  const secs = safe % 60;
  const fmt = new Intl.NumberFormat(locale);

  const parts: string[] = [];
  if (days > 0) {
    parts.push(t('status.popover.durationDays', { value: fmt.format(days) }));
  }
  if (days > 0 || hours > 0) {
    parts.push(t('status.popover.durationHours', { value: fmt.format(hours) }));
  }
  if (days > 0 || hours > 0 || minutes > 0) {
    parts.push(t('status.popover.durationMinutes', { value: fmt.format(minutes) }));
  }
  parts.push(t('status.popover.durationSeconds', { value: fmt.format(secs) }));
  return parts.join(' ');
}

function formatStaleness(
  seconds: number,
  locale: 'en-US' | 'pl-PL',
  t: (key: string, options?: Record<string, unknown>) => string,
): string {
  const safe = Math.max(0, seconds);
  const fmtInt = new Intl.NumberFormat(locale, { maximumFractionDigits: 0 });
  const fmtDec = new Intl.NumberFormat(locale, { maximumFractionDigits: 1 });

  if (safe >= 86_400) {
    const days = Math.floor(safe / 86_400);
    const hours = Math.floor((safe % 86_400) / 3_600);
    const dPart = t('status.popover.durationDays', { value: fmtInt.format(days) });
    if (hours > 0) {
      return `${dPart} ${t('status.popover.durationHours', { value: fmtInt.format(hours) })}`;
    }
    return dPart;
  }

  if (safe >= 3_600) {
    const hours = Math.floor(safe / 3_600);
    const minutes = Math.floor((safe % 3_600) / 60);
    const hPart = t('status.popover.durationHours', { value: fmtInt.format(hours) });
    if (minutes > 0) {
      return `${hPart} ${t('status.popover.durationMinutes', { value: fmtInt.format(minutes) })}`;
    }
    return hPart;
  }

  if (safe >= 60) {
    const minutes = Math.floor(safe / 60);
    const secs = Math.floor(safe % 60);
    const mPart = t('status.popover.durationMinutes', { value: fmtInt.format(minutes) });
    if (secs > 0) {
      return `${mPart} ${t('status.popover.durationSeconds', { value: fmtInt.format(secs) })}`;
    }
    return mPart;
  }

  const secVal = safe > 0 && safe < 10 && !Number.isInteger(safe) ? fmtDec.format(safe) : fmtInt.format(Math.round(safe));
  return t('status.popover.durationSeconds', { value: secVal });
}

export function SystemHealthPopover({
  open,
  health,
  healthError,
  timezoneMode,
  triggerRef,
  onClose,
}: SystemHealthPopoverProps) {
  const { t, i18n } = useTranslation();
  const popoverRef = useRef<HTMLDivElement | null>(null);
  const titleId = useId();
  const [entered, setEntered] = useState(false);

  useEffect(() => {
    if (!open) {
      setEntered(false);
      return;
    }

    const rafId = window.requestAnimationFrame(() => {
      setEntered(true);
    });

    return () => {
      window.cancelAnimationFrame(rafId);
    };
  }, [open]);

  useEffect(() => {
    if (!open) {
      return;
    }

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        onClose();
      }
    };

    const handleOutsideClick = (event: MouseEvent) => {
      const target = event.target;
      if (!(target instanceof Node)) {
        return;
      }
      if (popoverRef.current?.contains(target) || triggerRef.current?.contains(target)) {
        return;
      }
      onClose();
    };

    window.addEventListener('keydown', handleKeyDown);
    document.addEventListener('mousedown', handleOutsideClick);
    document.addEventListener('click', handleOutsideClick);

    return () => {
      window.removeEventListener('keydown', handleKeyDown);
      document.removeEventListener('mousedown', handleOutsideClick);
      document.removeEventListener('click', handleOutsideClick);
    };
  }, [open, onClose, triggerRef]);

  if (!open) {
    return null;
  }

  const activeLang: 'en' | 'pl' = i18n.language.toLowerCase().startsWith('pl') ? 'pl' : 'en';
  const bcp47 = normalizeLocale(activeLang);
  const numberFmt = new Intl.NumberFormat(bcp47);
  const latencyFmt = new Intl.NumberFormat(bcp47, { maximumFractionDigits: 1 });

  const globalStatus: DisplayStatus = health ? health.status : healthError ? 'DOWN' : 'CHECKING';

  const renderStatusBadge = (status: DisplayStatus) => (
    <span
      className={`inline-flex items-center gap-1 rounded-xs border px-1.5 py-0.5 num-mono text-[10px] font-semibold tracking-[0.04em] ${STATUS_BADGE_STYLES[status]}`}
    >
      <span className={`h-1.5 w-1.5 rounded-full ${STATUS_DOT_STYLES[status]}`} aria-hidden="true" />
      <span>{t(`status.sysState.${status}`)}</span>
    </span>
  );

  const renderDependencyRow = (label: string, dep: DependencyHealthV1 | undefined) => {
    const depStatus: DisplayStatus = dep ? dep.status : healthError ? 'DOWN' : 'CHECKING';
    const errorText = dep?.error_code
      ? t([`errors.${dep.error_code}`, 'errors.ERR_UNKNOWN'])
      : health === null && healthError
        ? t('status.popover.unavailable')
        : null;

    return (
      <div className="flex items-center justify-between gap-3 py-1.5 text-[12px]">
        <span className="font-medium text-text-primary">{label}</span>
        <div className="flex items-center gap-2">
          {dep?.latency_ms !== null && dep?.latency_ms !== undefined && (
            <span className="num-mono text-right text-[11px] text-text-secondary">
              {t('status.latencyMs', { ms: latencyFmt.format(dep.latency_ms) })}
            </span>
          )}
          {errorText && (
            <span className="max-w-[200px] truncate text-[11px] text-down" title={errorText}>
              {errorText}
            </span>
          )}
          {renderStatusBadge(depStatus)}
        </div>
      </div>
    );
  };

  return (
    <div
      ref={popoverRef}
      role="dialog"
      aria-modal="false"
      aria-labelledby={titleId}
      data-testid="system-health-popover"
      className={`fixed bottom-[34px] left-3 z-40 w-[min(440px,calc(100vw-24px))] origin-bottom-left rounded-sm border border-border-strong bg-surface-elevated text-text-primary transition-[transform,opacity] duration-150 ease-[cubic-bezier(0.23,1,0.32,1)] motion-reduce:scale-100 motion-reduce:opacity-100 motion-reduce:transition-none motion-reduce:transform-none ${
        entered ? 'scale-100 opacity-100' : 'scale-[0.96] opacity-0'
      }`}
    >
      {/* Header */}
      <div className="flex items-center justify-between gap-2 border-b border-border px-3 py-2">
        <div className="flex items-center gap-2">
          <h2 id={titleId} className="text-[13px] font-semibold leading-tight text-text-primary">
            {t('status.popover.title')}
          </h2>
          {renderStatusBadge(globalStatus)}
        </div>
        <button
          type="button"
          onClick={onClose}
          aria-label={t('status.popover.closeAria')}
          data-testid="system-health-popover-close"
          className="btn-terminal hover-surface inline-flex h-6 w-6 items-center justify-center rounded-xs border border-border bg-canvas text-text-secondary"
        >
          <X size={14} strokeWidth={1.75} aria-hidden="true" />
        </button>
      </div>

      {/* Telemetry Summary Strip */}
      <div className="grid grid-cols-2 divide-x divide-border border-b border-border bg-surface/60">
        <div className="flex items-center justify-between gap-2 px-3 py-1.5">
          <span className="text-[11px] font-medium uppercase tracking-[0.06em] text-text-secondary">
            {t('status.popover.uptime')}
          </span>
          <span className="num-mono text-right text-[12px] font-medium text-text-primary" data-testid="popover-uptime">
            {health ? formatUptime(health.uptime_seconds, bcp47, t) : t('status.noTickYet')}
          </span>
        </div>
        <div className="flex items-center justify-between gap-2 px-3 py-1.5">
          <span className="text-[11px] font-medium uppercase tracking-[0.06em] text-text-secondary">
            {t('status.popover.wsConnections')}
          </span>
          <span
            className="num-mono text-right text-[12px] font-medium text-text-primary"
            data-testid="popover-ws-connections"
          >
            {health ? numberFmt.format(health.ws_active_connections) : t('status.noTickYet')}
          </span>
        </div>
      </div>

      {/* Error banner when health endpoint is unreachable */}
      {health === null && healthError && (
        <div
          role="status"
          className="border-b border-border bg-down-tint px-3 py-1.5 text-[11px] font-medium text-down"
        >
          {t('errors.ERR_NETWORK')}
        </div>
      )}

      {/* Infrastructure Dependencies */}
      <div className="border-b border-border px-3 py-2">
        <div className="mb-1 text-[11px] font-medium uppercase tracking-[0.06em] text-text-secondary">
          {t('status.popover.infrastructure')}
        </div>
        <div className="divide-y divide-border">
          {renderDependencyRow(t('status.dbLabel'), health?.dependencies.timescaledb)}
          {renderDependencyRow(t('status.redisLabel'), health?.dependencies.redis)}
        </div>
      </div>

      {/* 24/7 Workers Table */}
      <div className="py-2">
        <div className="mb-1.5 px-3 text-[11px] font-medium uppercase tracking-[0.06em] text-text-secondary">
          {t('status.popover.workers')}
        </div>
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-left text-[12px]">
            <thead>
              <tr className="border-y border-border bg-surface/60 text-[11px] font-medium uppercase tracking-[0.06em] text-text-secondary">
                <th scope="col" className="px-3 py-1.5 text-left font-medium">
                  {t('status.popover.colWorker')}
                </th>
                <th scope="col" className="px-2 py-1.5 text-left font-medium">
                  {t('status.popover.colStatus')}
                </th>
                <th scope="col" className="px-2 py-1.5 text-right font-medium">
                  {t('status.popover.colLastSuccess')}
                </th>
                <th scope="col" className="px-2 py-1.5 text-right font-medium">
                  {t('status.popover.colStaleness')}
                </th>
                <th scope="col" className="px-3 py-1.5 text-right font-medium">
                  {t('status.popover.colErrors')}
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {WORKER_ORDER.map((workerName) => {
                const worker: WorkerHealthDTO | undefined = health?.workers[workerName];
                const workerStatus: DisplayStatus = worker
                  ? worker.status
                  : healthError
                    ? 'DOWN'
                    : 'CHECKING';

                const lastSuccessText =
                  worker && worker.last_success_at !== null
                    ? formatTimestamp(worker.last_success_at, activeLang, timezoneMode)
                    : t('status.noTickYet');

                const stalenessText =
                  worker && worker.feed_staleness_seconds !== null
                    ? formatStaleness(worker.feed_staleness_seconds, bcp47, t)
                    : t('status.noTickYet');

                const workerErrorMessage = worker?.last_error_code
                  ? t([`errors.${worker.last_error_code}`, 'errors.ERR_UNKNOWN'])
                  : null;

                return (
                  <tr
                    key={workerName}
                    data-testid={`worker-row-${workerName}`}
                    className="hover-surface h-8 transition-colors duration-100"
                  >
                    <td className="whitespace-nowrap px-3 py-1.5 font-medium text-text-primary">
                      {t(`status.workers.${workerName}`)}
                    </td>
                    <td className="whitespace-nowrap px-2 py-1.5">
                      {renderStatusBadge(workerStatus)}
                    </td>
                    <td className="num-mono whitespace-nowrap px-2 py-1.5 text-right text-[11px] text-text-secondary">
                      {lastSuccessText}
                    </td>
                    <td className="num-mono whitespace-nowrap px-2 py-1.5 text-right text-[11px] text-text-secondary">
                      {stalenessText}
                    </td>
                    <td className="num-mono whitespace-nowrap px-3 py-1.5 text-right text-[11px]">
                      {health === null && healthError ? (
                        <span className="text-down" title={t('errors.ERR_NETWORK')}>
                          {t('status.popover.unavailable')}
                        </span>
                      ) : worker && (worker.consecutive_errors > 0 || worker.last_error_code) ? (
                        <span
                          className="inline-flex max-w-[140px] items-center justify-end gap-1 text-down"
                          title={workerErrorMessage ?? undefined}
                        >
                          <span className="shrink-0">
                            {t('status.popover.errorsCount', {
                              value: numberFmt.format(worker.consecutive_errors),
                            })}
                          </span>
                          {workerErrorMessage ? (
                            <span className="truncate font-sans">{workerErrorMessage}</span>
                          ) : null}
                        </span>
                      ) : (
                        <span className="text-text-muted">{t('status.noTickYet')}</span>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
