from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

SystemStatus = Literal["OK", "DEGRADED", "DOWN"]


class DependencyHealthV1(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: SystemStatus
    latency_ms: float | None = None
    error_code: str | None = None


class WorkerHealthDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: SystemStatus
    last_success_at: int | None = None
    feed_staleness_seconds: float | None = None
    consecutive_errors: int = Field(default=0, ge=0)
    last_error_code: str | None = None


class SystemHealthResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: SystemStatus
    service: str
    timestamp_utc: int
    uptime_seconds: int = Field(ge=0)
    ws_active_connections: int = Field(ge=0)
    dependencies: dict[str, DependencyHealthV1]
    workers: dict[str, WorkerHealthDTO]
