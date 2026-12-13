export type DependencyStatus = 'up' | 'down';

export interface DependencyHealth {
  status: DependencyStatus;
  latency_ms: number | null;
  detail: string | null;
}

export interface ReadyResponse {
  status: 'ready' | 'degraded';
  service: string;
  timestamp_utc: string;
  dependencies: Record<string, DependencyHealth>;
}
