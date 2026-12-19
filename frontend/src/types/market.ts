import type { components } from './api.generated';

export type CandleInterval = components['schemas']['MarketCandlesResponse']['interval'];
export type FeedStatus = 'LIVE' | 'RECONNECTING' | 'STALE';
export type TimezoneMode = 'UTC' | 'LOCAL';

export type ChartCandle = components['schemas']['CandleDTO'];
export type InstrumentDTO = components['schemas']['InstrumentDTO'];
export type InstrumentsResponse = components['schemas']['InstrumentsResponse'];
export type MarketCandlesResponse = components['schemas']['MarketCandlesResponse'];
export type ApiErrorPayload = {
  error_code: string;
  meta: Record<string, unknown>;
};

export interface WsCandleMessage {
  type: 'candle';
  symbol: string;
  interval: '1m';
  status: 'LIVE' | 'STALE';
  server_time: number;
  candle: ChartCandle;
}

export interface WsHeartbeatMessage {
  type: 'heartbeat';
  symbol: string;
  status: 'LIVE' | 'STALE';
  last_tick_time: number | null;
  server_time: number;
}

export type WsMarketMessage = WsCandleMessage | WsHeartbeatMessage;
