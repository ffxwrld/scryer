import { useCallback, useEffect, useRef, useState } from 'react';
import { MarketApiError } from '../lib/marketApi';
import { fetchPortfolios } from '../lib/riskApi';
import type { PortfolioListItemDTO } from '../types/risk';
import type { ApiErrorState } from './usePortfolioSummary';

export interface UsePortfoliosResult {
  portfolios: PortfolioListItemDTO[];
  loading: boolean;
  error: ApiErrorState | null;
  refresh: () => void;
}

export function usePortfolios(): UsePortfoliosResult {
  const [portfolios, setPortfolios] = useState<PortfolioListItemDTO[]>([]);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<ApiErrorState | null>(null);
  const [reloadToken, setReloadToken] = useState<number>(0);

  const hasDataRef = useRef<boolean>(false);
  hasDataRef.current = portfolios.length > 0;

  const refresh = useCallback(() => {
    setError(null);
    if (!hasDataRef.current) {
      setLoading(true);
    }
    setReloadToken((prev) => prev + 1);
  }, []);

  useEffect(() => {
    let isDisposed = false;
    const controller = new AbortController();

    if (!hasDataRef.current) {
      setLoading(true);
    }

    fetchPortfolios(controller.signal)
      .then((res) => {
        if (isDisposed || controller.signal.aborted) {
          return;
        }
        setPortfolios(res.portfolios);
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
  }, [reloadToken]);

  return { portfolios, loading, error, refresh };
}
