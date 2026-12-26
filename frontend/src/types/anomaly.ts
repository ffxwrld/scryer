export type AnomalyType =
  | 'VOLUME_SPIKE'
  | 'PRICE_MOVE'
  | 'PORTFOLIO_DRAWDOWN'
  | 'WEIGHT_DRIFT';

export type AnomalySeverity = 'MEDIUM' | 'HIGH' | 'CRITICAL';

export type DeliveryStatus = 'PENDING' | 'SENT' | 'SKIPPED' | 'FAILED';

export interface AnomalyEventDTO {
  id: string;
  detected_at: number;
  symbol: string;
  anomaly_type: AnomalyType;
  severity: AnomalySeverity;
  z_score: string | null;
  metric_value: string;
  baseline_mean: string | null;
  baseline_std: string | null;
  metadata: Record<string, unknown>;
  delivery_status: DeliveryStatus;
}

export interface AnomalyListResponse {
  anomalies: AnomalyEventDTO[];
}

export interface WsAnomalyMessage {
  type: 'anomaly';
  status: 'LIVE';
  server_time: number;
  anomaly: AnomalyEventDTO;
}

export interface WsAnomalyHeartbeatMessage {
  type: 'heartbeat';
  status: 'LIVE';
  server_time: number;
}

export type WsAnomalyEnvelope = WsAnomalyMessage | WsAnomalyHeartbeatMessage;
