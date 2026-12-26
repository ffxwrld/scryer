from __future__ import annotations

import asyncio
import socket
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any, cast

import httpx
import pytest
import uvicorn
import websockets
from testcontainers.postgres import PostgresContainer
from testcontainers.redis import RedisContainer

from scryer.config import Settings
from scryer.main import create_app
from scryer.schemas.system_health import SystemHealthResponse
from scryer.services.worker_health import WorkerHealthRegistry

_EXPECTED_WORKERS = (
    "binance_ws",
    "equity_feed",
    "nbp_fx",
    "anomaly_engine",
    "alert_dispatcher",
    "sec_edgar",
)
_FORBIDDEN_INTERNAL_MARKERS = (
    "Traceback",
    "Exception",
    "OperationalError",
    "ConnectionRefusedError",
    "TimeoutError",
    "asyncpg",
    "psycopg",
    "redis.exceptions",
)


class _NoSignalUvicornServer(uvicorn.Server):
    """Uvicorn server variant that does not override pytest signal handlers."""

    def install_signal_handlers(self) -> None:
        return None


def _as_dict(raw: object) -> dict[str, Any]:
    assert isinstance(raw, dict)
    return cast(dict[str, Any], raw)


def _assert_no_leaked_internals(raw_text: str, payload: SystemHealthResponse) -> None:
    for marker in _FORBIDDEN_INTERNAL_MARKERS:
        assert marker not in raw_text, f"Unexpected internal marker leaked: {marker}"

    for dep_name, dep in payload.dependencies.items():
        if dep.error_code is not None:
            assert dep.error_code.startswith("ERR_"), (
                f"Dependency {dep_name} error_code must be ERR_*, got {dep.error_code}"
            )
            assert " " not in dep.error_code

    for worker_name, worker in payload.workers.items():
        if worker.last_error_code is not None:
            assert worker.last_error_code.startswith("ERR_"), (
                f"Worker {worker_name} last_error_code must be ERR_*, got {worker.last_error_code}"
            )
            assert " " not in worker.last_error_code


@pytest.mark.asyncio
async def test_system_health_payload_dependencies_and_initial_state(
    settings_factory: Callable[..., Settings],
) -> None:
    app = create_app(settings=settings_factory(enable_market_workers=False))

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client,
    ):
        resp = await client.get("/api/v1/system/health")
        assert resp.status_code == 200

        parsed = SystemHealthResponse.model_validate(resp.json())
        _assert_no_leaked_internals(resp.text, parsed)

        assert parsed.service == "scryer-backend"
        assert parsed.timestamp_utc > 0
        assert parsed.uptime_seconds >= 0
        assert parsed.ws_active_connections == 0

        assert set(parsed.dependencies.keys()) == {"timescaledb", "redis"}
        assert parsed.dependencies["timescaledb"].status == "OK"
        assert parsed.dependencies["timescaledb"].latency_ms is not None
        assert parsed.dependencies["timescaledb"].latency_ms >= 0.0
        assert parsed.dependencies["timescaledb"].error_code is None

        assert parsed.dependencies["redis"].status == "OK"
        assert parsed.dependencies["redis"].latency_ms is not None
        assert parsed.dependencies["redis"].latency_ms >= 0.0
        assert parsed.dependencies["redis"].error_code is None

        assert set(parsed.workers.keys()) == set(_EXPECTED_WORKERS)
        for worker_name in _EXPECTED_WORKERS:
            worker = parsed.workers[worker_name]
            assert worker.status == "DEGRADED"
            assert worker.last_success_at is None
            assert worker.feed_staleness_seconds is None
            assert worker.consecutive_errors == 0
            assert worker.last_error_code is None

        assert parsed.status == "DEGRADED"


@pytest.mark.asyncio
async def test_system_health_worker_transitions_and_threshold_differentiation(
    settings_factory: Callable[..., Settings],
) -> None:
    settings = settings_factory(
        enable_market_workers=False,
        feed_stale_threshold_seconds=15.0,
    )
    app = create_app(settings=settings)

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client,
    ):
        registry: WorkerHealthRegistry = app.state.worker_health
        assert isinstance(registry, WorkerHealthRegistry)

        now = datetime.now(UTC)
        for worker_name in _EXPECTED_WORKERS:
            registry.record_success(worker_name, at=now)

        ok_resp = await client.get("/api/v1/system/health")
        assert ok_resp.status_code == 200
        ok_payload = SystemHealthResponse.model_validate(ok_resp.json())
        _assert_no_leaked_internals(ok_resp.text, ok_payload)
        assert ok_payload.status == "OK"
        for worker_name in _EXPECTED_WORKERS:
            worker = ok_payload.workers[worker_name]
            assert worker.status == "OK"
            assert worker.last_success_at == int(now.timestamp())
            assert worker.feed_staleness_seconds is not None
            assert worker.feed_staleness_seconds >= 0.0
            assert worker.consecutive_errors == 0
            assert worker.last_error_code is None

        # Simulate stale + errored binance_ws (> 30s and >= 3 errors) -> DOWN, global DEGRADED
        stale_t = datetime.now(UTC) - timedelta(seconds=35)
        registry.record_success("binance_ws", at=stale_t)
        for _ in range(3):
            registry.record_error("binance_ws", "ERR_BINANCE_WS_DISCONNECTED")

        degraded_resp = await client.get("/api/v1/system/health")
        assert degraded_resp.status_code == 200
        degraded_payload = SystemHealthResponse.model_validate(degraded_resp.json())
        _assert_no_leaked_internals(degraded_resp.text, degraded_payload)
        assert degraded_payload.status == "DEGRADED"
        assert degraded_payload.workers["binance_ws"].status == "DOWN"
        assert degraded_payload.workers["binance_ws"].consecutive_errors == 3
        assert (
            degraded_payload.workers["binance_ws"].last_error_code == "ERR_BINANCE_WS_DISCONNECTED"
        )
        assert degraded_payload.workers["equity_feed"].status == "OK"
        assert degraded_payload.workers["nbp_fx"].status == "OK"
        assert degraded_payload.workers["anomaly_engine"].status == "OK"
        assert degraded_payload.workers["alert_dispatcher"].status == "OK"
        assert degraded_payload.workers["sec_edgar"].status == "OK"

    # Deterministic threshold differentiation on WorkerHealthRegistry
    unit_registry = WorkerHealthRegistry(settings)
    t0 = datetime(2026, 12, 19, 12, 0, 0, tzinfo=UTC)

    # Startup never succeeded: < 3 errors -> DEGRADED, >= 3 errors -> DOWN
    unit_registry.record_error("nbp_fx", "ERR_NBP_FX_WORKER_FAILED", at=t0)
    unit_registry.record_error("nbp_fx", "ERR_NBP_FX_WORKER_FAILED", at=t0 + timedelta(seconds=1))
    assert unit_registry.snapshot(now_utc=t0 + timedelta(seconds=2))["nbp_fx"].status == "DEGRADED"
    unit_registry.record_error("nbp_fx", "ERR_NBP_FX_WORKER_FAILED", at=t0 + timedelta(seconds=2))
    assert unit_registry.snapshot(now_utc=t0 + timedelta(seconds=3))["nbp_fx"].status == "DOWN"

    # Reset all 6 workers to healthy at t0
    for worker_name in _EXPECTED_WORKERS:
        unit_registry.record_success(worker_name, at=t0)

    # binance_ws (threshold = 15s): OK at 15s, DEGRADED at 15.1s
    assert unit_registry.snapshot(now_utc=t0 + timedelta(seconds=15))["binance_ws"].status == "OK"
    snap_16s = unit_registry.snapshot(now_utc=t0 + timedelta(seconds=16))
    assert snap_16s["binance_ws"].status == "DEGRADED"
    assert snap_16s["binance_ws"].feed_staleness_seconds == 16.0
    assert snap_16s["equity_feed"].status == "OK"
    assert snap_16s["nbp_fx"].status == "OK"
    assert snap_16s["anomaly_engine"].status == "OK"
    assert snap_16s["alert_dispatcher"].status == "OK"
    assert snap_16s["sec_edgar"].status == "OK"

    # alert_dispatcher (threshold = 60s): OK at 60s, DEGRADED at 61s;
    # anomaly_engine (threshold = 90s): OK at 90s, DEGRADED at 91s
    assert (
        unit_registry.snapshot(now_utc=t0 + timedelta(seconds=60))["alert_dispatcher"].status
        == "OK"
    )
    snap_61s = unit_registry.snapshot(now_utc=t0 + timedelta(seconds=61))
    assert snap_61s["alert_dispatcher"].status == "DEGRADED"
    assert snap_61s["anomaly_engine"].status == "OK"
    assert (
        unit_registry.snapshot(now_utc=t0 + timedelta(seconds=90))["anomaly_engine"].status == "OK"
    )
    assert (
        unit_registry.snapshot(now_utc=t0 + timedelta(seconds=91))["anomaly_engine"].status
        == "DEGRADED"
    )

    # equity_feed & nbp_fx (threshold = 96h): still OK at 72h, DEGRADED after > 96h
    snap_72h = unit_registry.snapshot(now_utc=t0 + timedelta(hours=72))
    assert snap_72h["equity_feed"].status == "OK"
    assert snap_72h["nbp_fx"].status == "OK"
    assert snap_72h["binance_ws"].status == "DEGRADED"
    assert snap_72h["sec_edgar"].status == "DEGRADED"

    snap_97h = unit_registry.snapshot(now_utc=t0 + timedelta(hours=97))
    assert snap_97h["equity_feed"].status == "DEGRADED"
    assert snap_97h["nbp_fx"].status == "DEGRADED"

    # DOWN precedence requires consecutive_errors >= 3 AND staleness > 2 * threshold
    unit_registry.record_error(
        "binance_ws",
        "ERR_BINANCE_WS_DISCONNECTED",
        at=t0 + timedelta(seconds=20),
    )
    unit_registry.record_error(
        "binance_ws",
        "ERR_BINANCE_WS_DISCONNECTED",
        at=t0 + timedelta(seconds=21),
    )
    # Only 2 errors even past 2*15s -> DEGRADED
    assert (
        unit_registry.snapshot(now_utc=t0 + timedelta(seconds=40))["binance_ws"].status
        == "DEGRADED"
    )
    unit_registry.record_error(
        "binance_ws",
        "ERR_BINANCE_WS_DISCONNECTED",
        at=t0 + timedelta(seconds=22),
    )
    # 3 errors at <= 30s -> still DEGRADED
    assert (
        unit_registry.snapshot(now_utc=t0 + timedelta(seconds=30))["binance_ws"].status
        == "DEGRADED"
    )
    # 3 errors at > 30s -> DOWN
    assert unit_registry.snapshot(now_utc=t0 + timedelta(seconds=31))["binance_ws"].status == "DOWN"

    # equity_feed & nbp_fx need > 192h (2 * 96h) + >= 3 errors for DOWN
    for _ in range(3):
        unit_registry.record_error("equity_feed", "ERR_EQUITY_FEED_FETCH_FAILED", at=t0)
        unit_registry.record_error("nbp_fx", "ERR_NBP_FX_FETCH_FAILED", at=t0)
    assert (
        unit_registry.snapshot(now_utc=t0 + timedelta(hours=192))["equity_feed"].status
        == "DEGRADED"
    )
    assert unit_registry.snapshot(now_utc=t0 + timedelta(hours=192))["nbp_fx"].status == "DEGRADED"

    snap_193h = unit_registry.snapshot(now_utc=t0 + timedelta(hours=193))
    assert snap_193h["equity_feed"].status == "DOWN"
    assert snap_193h["equity_feed"].last_error_code == "ERR_EQUITY_FEED_FETCH_FAILED"
    assert snap_193h["nbp_fx"].status == "DOWN"
    assert snap_193h["nbp_fx"].last_error_code == "ERR_NBP_FX_FETCH_FAILED"

    # Transient error while fresh (staleness <= threshold) -> DEGRADED, then recovery -> OK
    t1 = t0 + timedelta(hours=200)
    unit_registry.record_success("binance_ws", at=t1)
    unit_registry.record_error(
        "binance_ws",
        "ERR_BINANCE_WS_DISCONNECTED",
        at=t1 + timedelta(seconds=5),
    )
    fresh_err_snap = unit_registry.snapshot(now_utc=t1 + timedelta(seconds=5))["binance_ws"]
    assert fresh_err_snap.status == "DEGRADED"
    assert fresh_err_snap.consecutive_errors == 1
    assert fresh_err_snap.feed_staleness_seconds == 5.0

    unit_registry.record_success("binance_ws", at=t1 + timedelta(seconds=10))
    recovered_snap = unit_registry.snapshot(now_utc=t1 + timedelta(seconds=10))["binance_ws"]
    assert recovered_snap.status == "OK"
    assert recovered_snap.consecutive_errors == 0
    assert recovered_snap.last_error_code is None

    # sec_edgar threshold = max(7200s, 2 * sec_poll_interval_seconds)
    # Default sec_poll_interval_seconds=1800.0 -> 7200.0s threshold
    t_sec = t0 + timedelta(hours=210)
    unit_registry.record_success("sec_edgar", at=t_sec)
    assert (
        unit_registry.snapshot(now_utc=t_sec + timedelta(seconds=3600))["sec_edgar"].status == "OK"
    )
    assert (
        unit_registry.snapshot(now_utc=t_sec + timedelta(seconds=7200))["sec_edgar"].status == "OK"
    )
    assert (
        unit_registry.snapshot(now_utc=t_sec + timedelta(seconds=7201))["sec_edgar"].status
        == "DEGRADED"
    )
    for err_i in range(3):
        unit_registry.record_error(
            "sec_edgar",
            "ERR_SEC_FETCH_FAILED",
            at=t_sec + timedelta(seconds=10 + err_i),
        )
    assert (
        unit_registry.snapshot(now_utc=t_sec + timedelta(seconds=14400))["sec_edgar"].status
        == "DEGRADED"
    )
    sec_down = unit_registry.snapshot(now_utc=t_sec + timedelta(seconds=14401))["sec_edgar"]
    assert sec_down.status == "DOWN"
    assert sec_down.consecutive_errors == 3
    assert sec_down.last_error_code == "ERR_SEC_FETCH_FAILED"

    # Scaled sec_poll_interval_seconds=5400.0 -> 10800.0s threshold (>= 2 * interval)
    scaled_settings = Settings(
        database_url=settings.database_url,
        redis_url=settings.redis_url,
        app_env="test",
        enable_market_workers=False,
        sec_poll_interval_seconds=5400.0,
    )
    scaled_registry = WorkerHealthRegistry(scaled_settings)
    scaled_registry.record_success("sec_edgar", at=t_sec)
    assert (
        scaled_registry.snapshot(now_utc=t_sec + timedelta(seconds=10800))["sec_edgar"].status
        == "OK"
    )
    assert (
        scaled_registry.snapshot(now_utc=t_sec + timedelta(seconds=10801))["sec_edgar"].status
        == "DEGRADED"
    )


@pytest.mark.asyncio
async def test_system_health_reports_down_200_and_ready_503_when_redis_unavailable(
    migrated_timescaledb_url: str,
) -> None:
    redis_container = RedisContainer(image="redis:7.4-alpine")
    redis_container.start()
    redis_stopped = False
    try:
        redis_host = redis_container.get_container_host_ip()
        redis_port = redis_container.get_exposed_port(6379)
        settings = Settings(
            database_url=migrated_timescaledb_url,
            redis_url=f"redis://{redis_host}:{redis_port}/0",
            app_env="test",
            enable_market_workers=False,
            health_check_timeout_seconds=0.5,
        )
        app = create_app(settings=settings)

        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://testserver",
            ) as client,
        ):
            ready_ok = await client.get("/health/ready")
            assert ready_ok.status_code == 200

            # Stop real Redis container to simulate dependency outage
            redis_container.stop()
            redis_stopped = True

            ready_down = await client.get("/health/ready")
            assert ready_down.status_code == 503
            ready_down_body = _as_dict(ready_down.json())
            assert ready_down_body["status"] == "degraded"
            assert _as_dict(ready_down_body["dependencies"])["redis"]["status"] == "down"

            sys_resp = await client.get("/api/v1/system/health")
            assert sys_resp.status_code == 200
            sys_payload = SystemHealthResponse.model_validate(sys_resp.json())
            _assert_no_leaked_internals(sys_resp.text, sys_payload)

            assert sys_payload.status == "DOWN"
            assert sys_payload.dependencies["timescaledb"].status == "OK"
            assert sys_payload.dependencies["redis"].status == "DOWN"
            assert sys_payload.dependencies["redis"].latency_ms is None
            assert sys_payload.dependencies["redis"].error_code == "ERR_REDIS_UNAVAILABLE"
    finally:
        if not redis_stopped:
            redis_container.stop()


@pytest.mark.asyncio
async def test_system_health_reports_down_200_and_ready_503_when_db_unavailable(
    redis_test_url: str,
) -> None:
    pg_container = PostgresContainer(image="timescale/timescaledb:2.17.2-pg16")
    pg_container.start()
    pg_stopped = False
    try:
        pg_url = str(pg_container.get_connection_url(driver="asyncpg"))
        settings = Settings(
            database_url=pg_url,
            redis_url=redis_test_url,
            app_env="test",
            enable_market_workers=False,
            health_check_timeout_seconds=0.5,
        )
        app = create_app(settings=settings)

        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://testserver",
            ) as client,
        ):
            ready_ok = await client.get("/health/ready")
            assert ready_ok.status_code == 200

            # Stop real TimescaleDB container to simulate DB outage
            pg_container.stop()
            pg_stopped = True

            ready_down = await client.get("/health/ready")
            assert ready_down.status_code == 503
            ready_down_body = _as_dict(ready_down.json())
            assert ready_down_body["status"] == "degraded"
            assert _as_dict(ready_down_body["dependencies"])["timescaledb"]["status"] == "down"

            sys_resp = await client.get("/api/v1/system/health")
            assert sys_resp.status_code == 200
            sys_payload = SystemHealthResponse.model_validate(sys_resp.json())
            _assert_no_leaked_internals(sys_resp.text, sys_payload)

            assert sys_payload.status == "DOWN"
            assert sys_payload.dependencies["redis"].status == "OK"
            assert sys_payload.dependencies["timescaledb"].status == "DOWN"
            assert sys_payload.dependencies["timescaledb"].latency_ms is None
            assert sys_payload.dependencies["timescaledb"].error_code == "ERR_DB_UNAVAILABLE"
    finally:
        if not pg_stopped:
            pg_container.stop()


@pytest.mark.asyncio
async def test_system_health_live_ws_active_connections_counter(
    settings_factory: Callable[..., Settings],
) -> None:
    app = create_app(
        settings=settings_factory(
            enable_market_workers=False,
            ws_heartbeat_seconds=0.25,
            feed_stale_threshold_seconds=5.0,
        )
    )

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    sock.listen(128)
    sock.setblocking(False)
    port = int(sock.getsockname()[1])

    config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=port,
        log_level="warning",
        lifespan="on",
    )
    server = _NoSignalUvicornServer(config=config)
    server_task = asyncio.create_task(server.serve(sockets=[sock]))

    try:
        for _ in range(100):
            if server.started:
                break
            await asyncio.sleep(0.05)
        assert server.started

        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}") as http_client:
            base_resp = await http_client.get("/api/v1/system/health")
            assert base_resp.status_code == 200
            assert SystemHealthResponse.model_validate(base_resp.json()).ws_active_connections == 0

            async with websockets.connect(f"ws://127.0.0.1:{port}/ws/market/BTCUSDT") as ws1:
                await asyncio.wait_for(ws1.recv(), timeout=2.0)
                one_resp = await http_client.get("/api/v1/system/health")
                assert one_resp.status_code == 200
                assert (
                    SystemHealthResponse.model_validate(one_resp.json()).ws_active_connections == 1
                )

                async with websockets.connect(f"ws://127.0.0.1:{port}/ws/market/BTCUSDT") as ws2:
                    await asyncio.wait_for(ws2.recv(), timeout=2.0)
                    two_resp = await http_client.get("/api/v1/system/health")
                    assert two_resp.status_code == 200
                    assert (
                        SystemHealthResponse.model_validate(two_resp.json()).ws_active_connections
                        == 2
                    )

            # Wait briefly for WS disconnect cleanup in ASGI handler
            final_count = -1
            for _ in range(40):
                after_resp = await http_client.get("/api/v1/system/health")
                assert after_resp.status_code == 200
                final_count = SystemHealthResponse.model_validate(
                    after_resp.json()
                ).ws_active_connections
                if final_count == 0:
                    break
                await asyncio.sleep(0.05)
            assert final_count == 0
    finally:
        server.should_exit = True
        await asyncio.wait_for(server_task, timeout=10.0)
        sock.close()
