import httpx
import pytest
from testcontainers.postgres import PostgresContainer
from testcontainers.redis import RedisContainer

from scryer.config import Settings
from scryer.main import create_app


@pytest.mark.asyncio
async def test_health_live_and_ready_with_real_timescaledb_and_redis() -> None:
    with (
        PostgresContainer(image="timescale/timescaledb:2.17.2-pg16") as pg_container,
        RedisContainer(image="redis:7.4-alpine") as redis_container,
    ):
        pg_url = pg_container.get_connection_url(driver="asyncpg")
        redis_host = redis_container.get_container_host_ip()
        redis_port = redis_container.get_exposed_port(6379)
        redis_url = f"redis://{redis_host}:{redis_port}/0"

        settings = Settings(
            database_url=pg_url,
            redis_url=redis_url,
            app_env="test",
        )
        app = create_app(settings=settings)

        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://testserver",
            ) as client,
        ):
            live_resp = await client.get("/health/live")
            assert live_resp.status_code == 200
            live_body = live_resp.json()
            assert live_body["status"] == "alive"
            assert live_body["service"] == "scryer-backend"

            ready_resp = await client.get("/health/ready")
            assert ready_resp.status_code == 200
            ready_body = ready_resp.json()
            assert ready_body["status"] == "ready"
            assert ready_body["dependencies"]["timescaledb"]["status"] == "up"
            assert ready_body["dependencies"]["redis"]["status"] == "up"
            assert ready_body["dependencies"]["timescaledb"]["latency_ms"] >= 0
            assert ready_body["dependencies"]["redis"]["latency_ms"] >= 0
