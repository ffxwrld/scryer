import { useCallback, useEffect, useRef, useState } from 'react';
import { MarketApiError } from '../lib/marketApi';
import { fetchDemoPortfolioSummary } from '../lib/portfolioApi';
import type { PortfolioSummaryResponse } from '../types/portfolio';

export interface ApiErrorState {
  code: string;
  meta: Record<string, unknown>;
}

export interface UsePortfolioSummaryResult {
  data: PortfolioSummaryResponse | null;
  loading: boolean;
  error: ApiErrorState | null;
  refresh: () => void;
}

const DEFAULT_POLL_INTERVAL_MS = 15_000;

export function usePortfolioSummary(
  pollIntervalMs = DEFAULT_POLL_INTERVAL_MS,
): UsePortfolioSummaryResult {
  const [data, setData] = useState<PortfolioSummaryResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<ApiErrorState | null>(null);
  const [reloadToken, setReloadToken] = useState<number>(0);

  const hasDataRef = useRef<boolean>(false);
  hasDataRef.current = data !== null;

  const refresh = useCallback(() => {
    setError(null);
    if (!hasDataRef.current) {
      setLoading(true);
    }
    setReloadToken((prev) => prev + 1);
  }, []);

  useEffect(() => {
    let isDisposed = false;
    let activeController: AbortController | null = null;

    const load = async (isInitialOrRetry: boolean) => {
      activeController?.abort();
      const controller = new AbortController();
      activeController = controller;

      if (isInitialOrRetry && !hasDataRef.current) {
        setLoading(true);
      }

      try {
        const summary = await fetchDemoPortfolioSummary(controller.signal);
        if (isDisposed || controller.signal.aborted) {
          return;
        }
        setData(summary);
        setError(null);
        setLoading(false);
      } catch (err: unknown) {
        if (err instanceof DOMException && err.name === 'AbortError') {
          return;
        }
        if (isDisposed || controller.signal.aborted) {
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

    void load(true);

    const timer = window.setInterval(() => {
      void load(false);
    }, pollIntervalMs);

    return () => {
      isDisposed = true;
      window.clearInterval(timer);
      activeController?.abort();
    };
  }, [pollIntervalMs, reloadToken]);

  return { data, loading, error, refresh };
}
