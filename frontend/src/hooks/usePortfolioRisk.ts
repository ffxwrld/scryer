import { useCallback, useEffect, useState } from 'react';
import { MarketApiError } from '../lib/marketApi';
import { fetchPortfolioRisk } from '../lib/riskApi';
import type { PortfolioRiskResponse } from '../types/risk';
import type { ApiErrorState } from './usePortfolioSummary';

export interface UsePortfolioRiskResult {
  data: PortfolioRiskResponse | null;
  loading: boolean;
  error: ApiErrorState | null;
  refresh: () => void;
}

export function usePortfolioRisk(
  portfolioId: string | null,
  seed: number | null = null,
): UsePortfolioRiskResult {
  const [data, setData] = useState<PortfolioRiskResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(Boolean(portfolioId));
  const [error, setError] = useState<ApiErrorState | null>(null);
  const [reloadToken, setReloadToken] = useState<number>(0);

  const refresh = useCallback(() => {
    setError(null);
    setLoading(true);
    setReloadToken((prev) => prev + 1);
  }, []);

  useEffect(() => {
    if (!portfolioId) {
      setData(null);
      setError(null);
      setLoading(false);
      return;
    }

    let isDisposed = false;
    const controller = new AbortController();

    setData((prev) => (prev && prev.portfolio_id === portfolioId ? prev : null));
    setError(null);
    setLoading(true);

    fetchPortfolioRisk(portfolioId, seed, controller.signal)
      .then((res) => {
        if (isDisposed || controller.signal.aborted) {
          return;
        }
        setData(res);
        setError(null);
        setLoading(false);
      })
      .catch((err: unknown) => {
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
      });

    return () => {
      isDisposed = true;
      controller.abort();
    };
  }, [portfolioId, seed, reloadToken]);

  return { data, loading, error, refresh };
}
