import { useCallback, useEffect, useState } from 'react';
import { fetchReadyHealth } from '../lib/healthApi';
import type { ReadyResponse } from '../types/health';

type ConnectionState = 'checking' | 'ready' | 'degraded' | 'offline';

const POLL_INTERVAL_MS = 15_000;

export function SystemStatusBar() {
  const [state, setState] = useState<ConnectionState>('checking');
  const [health, setHealth] = useState<ReadyResponse | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  const checkHealth = useCallback(async (signal?: AbortSignal) => {
    try {
      const data = await fetchReadyHealth(signal);
      setHealth(data);
      setErrorMessage(null);
      setState(data.status === 'ready' ? 'ready' : 'degraded');
    } catch (err) {
      if (err instanceof DOMException && err.name === 'AbortError') {
        return;
      }
      setHealth(null);
      setErrorMessage('Backend unreachable');
      setState('offline');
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

  const timescaledb = health?.dependencies.timescaledb;
  const redis = health?.dependencies.redis;

  const badgeStyles: Record<ConnectionState, string> = {
    checking: 'bg-amber-500/15 text-amber-300 border-amber-500/30',
    ready: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30',
    degraded: 'bg-amber-500/15 text-amber-300 border-amber-500/30',
    offline: 'bg-rose-500/15 text-rose-300 border-rose-500/30',
  };

  const dotStyles: Record<ConnectionState, string> = {
    checking: 'bg-amber-400 animate-pulse',
    ready: 'bg-emerald-400',
    degraded: 'bg-amber-400 animate-pulse',
    offline: 'bg-rose-400',
  };

  const labelMap: Record<ConnectionState, string> = {
    checking: 'Checking /health/ready…',
    ready: 'System Ready',
    degraded: 'Degraded',
    offline: 'Offline',
  };

  return (
    <header className="border-b border-zinc-800/80 bg-zinc-950/90 backdrop-blur">
      <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-3 px-6 py-3">
        <div className="flex items-center gap-3">
          <span className="text-sm font-semibold tracking-wider text-zinc-100 uppercase">
            Scryer
          </span>
          <span className="rounded border border-zinc-800 bg-zinc-900 px-2 py-0.5 font-mono text-xs text-zinc-400">
            Phase 0
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-3 font-mono text-xs">
          <span
            className={`inline-flex items-center gap-2 rounded-full border px-2.5 py-1 ${badgeStyles[state]}`}
            data-testid="system-status-badge"
          >
            <span className={`h-2 w-2 rounded-full ${dotStyles[state]}`} />
            {labelMap[state]}
          </span>

          {timescaledb && (
            <span className="rounded border border-zinc-800 bg-zinc-900/80 px-2.5 py-1 text-zinc-300 tabular-nums">
              TimescaleDB:{' '}
              <strong className={timescaledb.status === 'up' ? 'text-emerald-400' : 'text-rose-400'}>
                {timescaledb.status.toUpperCase()}
              </strong>
              {timescaledb.latency_ms !== null ? ` (${timescaledb.latency_ms}ms)` : ''}
            </span>
          )}

          {redis && (
            <span className="rounded border border-zinc-800 bg-zinc-900/80 px-2.5 py-1 text-zinc-300 tabular-nums">
              Redis:{' '}
              <strong className={redis.status === 'up' ? 'text-emerald-400' : 'text-rose-400'}>
                {redis.status.toUpperCase()}
              </strong>
              {redis.latency_ms !== null ? ` (${redis.latency_ms}ms)` : ''}
            </span>
          )}

          {errorMessage && (
            <span className="text-rose-400">{errorMessage}</span>
          )}

          <button
            type="button"
            onClick={() => void checkHealth()}
            className="rounded border border-zinc-800 bg-zinc-900 px-2.5 py-1 text-zinc-300 transition hover:border-zinc-700 hover:bg-zinc-800 hover:text-zinc-100"
          >
            Refresh
          </button>
        </div>
      </div>
    </header>
  );
}
