import asyncio
import time

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from scryer.schemas.health import DependencyHealth


class Base(DeclarativeBase):
    """Declarative base for SQLAlchemy models."""


def create_db_engine(database_url: str) -> AsyncEngine:
    return create_async_engine(
        database_url,
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=10,
    )


async def check_db_health(engine: AsyncEngine, timeout_seconds: float) -> DependencyHealth:
    started = time.perf_counter()
    try:

        async def _probe() -> None:
            async with engine.connect() as conn:
                await conn.execute(text("SELECT 1"))

        await asyncio.wait_for(_probe(), timeout=timeout_seconds)
        latency_ms = round((time.perf_counter() - started) * 1000, 2)
        return DependencyHealth(status="up", latency_ms=latency_ms)
    except Exception as exc:
        return DependencyHealth(status="down", detail=type(exc).__name__)
