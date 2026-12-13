import asyncio
from datetime import UTC, datetime

from fastapi import APIRouter, Request, Response, status
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine

from scryer.cache import check_redis_health
from scryer.config import Settings
from scryer.db import check_db_health
from scryer.schemas.health import LiveResponse, ReadyResponse

router = APIRouter(prefix="/health", tags=["health"])


@router.get("/live", response_model=LiveResponse, status_code=status.HTTP_200_OK)
async def health_live(request: Request) -> LiveResponse:
    settings: Settings = request.app.state.settings
    return LiveResponse(
        status="alive",
        service=settings.app_name,
        timestamp_utc=datetime.now(UTC),
    )


@router.get("/ready", response_model=ReadyResponse)
async def health_ready(request: Request, response: Response) -> ReadyResponse:
    settings: Settings = request.app.state.settings
    db_engine: AsyncEngine = request.app.state.db_engine
    redis_client: Redis = request.app.state.redis_client
    timeout = settings.health_check_timeout_seconds

    db_status, redis_status = await asyncio.gather(
        check_db_health(db_engine, timeout),
        check_redis_health(redis_client, timeout),
    )

    is_ready = db_status.status == "up" and redis_status.status == "up"
    if not is_ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    return ReadyResponse(
        status="ready" if is_ready else "degraded",
        service=settings.app_name,
        timestamp_utc=datetime.now(UTC),
        dependencies={
            "timescaledb": db_status,
            "redis": redis_status,
        },
    )
