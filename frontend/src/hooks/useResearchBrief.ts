import { useCallback, useEffect, useRef, useState } from 'react';
import { MarketApiError } from '../lib/marketApi';
import { fetchCachedResearchBrief, generateResearchBrief } from '../lib/researchApi';
import type { ResearchBriefResponse, ResearchLang } from '../types/research';
import type { ApiErrorState } from './usePortfolioSummary';

export interface UseResearchBriefResult {
  brief: ResearchBriefResponse | null;
  loading: boolean;
  generating: boolean;
  error: ApiErrorState | null;
  generate: (forceRefresh?: boolean) => Promise<void>;
  refresh: () => void;
}

export function useResearchBrief(
  symbol: string,
  lang: ResearchLang,
): UseResearchBriefResult {
  const normalizedSymbol = symbol.trim().toUpperCase();

  const [brief, setBrief] = useState<ResearchBriefResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(normalizedSymbol.length > 0);
  const [generating, setGenerating] = useState<boolean>(false);
  const [error, setError] = useState<ApiErrorState | null>(null);
  const [reloadToken, setReloadToken] = useState<number>(0);

  const generateControllerRef = useRef<AbortController | null>(null);
  const contextEpochRef = useRef<number>(0);

  const refresh = useCallback(() => {
    setError(null);
    setReloadToken((prev) => prev + 1);
  }, []);

  // Automatically checks cached brief via GET only (never triggers POST on mount/switch)
  useEffect(() => {
    contextEpochRef.current += 1;
    const epoch = contextEpochRef.current;

    generateControllerRef.current?.abort();
    generateControllerRef.current = null;
    setGenerating(false);

    if (!normalizedSymbol) {
      setBrief(null);
      setError(null);
      setLoading(false);
      return;
    }

    let isDisposed = false;
    const controller = new AbortController();

    setBrief(null);
    setError(null);
    setLoading(true);

    const loadCached = async () => {
      try {
        const cachedBrief = await fetchCachedResearchBrief(
          normalizedSymbol,
          lang,
          controller.signal,
        );
        if (isDisposed || controller.signal.aborted || contextEpochRef.current !== epoch) {
          return;
        }
        setBrief(cachedBrief);
        setError(null);
        setLoading(false);
      } catch (err: unknown) {
        if (err instanceof DOMException && err.name === 'AbortError') {
          return;
        }
        if (isDisposed || controller.signal.aborted || contextEpochRef.current !== epoch) {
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

    void loadCached();

    return () => {
      isDisposed = true;
      controller.abort();
      generateControllerRef.current?.abort();
    };
  }, [normalizedSymbol, lang, reloadToken]);

  // Explicit user-initiated generation (POST)
  const generate = useCallback(
    async (forceRefresh = false) => {
      if (!normalizedSymbol) {
        return;
      }

      const epoch = contextEpochRef.current;
      generateControllerRef.current?.abort();
      const controller = new AbortController();
      generateControllerRef.current = controller;

      setGenerating(true);
      setError(null);

      try {
        const result = await generateResearchBrief(
          normalizedSymbol,
          { lang, force_refresh: forceRefresh },
          controller.signal,
        );
        if (controller.signal.aborted || contextEpochRef.current !== epoch) {
          return;
        }
        setBrief(result);
        setError(null);
        setGenerating(false);
      } catch (err: unknown) {
        if (err instanceof DOMException && err.name === 'AbortError') {
          return;
        }
        if (controller.signal.aborted || contextEpochRef.current !== epoch) {
          return;
        }
        if (err instanceof MarketApiError) {
          setError({ code: err.errorCode, meta: err.meta });
        } else {
          setError({ code: 'ERR_UNKNOWN', meta: {} });
        }
        setGenerating(false);
      }
    },
    [normalizedSymbol, lang],
  );

  return {
    brief,
    loading,
    generating,
    error,
    generate,
    refresh,
  };
}
