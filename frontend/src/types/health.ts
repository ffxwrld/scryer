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

export type SystemStatus = 'OK' | 'DEGRADED' | 'DOWN';
export type WorkerName =
  | 'binance_ws'
  | 'equity_feed'
  | 'nbp_fx'
  | 'anomaly_engine'
  | 'alert_dispatcher'
  | 'sec_edgar';

export interface DependencyHealthV1 {
  status: SystemStatus;
  latency_ms: number | null;
  error_code: string | null;
}

export interface WorkerHealthDTO {
  status: SystemStatus;
  last_success_at: number | null;
  feed_staleness_seconds: number | null;
  consecutive_errors: number;
  last_error_code: string | null;
}

export interface SystemHealthResponse {
  status: SystemStatus;
  service: string;
  timestamp_utc: number;
  uptime_seconds: number;
  ws_active_connections: number;
  dependencies: Record<string, DependencyHealthV1>;
  workers: Record<string, WorkerHealthDTO>;
}
