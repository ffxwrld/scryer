from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from testcontainers.postgres import PostgresContainer
from testcontainers.redis import RedisContainer

from scryer.config import Settings

TIMESCALE_IMAGE = "timescale/timescaledb:2.17.2-pg16"
REDIS_IMAGE = "redis:7.4-alpine"
BACKEND_ROOT = Path(__file__).resolve().parent.parent


def run_alembic_upgrade(pg_url: str, revision: str = "head") -> None:
    """Run Alembic migrations synchronously outside any active asyncio event loop."""
    previous_database_url = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = pg_url
    try:
        alembic_cfg = Config(str(BACKEND_ROOT / "alembic.ini"))
        alembic_cfg.set_main_option("script_location", str(BACKEND_ROOT / "alembic"))
        command.upgrade(alembic_cfg, revision)
    finally:
        if previous_database_url is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = previous_database_url


@pytest.fixture(scope="module")
def migrated_timescaledb_url() -> Iterator[str]:
    """Spin up a real TimescaleDB container and run Alembic upgrade head."""
    with PostgresContainer(image=TIMESCALE_IMAGE) as pg_container:
        pg_url = str(pg_container.get_connection_url(driver="asyncpg"))
        run_alembic_upgrade(pg_url, "head")
        yield pg_url


@pytest.fixture(scope="module")
def redis_test_url() -> Iterator[str]:
    """Spin up a real Redis container for integration tests."""
    with RedisContainer(image=REDIS_IMAGE) as redis_container:
        redis_host = redis_container.get_container_host_ip()
        redis_port = redis_container.get_exposed_port(6379)
        yield f"redis://{redis_host}:{redis_port}/0"


@pytest.fixture
def settings_factory(
    migrated_timescaledb_url: str,
    redis_test_url: str,
) -> Callable[..., Settings]:
    """Return a factory creating test Settings with market workers disabled."""

    def _create_settings(
        *,
        enable_market_workers: bool = False,
        ws_heartbeat_seconds: float = 15.0,
        feed_stale_threshold_seconds: float = 15.0,
        tracked_crypto_symbols: str = "BTCUSDT,ETHUSDT",
        backfill_limit: int = 500,
    ) -> Settings:
        return Settings(
            database_url=migrated_timescaledb_url,
            redis_url=redis_test_url,
            app_env="test",
            enable_market_workers=enable_market_workers,
            ws_heartbeat_seconds=ws_heartbeat_seconds,
            feed_stale_threshold_seconds=feed_stale_threshold_seconds,
            tracked_crypto_symbols=tracked_crypto_symbols,
            backfill_limit=backfill_limit,
        )

    return _create_settings
