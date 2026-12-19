from __future__ import annotations

import asyncio
import json
import socket
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, cast

import httpx
import pytest
import redis.asyncio as aioredis
import uvicorn
import websockets
from sqlalchemy import text
from websockets.exceptions import ConnectionClosed

from scryer.config import Settings
from scryer.db import create_db_engine
from scryer.main import create_app
from scryer.schemas.market import CandleDTO, WsCandleMessage
from scryer.services.market_repo import CandleUpsertRow, MarketRepo


class _NoSignalUvicornServer(uvicorn.Server):
    """Uvicorn server variant that does not override pytest signal handlers."""

    def install_signal_handlers(self) -> None:
        return None


def _as_dict(raw: object) -> dict[str, Any]:
    assert isinstance(raw, dict)
    return cast(dict[str, Any], raw)


def _as_list(raw: object) -> list[Any]:
    assert isinstance(raw, list)
    return raw


@pytest.fixture(autouse=True)
async def _clean_market_state(
    migrated_timescaledb_url: str,
    redis_test_url: str,
) -> AsyncIterator[None]:
    engine = create_db_engine(migrated_timescaledb_url)
    redis_client = aioredis.from_url(redis_test_url, decode_responses=True)
    try:
        async with engine.begin() as conn:
            await conn.execute(text("TRUNCATE TABLE market_candles_1m"))
        await redis_client.flushdb()
        yield
    finally:
        await redis_client.aclose()
        await engine.dispose()


@pytest.mark.asyncio
async def test_migration_and_seed_verified(migrated_timescaledb_url: str) -> None:
    engine = create_db_engine(migrated_timescaledb_url)
    try:
        async with engine.connect() as conn:
            instruments_result = await conn.execute(
                text(
                    "SELECT symbol, asset_class, base_currency, quote_currency, source, is_active "
                    "FROM instruments ORDER BY symbol ASC"
                )
            )
            instruments_rows = instruments_result.mappings().all()
            assert [row["symbol"] for row in instruments_rows] == [
                "AAPL",
                "BTCUSDT",
                "ETHUSDT",
                "MSFT",
                "NVDA",
                "SPY",
            ]
            rows_by_symbol = {row["symbol"]: row for row in instruments_rows}
            for symbol in ("BTCUSDT", "ETHUSDT"):
                row = rows_by_symbol[symbol]
                assert row["asset_class"] == "crypto"
                assert row["quote_currency"] == "USDT"
                assert row["source"] == "binance"
                assert row["is_active"] is True
            for symbol in ("AAPL", "MSFT", "NVDA", "SPY"):
                row = rows_by_symbol[symbol]
                assert row["asset_class"] == "equity"
                assert row["base_currency"] == symbol
                assert row["quote_currency"] == "USD"
                assert row["source"] == "yahoo"
                assert row["is_active"] is True

            hypertable_result = await conn.execute(
                text(
                    "SELECT hypertable_name "
                    "FROM timescaledb_information.hypertables "
                    "WHERE hypertable_name = 'market_candles_1m'"
                )
            )
            assert hypertable_result.scalar_one() == "market_candles_1m"

            index_result = await conn.execute(
                text(
                    "SELECT indexname FROM pg_indexes "
                    "WHERE tablename = 'market_candles_1m' "
                    "AND indexname = 'idx_market_candles_1m_symbol_time_desc'"
                )
            )
            assert index_result.scalar_one() == "idx_market_candles_1m_symbol_time_desc"

            cagg_result = await conn.execute(
                text(
                    "SELECT view_name, materialized_only "
                    "FROM timescaledb_information.continuous_aggregates "
                    "ORDER BY view_name ASC"
                )
            )
            caggs = {row["view_name"]: row["materialized_only"] for row in cagg_result.mappings()}
            expected_caggs = {
                "cagg_market_candles_5m": False,
                "cagg_market_candles_15m": False,
                "cagg_market_candles_1h": False,
                "cagg_market_candles_1d": False,
            }
            for view_name, expected_mat_only in expected_caggs.items():
                assert view_name in caggs
                assert caggs[view_name] is expected_mat_only
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_backfill_upsert_idempotency_and_empty_batch(
    migrated_timescaledb_url: str,
) -> None:
    engine = create_db_engine(migrated_timescaledb_url)
    try:
        repo = MarketRepo(engine)
        assert await repo.upsert_candles_1m([]) == 0

        base_time = datetime.now(UTC).replace(second=0, microsecond=0) - timedelta(minutes=600)
        initial_bars: list[CandleUpsertRow] = [
            CandleUpsertRow(
                time=base_time + timedelta(minutes=i),
                symbol="BTCUSDT",
                open=Decimal("94000.00000000") + Decimal(i),
                high=Decimal("94010.00000000") + Decimal(i),
                low=Decimal("93990.00000000") + Decimal(i),
                close=Decimal("94005.00000000") + Decimal(i),
                volume=Decimal("12.34567890"),
                is_closed=i < 499,
            )
            for i in range(500)
        ]

        first_count = await repo.upsert_candles_1m(initial_bars)
        assert first_count == 500

        updated_last_close = Decimal("94999.87654321")
        updated_last_volume = Decimal("42.00000001")
        overlapping_bars = list(initial_bars)
        last_bar = overlapping_bars[-1]
        overlapping_bars[-1] = CandleUpsertRow(
            time=last_bar.time,
            symbol=last_bar.symbol,
            open=last_bar.open,
            high=Decimal("95010.00000000"),
            low=last_bar.low,
            close=updated_last_close,
            volume=updated_last_volume,
            is_closed=True,
        )

        second_count = await repo.upsert_candles_1m(overlapping_bars)
        assert second_count == 500

        async with engine.connect() as conn:
            total_rows = (
                await conn.execute(
                    text("SELECT COUNT(*) FROM market_candles_1m WHERE symbol = 'BTCUSDT'")
                )
            ).scalar_one()
            assert total_rows == 500

            last_row = (
                (
                    await conn.execute(
                        text(
                            "SELECT close, volume, is_closed FROM market_candles_1m "
                            "WHERE symbol = 'BTCUSDT' ORDER BY time DESC LIMIT 1"
                        )
                    )
                )
                .mappings()
                .one()
            )
            assert last_row["close"] == updated_last_close
            assert last_row["volume"] == updated_last_volume
            assert last_row["is_closed"] is True
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_continuous_aggregates_realtime_ohlcv(
    migrated_timescaledb_url: str,
    settings_factory: Callable[..., Settings],
) -> None:
    engine = create_db_engine(migrated_timescaledb_url)
    try:
        repo = MarketRepo(engine)
        day_start = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)

        # Build 15 consecutive 1m bars starting at 00:00 UTC across three 5m buckets,
        # plus one bar at 01:00 UTC to verify 1h & 1d separation.
        candles: list[CandleUpsertRow] = []
        for idx in range(15):
            open_px = Decimal("100.00000000") + Decimal(idx)
            high_px = Decimal("120.00000000") + Decimal(idx * 2)
            low_px = Decimal("90.00000000") - Decimal(idx)
            close_px = Decimal("105.00000000") + Decimal(idx)
            volume = Decimal("1.10000000") + (Decimal("0.01000000") * Decimal(idx))
            candles.append(
                CandleUpsertRow(
                    time=day_start + timedelta(minutes=idx),
                    symbol="BTCUSDT",
                    open=open_px,
                    high=high_px,
                    low=low_px,
                    close=close_px,
                    volume=volume,
                    is_closed=True,
                )
            )

        # Additional bar at 01:00 UTC in the same day
        candles.append(
            CandleUpsertRow(
                time=day_start + timedelta(hours=1),
                symbol="BTCUSDT",
                open=Decimal("150.00000000"),
                high=Decimal("160.00000000"),
                low=Decimal("80.00000000"),
                close=Decimal("155.00000000"),
                volume=Decimal("5.00000000"),
                is_closed=True,
            )
        )
        await repo.upsert_candles_1m(candles)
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
        # 5m bucket verification
        resp_5m = await client.get("/api/v1/market/BTCUSDT/candles?interval=5m&limit=10")
        assert resp_5m.status_code == 200
        body_5m = _as_dict(resp_5m.json())
        bars_5m = _as_list(body_5m["candles"])
        assert len(bars_5m) == 4  # 00:00, 00:05, 00:10, 01:00
        first_5m = _as_dict(bars_5m[0])
        assert first_5m["time"] == int(day_start.timestamp())
        assert Decimal(str(first_5m["open"])) == Decimal("100.00000000")
        assert Decimal(str(first_5m["high"])) == Decimal("128.00000000")  # idx=4 -> 120 + 8
        assert Decimal(str(first_5m["low"])) == Decimal("86.00000000")  # idx=4 -> 90 - 4
        assert Decimal(str(first_5m["close"])) == Decimal("109.00000000")  # idx=4 -> 105 + 4
        expected_5m_vol = sum(
            (Decimal("1.10000000") + Decimal("0.01000000") * Decimal(i)) for i in range(5)
        )
        assert Decimal(str(first_5m["volume"])) == expected_5m_vol

        # 15m bucket verification
        resp_15m = await client.get("/api/v1/market/BTCUSDT/candles?interval=15m&limit=10")
        assert resp_15m.status_code == 200
        bars_15m = _as_list(_as_dict(resp_15m.json())["candles"])
        assert len(bars_15m) == 2  # 00:00, 01:00
        first_15m = _as_dict(bars_15m[0])
        assert Decimal(str(first_15m["open"])) == Decimal("100.00000000")
        assert Decimal(str(first_15m["high"])) == Decimal("148.00000000")  # idx=14 -> 120 + 28
        assert Decimal(str(first_15m["low"])) == Decimal("76.00000000")  # idx=14 -> 90 - 14
        assert Decimal(str(first_15m["close"])) == Decimal("119.00000000")  # idx=14 -> 105 + 14
        expected_15m_vol = sum(
            (Decimal("1.10000000") + Decimal("0.01000000") * Decimal(i)) for i in range(15)
        )
        assert Decimal(str(first_15m["volume"])) == expected_15m_vol

        # 1h bucket verification
        resp_1h = await client.get("/api/v1/market/BTCUSDT/candles?interval=1h&limit=10")
        assert resp_1h.status_code == 200
        bars_1h = _as_list(_as_dict(resp_1h.json())["candles"])
        assert len(bars_1h) == 2
        assert Decimal(str(_as_dict(bars_1h[0])["close"])) == Decimal("119.00000000")
        assert Decimal(str(_as_dict(bars_1h[1])["open"])) == Decimal("150.00000000")

        # 1d bucket verification
        resp_1d = await client.get("/api/v1/market/BTCUSDT/candles?interval=1d&limit=10")
        assert resp_1d.status_code == 200
        bars_1d = _as_list(_as_dict(resp_1d.json())["candles"])
        assert len(bars_1d) == 1
        bar_1d = _as_dict(bars_1d[0])
        assert Decimal(str(bar_1d["open"])) == Decimal("100.00000000")
        assert Decimal(str(bar_1d["high"])) == Decimal("160.00000000")
        assert Decimal(str(bar_1d["low"])) == Decimal("76.00000000")
        assert Decimal(str(bar_1d["close"])) == Decimal("155.00000000")
        assert Decimal(str(bar_1d["volume"])) == expected_15m_vol + Decimal("5.00000000")


@pytest.mark.asyncio
async def test_rest_contracts_decimal_serialization_and_error_codes(
    migrated_timescaledb_url: str,
    settings_factory: Callable[..., Settings],
) -> None:
    engine = create_db_engine(migrated_timescaledb_url)
    try:
        repo = MarketRepo(engine)
        t0 = datetime.now(UTC).replace(second=0, microsecond=0) - timedelta(minutes=10)
        await repo.upsert_candles_1m(
            [
                CandleUpsertRow(
                    time=t0 + timedelta(minutes=2),
                    symbol="BTCUSDT",
                    open=Decimal("94100.12345678"),
                    high=Decimal("94200.00000000"),
                    low=Decimal("94000.00000000"),
                    close=Decimal("94150.00000000"),
                    volume=Decimal("0.00000001"),
                    is_closed=True,
                ),
                CandleUpsertRow(
                    time=t0,
                    symbol="BTCUSDT",
                    open=Decimal("94000.00000000"),
                    high=Decimal("94050.00000000"),
                    low=Decimal("93950.00000000"),
                    close=Decimal("94025.00000000"),
                    volume=Decimal("0.00000001"),
                    is_closed=False,
                ),
            ]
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
        instruments_resp = await client.get("/api/v1/market/instruments")
        assert instruments_resp.status_code == 200
        instruments_body = _as_dict(instruments_resp.json())
        symbols = [_as_dict(item)["symbol"] for item in _as_list(instruments_body["instruments"])]
        assert symbols == ["AAPL", "BTCUSDT", "ETHUSDT", "MSFT", "NVDA", "SPY"]

        candles_resp = await client.get("/api/v1/market/btcusdt/candles?interval=1m&limit=500")
        assert candles_resp.status_code == 200
        candles_body = _as_dict(candles_resp.json())
        assert candles_body["symbol"] == "BTCUSDT"
        assert candles_body["interval"] == "1m"

        candle_items = [_as_dict(item) for item in _as_list(candles_body["candles"])]
        assert len(candle_items) == 2
        times = [int(item["time"]) for item in candle_items]
        assert times == sorted(times)
        assert times == [int(t0.timestamp()), int((t0 + timedelta(minutes=2)).timestamp())]

        for item in candle_items:
            for field in ("open", "high", "low", "close", "volume"):
                raw_value = item[field]
                assert isinstance(raw_value, str)
                assert "e" not in raw_value.lower()
                Decimal(raw_value)
        assert candle_items[0]["volume"] == "0.00000001"

        not_found_resp = await client.get("/api/v1/market/UNKNOWN/candles?interval=1m")
        assert not_found_resp.status_code == 404
        not_found_body = _as_dict(not_found_resp.json())
        assert not_found_body["error_code"] == "ERR_INSTRUMENT_NOT_FOUND"
        assert _as_dict(not_found_body["meta"])["symbol"] == "UNKNOWN"
        assert "detail" not in not_found_body

        bad_interval_resp = await client.get("/api/v1/market/BTCUSDT/candles?interval=invalid")
        assert bad_interval_resp.status_code == 422
        bad_interval_body = _as_dict(bad_interval_resp.json())
        assert bad_interval_body["error_code"] == "ERR_INVALID_INTERVAL"
        assert _as_dict(bad_interval_body["meta"])["interval"] == "invalid"
        assert "detail" not in bad_interval_body


@pytest.mark.asyncio
async def test_websocket_fanout_heartbeat_and_handshake_rejection(
    settings_factory: Callable[..., Settings],
    redis_test_url: str,
) -> None:
    settings = settings_factory(
        enable_market_workers=False,
        ws_heartbeat_seconds=0.25,
        feed_stale_threshold_seconds=1.2,
    )
    app = create_app(settings=settings)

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

    redis_pub = aioredis.from_url(redis_test_url, decode_responses=True)
    try:
        for _ in range(100):
            if server.started:
                break
            await asyncio.sleep(0.05)
        assert server.started

        # 1. Handshake rejection for unknown symbol
        with pytest.raises(ConnectionClosed) as exc_info:
            async with websockets.connect(f"ws://127.0.0.1:{port}/ws/market/UNKNOWN") as ws_bad:
                await asyncio.wait_for(ws_bad.recv(), timeout=2.0)
        assert exc_info.value.rcvd is not None
        assert exc_info.value.rcvd.code == 1008
        assert exc_info.value.rcvd.reason == "ERR_INSTRUMENT_NOT_FOUND"

        # 2. Fan-out + STALE -> LIVE -> STALE heartbeat lifecycle
        async with (
            websockets.connect(f"ws://127.0.0.1:{port}/ws/market/BTCUSDT") as ws1,
            websockets.connect(f"ws://127.0.0.1:{port}/ws/market/BTCUSDT") as ws2,
        ):
            initial_hb1_raw = await asyncio.wait_for(ws1.recv(), timeout=2.0)
            initial_hb2_raw = await asyncio.wait_for(ws2.recv(), timeout=2.0)
            initial_hb = _as_dict(json.loads(str(initial_hb1_raw)))
            initial_hb2 = _as_dict(json.loads(str(initial_hb2_raw)))
            assert initial_hb["type"] == "heartbeat"
            assert initial_hb["symbol"] == "BTCUSDT"
            assert initial_hb["status"] == "STALE"
            assert initial_hb2["type"] == "heartbeat"
            assert initial_hb2["status"] == "STALE"

            now_unix = int(datetime.now(UTC).timestamp())
            bar_time = (now_unix // 60) * 60
            tick_msg = WsCandleMessage(
                symbol="BTCUSDT",
                status="LIVE",
                server_time=now_unix,
                candle=CandleDTO(
                    time=bar_time,
                    open=Decimal("94200.00000000"),
                    high=Decimal("94250.50000000"),
                    low=Decimal("94190.00000000"),
                    close=Decimal("94210.50000000"),
                    volume=Decimal("3.25000000"),
                    is_closed=False,
                ),
            )
            await redis_pub.publish("market:kline:BTCUSDT", tick_msg.model_dump_json())

            async def _recv_until_type(
                ws: websockets.ClientConnection,
                expected_type: str,
                expected_status: str | None = None,
            ) -> dict[str, Any]:
                deadline = asyncio.get_running_loop().time() + 3.5
                while True:
                    remaining = deadline - asyncio.get_running_loop().time()
                    assert remaining > 0, (
                        f"Timed out waiting for {expected_type} ({expected_status})"
                    )
                    frame_raw = await asyncio.wait_for(ws.recv(), timeout=remaining)
                    frame = _as_dict(json.loads(str(frame_raw)))
                    if frame.get("type") == expected_type and (
                        expected_status is None or frame.get("status") == expected_status
                    ):
                        return frame

            ws1_candle, ws2_candle = await asyncio.gather(
                _recv_until_type(ws1, "candle"),
                _recv_until_type(ws2, "candle"),
            )
            assert ws1_candle["symbol"] == "BTCUSDT"
            assert _as_dict(ws1_candle["candle"])["close"] == "94210.50000000"
            assert _as_dict(ws2_candle["candle"])["close"] == "94210.50000000"

            live_hb = await _recv_until_type(ws1, "heartbeat", "LIVE")
            assert live_hb["last_tick_time"] is not None

            # Wait past feed_stale_threshold_seconds (0.8s) for transition back to STALE
            stale_hb = await _recv_until_type(ws1, "heartbeat", "STALE")
            assert stale_hb["status"] == "STALE"
    finally:
        await redis_pub.aclose()
        server.should_exit = True
        await asyncio.wait_for(server_task, timeout=10.0)
        sock.close()
