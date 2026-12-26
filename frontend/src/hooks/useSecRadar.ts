import { useCallback, useEffect, useRef, useState } from 'react';
import { MarketApiError } from '../lib/marketApi';
import { fetchSecClusters, fetchSecForm4 } from '../lib/secApi';
import type { SecForm4TransactionDTO, SecInsiderClusterDTO } from '../types/sec';
import type { ApiErrorState } from './usePortfolioSummary';

const DEFAULT_POLL_INTERVAL_MS = 300_000;
const DEFAULT_CLUSTER_DAYS = 30;
const DEFAULT_FORM4_LIMIT = 50;

export interface UseSecRadarResult {
  clusters: SecInsiderClusterDTO[];
  transactions: SecForm4TransactionDTO[];
  windowDays: number;
  minInsiders: number;
  minTotalValueUsd: string;
  loading: boolean;
  error: ApiErrorState | null;
  refresh: () => void;
}

export function useSecRadar(pollIntervalMs = DEFAULT_POLL_INTERVAL_MS): UseSecRadarResult {
  const [clusters, setClusters] = useState<SecInsiderClusterDTO[]>([]);
  const [transactions, setTransactions] = useState<SecForm4TransactionDTO[]>([]);
  const [windowDays, setWindowDays] = useState<number>(14);
  const [minInsiders, setMinInsiders] = useState<number>(2);
  const [minTotalValueUsd, setMinTotalValueUsd] = useState<string>('50000');
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<ApiErrorState | null>(null);
  const [reloadToken, setReloadToken] = useState<number>(0);

  const hasLoadedRef = useRef<boolean>(false);

  const refresh = useCallback(() => {
    setError(null);
    if (!hasLoadedRef.current) {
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

      if (isInitialOrRetry && !hasLoadedRef.current) {
        setLoading(true);
      }

      try {
        const [clustersRes, form4Res] = await Promise.all([
          fetchSecClusters({ days: DEFAULT_CLUSTER_DAYS }, controller.signal),
          fetchSecForm4({ limit: DEFAULT_FORM4_LIMIT }, controller.signal),
        ]);

        if (isDisposed || controller.signal.aborted) {
          return;
        }

        hasLoadedRef.current = true;
        setClusters(clustersRes.clusters);
        setWindowDays(clustersRes.window_days);
        setMinInsiders(clustersRes.min_insiders);
        setMinTotalValueUsd(clustersRes.min_total_value_usd);
        setTransactions(form4Res.transactions);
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

  return {
    clusters,
    transactions,
    windowDays,
    minInsiders,
    minTotalValueUsd,
    loading,
    error,
    refresh,
  };
}
