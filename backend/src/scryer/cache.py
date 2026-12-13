import asyncio
import time

from redis.asyncio import Redis

from scryer.schemas.health import DependencyHealth


def create_redis_client(redis_url: str) -> Redis:
    return Redis.from_url(redis_url, decode_responses=True)


async def check_redis_health(client: Redis, timeout_seconds: float) -> DependencyHealth:
    started = time.perf_counter()
    try:
        pong = await asyncio.wait_for(client.ping(), timeout=timeout_seconds)
        if not pong:
            return DependencyHealth(status="down", detail="unexpected_ping_response")
        latency_ms = round((time.perf_counter() - started) * 1000, 2)
        return DependencyHealth(status="up", latency_ms=latency_ms)
    except Exception as exc:
        return DependencyHealth(status="down", detail=type(exc).__name__)
