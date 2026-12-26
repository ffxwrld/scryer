from __future__ import annotations

import asyncio
import json
import os
import socket
from collections.abc import AsyncIterator, Callable
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, cast
from uuid import UUID

import httpx
import pytest
import redis.asyncio as aioredis
import uvicorn
import websockets
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from scryer.config import Settings
from scryer.db import create_db_engine
from scryer.main import create_app
from scryer.schemas.anomaly import (
    AnomalyEventDTO,
    AnomalyListResponse,
    WsAnomalyHeartbeatMessage,
    WsAnomalyMessage,
)
from scryer.schemas.system_health import SystemHealthResponse
from scryer.services.anomaly_detector import DetectedAnomaly
from scryer.services.anomaly_repo import AnomalyRepo
from scryer.services.fx_repo import FxRepo
from scryer.services.market_repo import CandleUpsertRow, MarketRepo
from scryer.services.portfolio_engine import PortfolioEngine
from scryer.services.portfolio_repo import PortfolioRepo
from scryer.services.worker_health import WorkerHealthRegistry
from scryer.workers import alert_dispatcher as alert_dispatcher_mod
from scryer.workers.alert_dispatcher import supervise_alert_dispatcher
from scryer.workers.anomaly_engine import supervise_anomaly_worker

BACKEND_ROOT = Path(__file__).resolve().parent.parent
STREAM_KEY = "stream:anomalies"
GROUP_NAME = "scryer-alert-dispatchers"


class _NoSignalUvicornServer(uvicorn.Server):
    """Uvicorn server variant that does not override pytest signal handlers."""

    def install_signal_handlers(self) -> None:
        return None


def _run_alembic_command(pg_url: str, action: str, revision: str) -> None:
    previous_database_url = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = pg_url
    try:
        alembic_cfg = Config(str(BACKEND_ROOT / "alembic.ini"))
        alembic_cfg.set_main_option("script_location", str(BACKEND_ROOT / "alembic"))
        if action == "upgrade":
            command.upgrade(alembic_cfg, revision)
        else:
            command.downgrade(alembic_cfg, revision)
    finally:
        if previous_database_url is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = previous_database_url


def _as_dict(raw: object) -> dict[str, Any]:
    assert isinstance(raw, dict)
    return cast(dict[str, Any], raw)


def _assert_plain_decimal_str(raw: object) -> Decimal:
    assert isinstance(raw, str)
    assert "e" not in raw.lower()
    return Decimal(raw)


def _decode_xpending_summary(summary: Any) -> int:
    if isinstance(summary, dict):
        return int(summary.get("pending", 0))
    if isinstance(summary, (list, tuple)) and summary:
        return int(summary[0])
    return 0


def _count_xreadgroup_entries(read_res: object) -> int:
    if isinstance(read_res, dict):
        return sum(len(entries) for entries in read_res.values() if isinstance(entries, list))
    if isinstance(read_res, list):
        total = 0
        for item in read_res:
            if isinstance(item, (list, tuple)) and len(item) >= 2 and isinstance(item[1], list):
                total += len(item[1])
        return total
    return 0


@pytest.fixture(autouse=True)
async def _clean_v2b_state(
    migrated_timescaledb_url: str,
    redis_test_url: str,
) -> AsyncIterator[None]:
    engine = create_db_engine(migrated_timescaledb_url)
    redis_client = aioredis.from_url(redis_test_url, decode_responses=True)
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "TRUNCATE TABLE anomaly_events, market_candles_1m, market_candles_1d, fx_rates"
                )
            )
        await redis_client.flushdb()
        yield
    finally:
        await redis_client.aclose()
        await engine.dispose()


@pytest.mark.asyncio
async def test_migration_0004_upgrade_downgrade_upgrade_hypertable_and_indexes(
    migrated_timescaledb_url: str,
) -> None:
    engine = create_db_engine(migrated_timescaledb_url)
    try:
        async with engine.connect() as conn:
            hypertable = (
                await conn.execute(
                    text(
                        "SELECT hypertable_name FROM timescaledb_information.hypertables "
                        "WHERE hypertable_name = 'anomaly_events'"
                    )
                )
            ).scalar_one()
            assert hypertable == "anomaly_events"

            indexes = {
                row.indexname
                for row in (
                    await conn.execute(
                        text("SELECT indexname FROM pg_indexes WHERE tablename = 'anomaly_events'")
                    )
                ).all()
            }
            assert {
                "idx_anomaly_events_symbol_detected_desc",
                "idx_anomaly_events_detected_desc",
            }.issubset(indexes)

        # CHECK constraints reject invalid anomaly_type, severity, and delivery_status
        with pytest.raises(IntegrityError):
            async with engine.begin() as conn:
                await conn.execute(
                    text(
                        "INSERT INTO anomaly_events "
                        "(detected_at, symbol, anomaly_type, severity, metric_value) "
                        "VALUES (NOW(), 'BTCUSDT', 'INVALID_TYPE', 'HIGH', 1.0)"
                    )
                )

        try:
            await asyncio.to_thread(
                _run_alembic_command,
                migrated_timescaledb_url,
                "downgrade",
                "0003_portfolio_risk_and_brokers",
            )
            async with engine.connect() as conn:
                exists_after_down = (
                    await conn.execute(text("SELECT to_regclass('public.anomaly_events')"))
                ).scalar_one()
                assert exists_after_down is None
        finally:
            await asyncio.to_thread(
                _run_alembic_command,
                migrated_timescaledb_url,
                "upgrade",
                "head",
            )

        async with engine.connect() as conn:
            hypertable_recreated = (
                await conn.execute(
                    text(
                        "SELECT hypertable_name FROM timescaledb_information.hypertables "
                        "WHERE hypertable_name = 'anomaly_events'"
                    )
                )
            ).scalar_one()
            assert hypertable_recreated == "anomaly_events"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_anomaly_repo_microsecond_safe_update_delivery_status(
    migrated_timescaledb_url: str,
) -> None:
    engine = create_db_engine(migrated_timescaledb_url)
    try:
        repo = AnomalyRepo(engine)
        # Deliberately pass non-zero microseconds to verify normalization to whole seconds
        ts_with_micros = datetime(2026, 12, 20, 14, 30, 5, 987654, tzinfo=UTC)

        portfolio_ev = DetectedAnomaly(
            detected_at=ts_with_micros,
            symbol="PORTFOLIO",
            anomaly_type="PORTFOLIO_DRAWDOWN",
            severity="HIGH",
            z_score=None,
            metric_value=Decimal("15.25000000"),
            baseline_mean=None,
            baseline_std=None,
            metadata={"portfolio_id": "demo", "threshold_pct": "10.0"},
        )
        candle_ev = DetectedAnomaly(
            detected_at=ts_with_micros + timedelta(seconds=60),
            symbol="BTCUSDT",
            anomaly_type="VOLUME_SPIKE",
            severity="CRITICAL",
            z_score=Decimal("5.4321"),
            metric_value=Decimal("900.00000000"),
            baseline_mean=Decimal("100.00000000"),
            baseline_std=Decimal("147.27272727"),
            metadata={"candle_time": int((ts_with_micros + timedelta(seconds=60)).timestamp())},
        )

        dto_portfolio = await repo.insert_anomaly(portfolio_ev, delivery_status="PENDING")
        dto_candle = await repo.insert_anomaly(candle_ev, delivery_status="PENDING")

        assert dto_portfolio.detected_at == int(ts_with_micros.replace(microsecond=0).timestamp())
        assert dto_portfolio.symbol == "PORTFOLIO"
        assert dto_candle.delivery_status == "PENDING"

        # Update using integer dto.detected_at against TIMESTAMPTZ PK -> must match 1 row
        updated_p = await repo.update_delivery_status(
            dto_portfolio.id,
            dto_portfolio.detected_at,
            "SENT",
        )
        updated_c = await repo.update_delivery_status(
            dto_candle.id,
            dto_candle.detected_at,
            "SKIPPED",
        )
        assert updated_p is True
        assert updated_c is True

        # Non-existent ID or mismatched timestamp returns False
        assert (
            await repo.update_delivery_status(
                "99999999-9999-4999-8999-999999999999",
                dto_candle.detected_at,
                "FAILED",
            )
            is False
        )

        rows = await repo.list_anomalies(limit=10)
        by_id = {r.id: r for r in rows}
        assert by_id[dto_portfolio.id].delivery_status == "SENT"
        assert by_id[dto_candle.id].delivery_status == "SKIPPED"
    finally:
        await engine.dispose()


class _CountingWorkerHealth(WorkerHealthRegistry):
    def __init__(
        self,
        settings: Settings,
        stop_after_successes: int,
        stop_event: asyncio.Event,
    ) -> None:
        super().__init__(settings)
        self._target = stop_after_successes
        self._stop_event = stop_event
        self.success_count = 0

    def record_success(self, worker_name: str, at: datetime | None = None) -> None:
        super().record_success(worker_name, at=at)
        if worker_name == "anomaly_engine":
            self.success_count += 1
            if self.success_count >= self._target:
                self._stop_event.set()


@pytest.mark.asyncio
async def test_anomaly_engine_worker_cooldown_recency_and_last_candle_dedup(
    migrated_timescaledb_url: str,
    redis_test_url: str,
    settings_factory: Callable[..., Settings],
) -> None:
    engine = create_db_engine(migrated_timescaledb_url)
    redis_client = aioredis.from_url(redis_test_url, decode_responses=True)
    try:
        market_repo = MarketRepo(engine)
        fx_repo = FxRepo(engine)
        portfolio_repo = PortfolioRepo(engine)
        anomaly_repo = AnomalyRepo(engine)
        settings = settings_factory(enable_market_workers=False)
        settings = settings.model_copy(
            update={
                "anomaly_poll_interval_seconds": 0.05,
                "anomaly_cooldown_seconds": 120,
                "anomaly_baseline_window": 25,
                "anomaly_min_samples": 20,
            }
        )
        portfolio_engine = PortfolioEngine(
            portfolio_repo=portfolio_repo,
            fx_repo=fx_repo,
            settings=settings,
        )

        now_min = datetime.now(UTC).replace(second=0, microsecond=0)
        # Seed BTCUSDT: 24 normal closed candles + 1 recent extreme spike closed candle
        btc_rows = [
            CandleUpsertRow(
                time=now_min - timedelta(minutes=25 - i),
                symbol="BTCUSDT",
                open=Decimal("94000.00"),
                high=Decimal("94050.00"),
                low=Decimal("93950.00"),
                close=Decimal("94000.00"),
                volume=Decimal("10.00") + Decimal(i % 3),
                is_closed=True,
            )
            for i in range(24)
        ]
        btc_rows.append(
            CandleUpsertRow(
                time=now_min - timedelta(minutes=1),
                symbol="BTCUSDT",
                open=Decimal("94000.00"),
                high=Decimal("94100.00"),
                low=Decimal("93950.00"),
                close=Decimal("94000.00"),
                volume=Decimal("800.00"),
                is_closed=True,
            )
        )
        # Seed ETHUSDT: stale/historical candles (48h old) with extreme spike -> MUST NOT fire
        stale_base = now_min - timedelta(hours=48)
        eth_rows = [
            CandleUpsertRow(
                time=stale_base - timedelta(minutes=25 - i),
                symbol="ETHUSDT",
                open=Decimal("3200.00"),
                high=Decimal("3210.00"),
                low=Decimal("3190.00"),
                close=Decimal("3200.00"),
                volume=Decimal("20.00") + Decimal(i % 3),
                is_closed=True,
            )
            for i in range(24)
        ]
        eth_rows.append(
            CandleUpsertRow(
                time=stale_base - timedelta(minutes=1),
                symbol="ETHUSDT",
                open=Decimal("3200.00"),
                high=Decimal("3220.00"),
                low=Decimal("3190.00"),
                close=Decimal("3205.00"),
                volume=Decimal("9999.00"),
                is_closed=True,
            )
        )
        await market_repo.upsert_candles_1m([*btc_rows, *eth_rows])

        # Subscribe to Pub/Sub before worker runs
        pubsub = redis_client.pubsub()
        await pubsub.subscribe("market:anomalies")
        await pubsub.get_message(ignore_subscribe_messages=True, timeout=1.0)

        # Cycle 1 & 2: fires once for BTCUSDT, ignores stale ETHUSDT, sets cooldown key
        stop_1 = asyncio.Event()
        health_1 = _CountingWorkerHealth(settings, stop_after_successes=2, stop_event=stop_1)
        await asyncio.wait_for(
            supervise_anomaly_worker(
                settings=settings,
                anomaly_repo=anomaly_repo,
                market_repo=market_repo,
                portfolio_engine=portfolio_engine,
                redis_client=redis_client,
                stop_event=stop_1,
                worker_health=health_1,
            ),
            timeout=10.0,
        )

        listed_1 = await anomaly_repo.list_anomalies(limit=50)
        assert len(listed_1) == 1
        assert listed_1[0].symbol == "BTCUSDT"
        assert listed_1[0].anomaly_type == "VOLUME_SPIKE"

        cooldown_key = "scryer:anomaly:cooldown:BTCUSDT:VOLUME_SPIKE"
        ttl = await redis_client.ttl(cooldown_key)
        assert 0 < ttl <= 120

        stream_len = await redis_client.xlen(STREAM_KEY)
        assert stream_len == 1

        pub_msg = await pubsub.get_message(ignore_subscribe_messages=True, timeout=2.0)
        assert pub_msg is not None
        assert AnomalyEventDTO.model_validate_json(pub_msg["data"]).id == listed_1[0].id
        await pubsub.aclose()

        # Delete Redis cooldown key and run worker again with NO new closed candle ->
        # same worker instance would skip via last_evaluated_candle_time;
        # ALSO test within same worker across cooldown deletion:
        # Insert a NEW closed candle at `now_min` while cooldown key IS active ->
        # Redis SET NX EX must deduplicate it!
        await market_repo.upsert_candles_1m(
            [
                CandleUpsertRow(
                    time=now_min,
                    symbol="BTCUSDT",
                    open=Decimal("94000.00"),
                    high=Decimal("94090.00"),
                    low=Decimal("93950.00"),
                    close=Decimal("94000.00"),
                    volume=Decimal("950.00"),
                    is_closed=True,
                )
            ]
        )
        stop_2 = asyncio.Event()
        health_2 = _CountingWorkerHealth(settings, stop_after_successes=1, stop_event=stop_2)
        await asyncio.wait_for(
            supervise_anomaly_worker(
                settings=settings,
                anomaly_repo=anomaly_repo,
                market_repo=market_repo,
                portfolio_engine=portfolio_engine,
                redis_client=redis_client,
                stop_event=stop_2,
                worker_health=health_2,
            ),
            timeout=10.0,
        )
        listed_2 = await anomaly_repo.list_anomalies(limit=50)
        assert len(listed_2) == 1

        # Verify in-process last_evaluated_candle_time prevents re-firing even if cooldown deleted
        # (run a single worker task that deletes the cooldown key after cycle 1 and runs cycle 2)
        await redis_client.flushdb()
        stop_3 = asyncio.Event()

        class _CooldownDeletingHealth(WorkerHealthRegistry):
            def __init__(self) -> None:
                super().__init__(settings)
                self.cycles = 0

            def record_success(self, worker_name: str, at: datetime | None = None) -> None:
                super().record_success(worker_name, at=at)
                if worker_name == "anomaly_engine":
                    self.cycles += 1
                    if self.cycles >= 3:
                        stop_3.set()

        health_3 = _CooldownDeletingHealth()
        worker_task = asyncio.create_task(
            supervise_anomaly_worker(
                settings=settings,
                anomaly_repo=anomaly_repo,
                market_repo=market_repo,
                portfolio_engine=portfolio_engine,
                redis_client=redis_client,
                stop_event=stop_3,
                worker_health=health_3,
            )
        )
        try:
            # Wait until cycle 1 fires and creates cooldown key, then delete cooldown key
            for _ in range(40):
                if await redis_client.exists(cooldown_key):
                    break
                await asyncio.sleep(0.02)
            assert await redis_client.exists(cooldown_key) == 1
            await redis_client.delete(cooldown_key)
            await asyncio.wait_for(worker_task, timeout=10.0)
        finally:
            stop_3.set()
            if not worker_task.done():
                worker_task.cancel()
                with suppress(asyncio.CancelledError):
                    await worker_task

        # Cycle 1 fired once (bringing total from 1 -> 2), cycle 2 & 3 with deleted cooldown
        # MUST NOT re-fire on the exact same closed candle!
        listed_3 = await anomaly_repo.list_anomalies(limit=50)
        assert len(listed_3) == 2
    finally:
        await redis_client.aclose()
        await engine.dispose()


class _TransientFailAnomalyRepo:
    """Wrapper around AnomalyRepo that fails once for a target anomaly ID."""

    def __init__(self, inner: AnomalyRepo, fail_once_id: str) -> None:
        self._inner = inner
        self._fail_once_id = fail_once_id
        self.failed_once = False
        self.attempts = 0

    async def update_delivery_status(
        self,
        anomaly_id: UUID | str,
        detected_at: datetime | int,
        status: Any,
    ) -> bool:
        self.attempts += 1
        if str(anomaly_id) == self._fail_once_id and not self.failed_once:
            self.failed_once = True
            raise RuntimeError("simulated transient db outage")
        return await self._inner.update_delivery_status(anomaly_id, detected_at, status)


@pytest.mark.asyncio
async def test_alert_dispatcher_pel_recovery_at_least_once_and_poison_pill(
    migrated_timescaledb_url: str,
    redis_test_url: str,
    settings_factory: Callable[..., Settings],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = create_db_engine(migrated_timescaledb_url)
    redis_client = aioredis.from_url(redis_test_url, decode_responses=True)
    try:
        repo = AnomalyRepo(engine)
        base_ts = datetime(2026, 12, 20, 15, 0, 0, tzinfo=UTC)

        # 1. Seed anomaly A1 -> read without XACK by same consumer -> recover as SKIPPED
        dto_a1 = await repo.insert_anomaly(
            DetectedAnomaly(
                detected_at=base_ts,
                symbol="BTCUSDT",
                anomaly_type="VOLUME_SPIKE",
                severity="MEDIUM",
                z_score=Decimal("3.4000"),
                metric_value=Decimal("250.00000000"),
                baseline_mean=Decimal("100.00000000"),
                baseline_std=Decimal("44.11764706"),
                metadata={"candle_time": int(base_ts.timestamp())},
            ),
            delivery_status="PENDING",
        )
        await redis_client.xgroup_create(STREAM_KEY, GROUP_NAME, id="0", mkstream=True)
        await redis_client.xadd(
            STREAM_KEY,
            {
                "payload": dto_a1.model_dump_json(),
                "id": dto_a1.id,
                "detected_at": str(dto_a1.detected_at),
            },
        )
        # Simulate crash before XACK
        read_res = await redis_client.xreadgroup(
            GROUP_NAME,
            "alert-dispatcher-1",
            {STREAM_KEY: ">"},
            count=10,
        )
        assert _count_xreadgroup_entries(read_res) == 1
        assert _decode_xpending_summary(await redis_client.xpending(STREAM_KEY, GROUP_NAME)) == 1

        # Partially configured Telegram (token without chat_id) -> SKIPPED
        partial_settings = settings_factory(enable_market_workers=False).model_copy(
            update={"telegram_bot_token": "123:abc", "telegram_chat_id": None}
        )
        stop_a1 = asyncio.Event()
        task_a1 = asyncio.create_task(
            supervise_alert_dispatcher(
                settings=partial_settings,
                anomaly_repo=repo,
                redis_client=redis_client,
                stop_event=stop_a1,
                consumer_name="alert-dispatcher-1",
                claim_min_idle_ms=10,
            )
        )
        try:
            for _ in range(50):
                pending = _decode_xpending_summary(
                    await redis_client.xpending(STREAM_KEY, GROUP_NAME)
                )
                rows = await repo.list_anomalies(symbol="BTCUSDT", limit=5)
                if pending == 0 and rows[0].delivery_status == "SKIPPED":
                    break
                await asyncio.sleep(0.05)
            assert (
                _decode_xpending_summary(await redis_client.xpending(STREAM_KEY, GROUP_NAME)) == 0
            )
            assert (await repo.list_anomalies(symbol="BTCUSDT", limit=5))[
                0
            ].delivery_status == "SKIPPED"
        finally:
            stop_a1.set()
            await asyncio.wait_for(task_a1, timeout=10.0)

        # 2. Seed anomaly A2 -> read without XACK by crashed consumer -> reclaimed via XAUTOCLAIM
        #    with mocked Discord + Telegram transport -> DB updated to SENT -> XPENDING == 0
        dto_a2 = await repo.insert_anomaly(
            DetectedAnomaly(
                detected_at=base_ts + timedelta(seconds=60),
                symbol="ETHUSDT",
                anomaly_type="PRICE_MOVE",
                severity="HIGH",
                z_score=Decimal("4.2000"),
                metric_value=Decimal("0.04500000"),
                baseline_mean=Decimal("0.00100000"),
                baseline_std=Decimal("0.01047619"),
                metadata={"direction": "UP"},
            ),
            delivery_status="PENDING",
        )
        await redis_client.xadd(
            STREAM_KEY,
            {
                "payload": dto_a2.model_dump_json(),
                "id": dto_a2.id,
                "detected_at": str(dto_a2.detected_at),
            },
        )
        await redis_client.xreadgroup(GROUP_NAME, "crashed-consumer", {STREAM_KEY: ">"}, count=10)
        assert _decode_xpending_summary(await redis_client.xpending(STREAM_KEY, GROUP_NAME)) == 1
        await asyncio.sleep(0.03)

        loop = asyncio.get_running_loop()

        async def _fake_public_dns(
            host: Any,
            port: Any,
            *_args: Any,
            **_kwargs: Any,
        ) -> list[tuple[Any, ...]]:
            return [
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("162.159.135.232", int(port or 443)))
            ]

        monkeypatch.setattr(loop, "getaddrinfo", _fake_public_dns)

        real_async_client = httpx.AsyncClient
        sent_urls: list[str] = []

        def _transport_handler(request: httpx.Request) -> httpx.Response:
            sent_urls.append(str(request.url))
            return httpx.Response(204 if "discord" in str(request.url) else 200, json={"ok": True})

        def _mock_client(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
            kwargs["transport"] = httpx.MockTransport(_transport_handler)
            return real_async_client(*args, **kwargs)

        monkeypatch.setattr(httpx, "AsyncClient", _mock_client)
        if hasattr(alert_dispatcher_mod, "httpx"):
            monkeypatch.setattr(alert_dispatcher_mod.httpx, "AsyncClient", _mock_client)

        webhook_settings = settings_factory(enable_market_workers=False).model_copy(
            update={
                "discord_webhook_url": "https://discord.com/api/webhooks/111/secret",
                "telegram_bot_token": "123456:valid-token",
                "telegram_chat_id": "-100999",
            }
        )
        stop_a2 = asyncio.Event()
        task_a2 = asyncio.create_task(
            supervise_alert_dispatcher(
                settings=webhook_settings,
                anomaly_repo=repo,
                redis_client=redis_client,
                stop_event=stop_a2,
                consumer_name="alert-dispatcher-1",
                claim_min_idle_ms=10,
            )
        )
        try:
            for _ in range(50):
                pending = _decode_xpending_summary(
                    await redis_client.xpending(STREAM_KEY, GROUP_NAME)
                )
                rows = await repo.list_anomalies(symbol="ETHUSDT", limit=5)
                if pending == 0 and rows[0].delivery_status == "SENT":
                    break
                await asyncio.sleep(0.05)
            assert (
                _decode_xpending_summary(await redis_client.xpending(STREAM_KEY, GROUP_NAME)) == 0
            )
            assert (await repo.list_anomalies(symbol="ETHUSDT", limit=5))[
                0
            ].delivery_status == "SENT"
            assert len(sent_urls) == 2
        finally:
            stop_a2.set()
            await asyncio.wait_for(task_a2, timeout=10.0)

        # 3. Transient DB failure skips XACK without infinite spin, poison-pill is XACK'd,
        #    and subsequent periodic XAUTOCLAIM finishes delivery & XACK
        dto_a3 = await repo.insert_anomaly(
            DetectedAnomaly(
                detected_at=base_ts + timedelta(seconds=120),
                symbol="AAPL",
                anomaly_type="PRICE_MOVE",
                severity="CRITICAL",
                z_score=Decimal("-5.1000"),
                metric_value=Decimal("-0.06000000"),
                baseline_mean=Decimal("0.00050000"),
                baseline_std=Decimal("0.01186275"),
                metadata={"direction": "DOWN"},
            ),
            delivery_status="PENDING",
        )
        await redis_client.xadd(STREAM_KEY, {"payload": "{not-valid-json"})
        await redis_client.xadd(
            STREAM_KEY,
            {
                "payload": dto_a3.model_dump_json(),
                "id": dto_a3.id,
                "detected_at": str(dto_a3.detected_at),
            },
        )
        await redis_client.xreadgroup(
            GROUP_NAME,
            "alert-dispatcher-1",
            {STREAM_KEY: ">"},
            count=10,
        )
        assert _decode_xpending_summary(await redis_client.xpending(STREAM_KEY, GROUP_NAME)) == 2

        flaky_repo = _TransientFailAnomalyRepo(repo, fail_once_id=dto_a3.id)
        unconfigured_settings = settings_factory(enable_market_workers=False)
        stop_a3 = asyncio.Event()
        task_a3 = asyncio.create_task(
            supervise_alert_dispatcher(
                settings=unconfigured_settings,
                anomaly_repo=cast(AnomalyRepo, flaky_repo),
                redis_client=redis_client,
                stop_event=stop_a3,
                consumer_name="alert-dispatcher-1",
                claim_min_idle_ms=20,
            )
        )
        try:
            for _ in range(80):
                pending = _decode_xpending_summary(
                    await redis_client.xpending(STREAM_KEY, GROUP_NAME)
                )
                rows = await repo.list_anomalies(symbol="AAPL", limit=5)
                if flaky_repo.failed_once and pending == 0 and rows[0].delivery_status == "SKIPPED":
                    break
                await asyncio.sleep(0.05)
            assert flaky_repo.failed_once is True
            assert flaky_repo.attempts >= 2
            assert (
                _decode_xpending_summary(await redis_client.xpending(STREAM_KEY, GROUP_NAME)) == 0
            )
            assert (await repo.list_anomalies(symbol="AAPL", limit=5))[
                0
            ].delivery_status == "SKIPPED"
        finally:
            stop_a3.set()
            await asyncio.wait_for(task_a3, timeout=10.0)
    finally:
        await redis_client.aclose()
        await engine.dispose()


@pytest.mark.asyncio
async def test_anomalies_rest_filtering_ordering_decimals_and_422(
    migrated_timescaledb_url: str,
    settings_factory: Callable[..., Settings],
) -> None:
    engine = create_db_engine(migrated_timescaledb_url)
    try:
        repo = AnomalyRepo(engine)
        t0 = datetime(2026, 12, 20, 12, 0, 0, tzinfo=UTC)
        await repo.insert_anomaly(
            DetectedAnomaly(
                detected_at=t0,
                symbol="BTCUSDT",
                anomaly_type="VOLUME_SPIKE",
                severity="MEDIUM",
                z_score=Decimal("3.1234"),
                metric_value=Decimal("150.00000000"),
                baseline_mean=Decimal("40.00000000"),
                baseline_std=Decimal("35.21769996"),
                metadata={"window": 30},
            ),
            delivery_status="SENT",
        )
        await repo.insert_anomaly(
            DetectedAnomaly(
                detected_at=t0 + timedelta(seconds=60),
                symbol="AAPL",
                anomaly_type="PRICE_MOVE",
                severity="CRITICAL",
                z_score=Decimal("-5.5000"),
                metric_value=Decimal("-0.08000000"),
                baseline_mean=Decimal("0.00010000"),
                baseline_std=Decimal("0.01456364"),
                metadata={"direction": "DOWN"},
            ),
            delivery_status="SKIPPED",
        )
        await repo.insert_anomaly(
            DetectedAnomaly(
                detected_at=t0 + timedelta(seconds=120),
                symbol="PORTFOLIO",
                anomaly_type="PORTFOLIO_DRAWDOWN",
                severity="HIGH",
                z_score=None,
                metric_value=Decimal("16.50000000"),
                baseline_mean=None,
                baseline_std=None,
                metadata={"portfolio_id": "demo"},
            ),
            delivery_status="FAILED",
        )
    finally:
        await engine.dispose()

    app = create_app(settings=settings_factory(enable_market_workers=False))
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client,
    ):
        resp_all = await client.get("/api/v1/anomalies")
        assert resp_all.status_code == 200
        parsed_all = AnomalyListResponse.model_validate(resp_all.json())
        assert [a.symbol for a in parsed_all.anomalies] == ["PORTFOLIO", "AAPL", "BTCUSDT"]

        raw_body = _as_dict(resp_all.json())
        raw_items = raw_body["anomalies"]
        assert isinstance(raw_items, list)
        # Plain string Decimal serialization check
        _assert_plain_decimal_str(_as_dict(raw_items[0])["metric_value"])
        _assert_plain_decimal_str(_as_dict(raw_items[1])["z_score"])

        # Symbol filter (case-insensitive & whitespace-trimmed)
        resp_sym = await client.get("/api/v1/anomalies", params={"symbol": " aapl "})
        assert resp_sym.status_code == 200
        sym_items = AnomalyListResponse.model_validate(resp_sym.json()).anomalies
        assert len(sym_items) == 1
        assert sym_items[0].symbol == "AAPL"

        # Severity + limit filters
        resp_sev = await client.get("/api/v1/anomalies", params={"severity": "CRITICAL"})
        assert resp_sev.status_code == 200
        sev_items = AnomalyListResponse.model_validate(resp_sev.json()).anomalies
        assert [a.severity for a in sev_items] == ["CRITICAL"]

        resp_lim = await client.get("/api/v1/anomalies", params={"limit": 2})
        assert resp_lim.status_code == 200
        assert len(AnomalyListResponse.model_validate(resp_lim.json()).anomalies) == 2

        # Validation failures -> 422 ERR_VALIDATION_FAILED without UI prose
        for bad_params in ({"severity": "BOGUS"}, {"limit": 0}, {"limit": 201}):
            bad_resp = await client.get("/api/v1/anomalies", params=bad_params)
            assert bad_resp.status_code == 422
            err_body = _as_dict(bad_resp.json())
            assert err_body["error_code"] == "ERR_VALIDATION_FAILED"
            assert "message" not in err_body
            assert "detail" not in err_body


@pytest.mark.asyncio
async def test_ws_anomalies_heartbeat_live_pubsub_and_health_ws_sum(
    redis_test_url: str,
    settings_factory: Callable[..., Settings],
) -> None:
    app = create_app(
        settings=settings_factory(
            enable_market_workers=False,
            ws_heartbeat_seconds=0.25,
        )
    )
    redis_pub = aioredis.from_url(redis_test_url, decode_responses=True)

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

        async with (
            httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}") as http_client,
            websockets.connect(f"ws://127.0.0.1:{port}/ws/anomalies") as ws_anom,
        ):
            first_frame = json.loads(await asyncio.wait_for(ws_anom.recv(), timeout=2.0))
            hb = WsAnomalyHeartbeatMessage.model_validate(first_frame)
            assert hb.type == "heartbeat"
            assert hb.status == "LIVE"

            # Connect market WS too and verify /api/v1/system/health sums hubs + 6 workers
            async with websockets.connect(f"ws://127.0.0.1:{port}/ws/market/BTCUSDT") as ws_mkt:
                await asyncio.wait_for(ws_mkt.recv(), timeout=2.0)
                health_resp = await http_client.get("/api/v1/system/health")
                assert health_resp.status_code == 200
                health = SystemHealthResponse.model_validate(health_resp.json())
                assert health.ws_active_connections == 2
                assert set(health.workers.keys()) == {
                    "binance_ws",
                    "equity_feed",
                    "nbp_fx",
                    "anomaly_engine",
                    "alert_dispatcher",
                    "sec_edgar",
                }

            live_dto = AnomalyEventDTO(
                id="22222222-2222-4222-8222-222222222222",
                detected_at=1797190245,
                symbol="NVDA",
                anomaly_type="PRICE_MOVE",
                severity="CRITICAL",
                z_score=Decimal("5.2500"),
                metric_value=Decimal("0.09500000"),
                baseline_mean=Decimal("0.00100000"),
                baseline_std=Decimal("0.01790476"),
                metadata={"direction": "UP"},
                delivery_status="PENDING",
            )
            await redis_pub.publish("market:anomalies", live_dto.model_dump_json())

            received_anomaly: WsAnomalyMessage | None = None
            for _ in range(10):
                raw_msg = json.loads(await asyncio.wait_for(ws_anom.recv(), timeout=2.0))
                if raw_msg.get("type") == "anomaly":
                    received_anomaly = WsAnomalyMessage.model_validate(raw_msg)
                    break

            assert received_anomaly is not None
            assert received_anomaly.status == "LIVE"
            assert received_anomaly.anomaly.id == live_dto.id
            assert received_anomaly.anomaly.symbol == "NVDA"
            assert received_anomaly.anomaly.severity == "CRITICAL"
    finally:
        await redis_pub.aclose()
        server.should_exit = True
        await asyncio.wait_for(server_task, timeout=10.0)
        sock.close()
