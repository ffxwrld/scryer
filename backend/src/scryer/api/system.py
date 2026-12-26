import asyncio
from datetime import UTC, datetime

from fastapi import APIRouter, Request, status
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine

from scryer.cache import check_redis_health
from scryer.config import Settings
from scryer.db import check_db_health
from scryer.schemas.system_health import (
    DependencyHealthV1,
    SystemHealthResponse,
    SystemStatus,
)
from scryer.services.anomaly_ws_hub import AnomalyWsHub
from scryer.services.worker_health import WorkerHealthRegistry
from scryer.services.ws_hub import MarketWsHub

router = APIRouter(tags=["system"])


@router.get(
    "/api/v1/system/health",
    response_model=SystemHealthResponse,
    status_code=status.HTTP_200_OK,
)
async def get_system_health(request: Request) -> SystemHealthResponse:
    settings: Settings = request.app.state.settings
    db_engine: AsyncEngine = request.app.state.db_engine
    redis_client: Redis = request.app.state.redis_client
    ws_hub: MarketWsHub = request.app.state.ws_hub
    anomaly_ws_hub: AnomalyWsHub = request.app.state.anomaly_ws_hub
    worker_health: WorkerHealthRegistry = request.app.state.worker_health
    started_at: datetime = request.app.state.started_at

    timeout = settings.health_check_timeout_seconds
    db_probe, redis_probe = await asyncio.gather(
        check_db_health(db_engine, timeout),
        check_redis_health(redis_client, timeout),
    )

    timescaledb_dep = (
        DependencyHealthV1(
            status="OK",
            latency_ms=db_probe.latency_ms,
            error_code=None,
        )
        if db_probe.status == "up"
        else DependencyHealthV1(
            status="DOWN",
            latency_ms=None,
            error_code="ERR_DB_UNAVAILABLE",
        )
    )
    redis_dep = (
        DependencyHealthV1(
            status="OK",
            latency_ms=redis_probe.latency_ms,
            error_code=None,
        )
        if redis_probe.status == "up"
        else DependencyHealthV1(
            status="DOWN",
            latency_ms=None,
            error_code="ERR_REDIS_UNAVAILABLE",
        )
    )

    now_utc = datetime.now(UTC)
    dependencies = {
        "timescaledb": timescaledb_dep,
        "redis": redis_dep,
    }
    workers = worker_health.snapshot(now_utc)

    if timescaledb_dep.status == "DOWN" or redis_dep.status == "DOWN":
        global_status: SystemStatus = "DOWN"
    elif any(worker.status in ("DEGRADED", "DOWN") for worker in workers.values()):
        global_status = "DEGRADED"
    else:
        global_status = "OK"

    uptime_seconds = max(0, int((now_utc - started_at).total_seconds()))

    return SystemHealthResponse(
        status=global_status,
        service=settings.app_name,
        timestamp_utc=int(now_utc.timestamp()),
        uptime_seconds=uptime_seconds,
        ws_active_connections=ws_hub.active_connections + anomaly_ws_hub.active_connections,
        dependencies=dependencies,
        workers=workers,
    )
