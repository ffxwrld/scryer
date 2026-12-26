import { useCallback, useEffect, useRef, useState } from 'react';
import { fetchAnomalies } from '../lib/anomalyApi';
import { MarketApiError } from '../lib/marketApi';
import type { AnomalyEventDTO, WsAnomalyEnvelope } from '../types/anomaly';
import type { ApiErrorState } from './usePortfolioSummary';

const INITIAL_BACKOFF_MS = 1_000;
const MAX_BACKOFF_MS = 30_000;
const MAX_BUFFER_SIZE = 200;

export function buildAnomalyWsUrl(): string {
  const configuredBase = (import.meta.env.VITE_API_BASE_URL as string | undefined) ?? '';

  if (configuredBase.trim().length > 0) {
    const parsed = new URL(configuredBase, window.location.origin);
    const wsProtocol = parsed.protocol === 'https:' ? 'wss:' : 'ws:';
    return `${wsProtocol}//${parsed.host}/ws/anomalies`;
  }

  const wsProtocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  return `${wsProtocol}//${window.location.host}/ws/anomalies`;
}

function mergeAnomalies(
  existing: readonly AnomalyEventDTO[],
  incoming: readonly AnomalyEventDTO[],
): AnomalyEventDTO[] {
  const byId = new Map<string, AnomalyEventDTO>();
  for (const item of existing) {
    byId.set(item.id, item);
  }
  for (const item of incoming) {
    byId.set(item.id, item);
  }
  return Array.from(byId.values())
    .sort((a, b) => {
      if (b.detected_at !== a.detected_at) {
        return b.detected_at - a.detected_at;
      }
      return b.id.localeCompare(a.id);
    })
    .slice(0, MAX_BUFFER_SIZE);
}

export interface UseAnomalyStreamResult {
  anomalies: AnomalyEventDTO[];
  loading: boolean;
  error: ApiErrorState | null;
  wsConnected: boolean;
  unreadCount: number;
  markAllRead: () => void;
  refresh: () => void;
}

export function useAnomalyStream(limit = 50): UseAnomalyStreamResult {
  const [anomalies, setAnomalies] = useState<AnomalyEventDTO[]>([]);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<ApiErrorState | null>(null);
  const [wsConnected, setWsConnected] = useState<boolean>(false);
  const [unreadCount, setUnreadCount] = useState<number>(0);
  const [reloadToken, setReloadToken] = useState<number>(0);

  const knownIdsRef = useRef<Set<string>>(new Set());

  const markAllRead = useCallback(() => {
    setUnreadCount(0);
  }, []);

  const refresh = useCallback(() => {
    setError(null);
    setLoading(true);
    setReloadToken((prev) => prev + 1);
  }, []);

  // Fetch initial anomaly history
  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError(null);

    fetchAnomalies({ limit }, controller.signal)
      .then((res) => {
        if (controller.signal.aborted) {
          return;
        }
        setAnomalies((prev) => {
          const merged = mergeAnomalies(prev, res.anomalies);
          const nextIds = new Set<string>();
          for (const item of merged) {
            nextIds.add(item.id);
          }
          knownIdsRef.current = nextIds;
          return merged;
        });
        setError(null);
        setLoading(false);
      })
      .catch((err: unknown) => {
        if (err instanceof DOMException && err.name === 'AbortError') {
          return;
        }
        if (controller.signal.aborted) {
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
      controller.abort();
    };
  }, [limit, reloadToken]);

  // Connect to WS /ws/anomalies with exponential backoff + jitter
  useEffect(() => {
    let isDisposed = false;
    let socket: WebSocket | null = null;
    let reconnectTimer: number | null = null;
    let backoffMs = INITIAL_BACKOFF_MS;

    const scheduleReconnect = () => {
      if (isDisposed || reconnectTimer !== null) {
        return;
      }
      const jitter = 0.8 + Math.random() * 0.4;
      const delay = Math.min(MAX_BACKOFF_MS, Math.round(backoffMs * jitter));
      backoffMs = Math.min(MAX_BACKOFF_MS, backoffMs * 2);

      reconnectTimer = window.setTimeout(() => {
        reconnectTimer = null;
        connect();
      }, delay);
    };

    const connect = () => {
      if (isDisposed) {
        return;
      }
      const wsUrl = buildAnomalyWsUrl();
      try {
        socket = new WebSocket(wsUrl);
      } catch {
        setWsConnected(false);
        scheduleReconnect();
        return;
      }

      socket.onopen = () => {
        if (isDisposed) {
          socket?.close();
          return;
        }
        backoffMs = INITIAL_BACKOFF_MS;
        setWsConnected(true);
      };

      socket.onmessage = (event: MessageEvent<string>) => {
        if (isDisposed) {
          return;
        }
        try {
          const parsed = JSON.parse(event.data) as WsAnomalyEnvelope;
          if (parsed.type === 'anomaly' && parsed.anomaly) {
            const incoming = parsed.anomaly;
            const isNew = !knownIdsRef.current.has(incoming.id);
            knownIdsRef.current.add(incoming.id);
            setAnomalies((prev) => mergeAnomalies(prev, [incoming]));
            if (isNew) {
              setUnreadCount((prev) => prev + 1);
            }
          }
        } catch {
          // Ignore malformed JSON frames
        }
      };

      socket.onerror = () => {
        socket?.close();
      };

      socket.onclose = () => {
        socket = null;
        if (!isDisposed) {
          setWsConnected(false);
          scheduleReconnect();
        }
      };
    };

    connect();

    return () => {
      isDisposed = true;
      setWsConnected(false);
      if (reconnectTimer !== null) {
        window.clearTimeout(reconnectTimer);
      }
      if (socket) {
        socket.onopen = null;
        socket.onmessage = null;
        socket.onerror = null;
        socket.onclose = null;
        socket.close();
        socket = null;
      }
    };
  }, []);

  return {
    anomalies,
    loading,
    error,
    wsConnected,
    unreadCount,
    markAllRead,
    refresh,
  };
}
