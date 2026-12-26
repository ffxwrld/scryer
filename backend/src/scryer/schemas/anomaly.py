from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from scryer.schemas.market import PlainDecimal

AnomalyType = Literal["VOLUME_SPIKE", "PRICE_MOVE", "PORTFOLIO_DRAWDOWN", "WEIGHT_DRIFT"]
AnomalySeverity = Literal["MEDIUM", "HIGH", "CRITICAL"]
DeliveryStatus = Literal["PENDING", "SENT", "SKIPPED", "FAILED"]


class AnomalyEventDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    detected_at: int
    symbol: str
    anomaly_type: AnomalyType
    severity: AnomalySeverity
    z_score: PlainDecimal | None = None
    metric_value: PlainDecimal
    baseline_mean: PlainDecimal | None = None
    baseline_std: PlainDecimal | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    delivery_status: DeliveryStatus


class AnomalyListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    anomalies: list[AnomalyEventDTO]


class WsAnomalyMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["anomaly"] = "anomaly"
    status: Literal["LIVE"] = "LIVE"
    server_time: int
    anomaly: AnomalyEventDTO


class WsAnomalyHeartbeatMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["heartbeat"] = "heartbeat"
    status: Literal["LIVE"] = "LIVE"
    server_time: int
