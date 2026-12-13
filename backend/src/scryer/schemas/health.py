from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict


class LiveResponse(BaseModel):
    model_config = ConfigDict(strict=True)

    status: Literal["alive"]
    service: str
    timestamp_utc: datetime


class DependencyHealth(BaseModel):
    model_config = ConfigDict(strict=True)

    status: Literal["up", "down"]
    latency_ms: float | None = None
    detail: str | None = None


class ReadyResponse(BaseModel):
    model_config = ConfigDict(strict=True)

    status: Literal["ready", "degraded"]
    service: str
    timestamp_utc: datetime
    dependencies: dict[str, DependencyHealth]
