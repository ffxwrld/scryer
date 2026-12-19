import { useEffect, useRef, useState } from 'react';
import type {
  FeedStatus,
  WsCandleMessage,
  WsHeartbeatMessage,
  WsMarketMessage,
} from '../types/market';

const STALE_WATCHDOG_MS = 20_000;
const WATCHDOG_INTERVAL_MS = 2_000;
const INITIAL_BACKOFF_MS = 1_000;
const MAX_BACKOFF_MS = 30_000;
const UI_THROTTLE_MS = 150;

export function buildMarketWsUrl(symbol: string): string {
  const encodedSymbol = encodeURIComponent(symbol.trim().toUpperCase());
  const configuredBase = (import.meta.env.VITE_API_BASE_URL as string | undefined) ?? '';

  if (configuredBase.trim().length > 0) {
    const parsed = new URL(configuredBase, window.location.origin);
    const wsProtocol = parsed.protocol === 'https:' ? 'wss:' : 'ws:';
    return `${wsProtocol}//${parsed.host}/ws/market/${encodedSymbol}`;
  }

  const wsProtocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  return `${wsProtocol}//${window.location.host}/ws/market/${encodedSymbol}`;
}

export interface MarketStreamState {
  feedStatus: FeedStatus;
  lastPrice: string | null;
  lastTickTime: number | null;
  serverLatencyMs: number | null;
}

export interface UseMarketStreamOptions {
  symbol: string;
  onCandle: (msg: WsCandleMessage) => void;
}

export function useMarketStream({ symbol, onCandle }: UseMarketStreamOptions): MarketStreamState {
  const onCandleRef = useRef(onCandle);
  onCandleRef.current = onCandle;

  const [state, setState] = useState<MarketStreamState>({
    feedStatus: 'RECONNECTING',
    lastPrice: null,
    lastTickTime: null,
    serverLatencyMs: null,
  });

  useEffect(() => {
    let isDisposed = false;
    let socket: WebSocket | null = null;
    let reconnectTimer: number | null = null;
    let uiFlushTimer: number | null = null;
    let backoffMs = INITIAL_BACKOFF_MS;
    let lastFrameAtMs = Date.now();
    let lastUiFlushAtMs = 0;

    const pendingUi: {
      dirty: boolean;
      feedStatus: FeedStatus;
      lastPrice: string | null;
      lastTickTime: number | null;
      serverLatencyMs: number | null;
    } = {
      dirty: false,
      feedStatus: 'RECONNECTING',
      lastPrice: null,
      lastTickTime: null,
      serverLatencyMs: null,
    };

    setState({
      feedStatus: 'RECONNECTING',
      lastPrice: null,
      lastTickTime: null,
      serverLatencyMs: null,
    });

    const flushUiNow = () => {
      if (isDisposed) {
        return;
      }
      if (uiFlushTimer !== null) {
        window.clearTimeout(uiFlushTimer);
        uiFlushTimer = null;
      }
      pendingUi.dirty = false;
      lastUiFlushAtMs = Date.now();
      setState({
        feedStatus: pendingUi.feedStatus,
        lastPrice: pendingUi.lastPrice,
        lastTickTime: pendingUi.lastTickTime,
        serverLatencyMs: pendingUi.serverLatencyMs,
      });
    };

    const scheduleUiFlush = (immediate = false) => {
      if (isDisposed) {
        return;
      }
      const elapsed = Date.now() - lastUiFlushAtMs;
      if (immediate || elapsed >= UI_THROTTLE_MS) {
        flushUiNow();
        return;
      }
      if (uiFlushTimer === null) {
        pendingUi.dirty = true;
        uiFlushTimer = window.setTimeout(() => {
          uiFlushTimer = null;
          if (pendingUi.dirty) {
            flushUiNow();
          }
        }, UI_THROTTLE_MS - elapsed);
      }
    };

    const scheduleReconnect = () => {
      if (isDisposed || reconnectTimer !== null) {
        return;
      }
      const jitter = 0.8 + Math.random() * 0.4;
      const delay = Math.min(MAX_BACKOFF_MS, Math.round(backoffMs * jitter));
      backoffMs = Math.min(MAX_BACKOFF_MS, backoffMs * 2);

      pendingUi.feedStatus = 'RECONNECTING';
      scheduleUiFlush(true);

      reconnectTimer = window.setTimeout(() => {
        reconnectTimer = null;
        connect();
      }, delay);
    };

    const handleHeartbeat = (msg: WsHeartbeatMessage) => {
      const nextStatus: FeedStatus = msg.status === 'LIVE' ? 'LIVE' : 'STALE';
      const statusChanged = nextStatus !== pendingUi.feedStatus;
      pendingUi.feedStatus = nextStatus;
      if (msg.last_tick_time !== null) {
        pendingUi.lastTickTime = msg.last_tick_time;
      }
      const rawLatency = Date.now() - msg.server_time * 1000;
      pendingUi.serverLatencyMs = rawLatency >= 0 && rawLatency < 60_000 ? rawLatency : null;
      scheduleUiFlush(statusChanged);
    };

    const handleCandle = (msg: WsCandleMessage) => {
      onCandleRef.current(msg);
      const nextStatus: FeedStatus = msg.status === 'LIVE' ? 'LIVE' : 'STALE';
      const statusChanged = nextStatus !== pendingUi.feedStatus;
      pendingUi.feedStatus = nextStatus;
      pendingUi.lastPrice = msg.candle.close;
      pendingUi.lastTickTime = msg.candle.time;
      const rawLatency = Date.now() - msg.server_time * 1000;
      pendingUi.serverLatencyMs = rawLatency >= 0 && rawLatency < 60_000 ? rawLatency : null;
      scheduleUiFlush(statusChanged);
    };

    const connect = () => {
      if (isDisposed) {
        return;
      }
      const wsUrl = buildMarketWsUrl(symbol);
      try {
        socket = new WebSocket(wsUrl);
      } catch {
        scheduleReconnect();
        return;
      }

      socket.onopen = () => {
        if (isDisposed) {
          socket?.close();
          return;
        }
        backoffMs = INITIAL_BACKOFF_MS;
        lastFrameAtMs = Date.now();
      };

      socket.onmessage = (event: MessageEvent<string>) => {
        if (isDisposed) {
          return;
        }
        lastFrameAtMs = Date.now();
        try {
          const parsed = JSON.parse(event.data) as WsMarketMessage;
          if (parsed.type === 'candle') {
            handleCandle(parsed);
          } else if (parsed.type === 'heartbeat') {
            handleHeartbeat(parsed);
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
          scheduleReconnect();
        }
      };
    };

    connect();

    const watchdogTimer = window.setInterval(() => {
      if (isDisposed) {
        return;
      }
      if (
        pendingUi.feedStatus === 'LIVE' &&
        Date.now() - lastFrameAtMs > STALE_WATCHDOG_MS
      ) {
        pendingUi.feedStatus = 'STALE';
        scheduleUiFlush(true);
      }
    }, WATCHDOG_INTERVAL_MS);

    return () => {
      isDisposed = true;
      window.clearInterval(watchdogTimer);
      if (reconnectTimer !== null) {
        window.clearTimeout(reconnectTimer);
      }
      if (uiFlushTimer !== null) {
        window.clearTimeout(uiFlushTimer);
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
  }, [symbol]);

  return state;
}
