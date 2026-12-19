import { useCallback, useEffect, useRef, useState } from 'react';
import { MarketApiError } from '../lib/marketApi';
import { fetchLatestFxRates } from '../lib/portfolioApi';
import type { FxLatestResponse } from '../types/portfolio';
import type { ApiErrorState } from './usePortfolioSummary';

export interface UseFxRatesResult {
  data: FxLatestResponse | null;
  loading: boolean;
  error: ApiErrorState | null;
  refresh: () => void;
}

const DEFAULT_POLL_INTERVAL_MS = 60_000;

export function useFxRates(pollIntervalMs = DEFAULT_POLL_INTERVAL_MS): UseFxRatesResult {
  const [data, setData] = useState<FxLatestResponse | null>(null);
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
        const res = await fetchLatestFxRates(controller.signal);
        if (isDisposed || controller.signal.aborted) {
          return;
        }
        setData(res);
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
