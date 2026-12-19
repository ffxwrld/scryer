from __future__ import annotations

import asyncio
import json
from collections.abc import Sequence
from decimal import Decimal
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from scryer.config import Settings
from scryer.services.market_repo import CandleUpsertRow
from scryer.services.ws_hub import MarketWsHub
from scryer.workers import binance_kline


class _SequenceWebSocket:
    def __init__(self, messages: Sequence[str | bytes]) -> None:
        self._messages = list(messages)
        self._index = 0

    async def __aenter__(self) -> _SequenceWebSocket:
        return self

    async def __aexit__(self, *args: object) -> bool:
        return False

    async def recv(self) -> str | bytes:
        if self._index < len(self._messages):
            msg = self._messages[self._index]
            self._index += 1
            return msg
        await asyncio.sleep(5.0)
        return ""


def test_ws_hub_drops_oldest_frames_for_slow_client_without_blocking_fast_client() -> None:
    settings = Settings(
        enable_market_workers=False,
        ws_heartbeat_seconds=15.0,
        feed_stale_threshold_seconds=15.0,
    )
    hub = MarketWsHub(redis_client=MagicMock(), settings=settings)

    slow_queue = hub.register("BTCUSDT")
    fast_queue = hub.register("BTCUSDT")
    _ = fast_queue.get_nowait()  # drain initial STALE heartbeat

    fast_messages: list[dict[str, Any]] = []
    for idx in range(150):
        payload = json.dumps(
            {
                "type": "candle",
                "symbol": "BTCUSDT",
                "interval": "1m",
                "status": "LIVE",
                "server_time": 1797163200 + idx,
                "candle": {
                    "time": 1797163200,
                    "open": "94000.00000000",
                    "high": "94010.00000000",
                    "low": "93990.00000000",
                    "close": f"{94000 + idx}.00000000",
                    "volume": "1.00000000",
                    "is_closed": False,
                },
            }
        )
        hub._handle_pubsub_message("market:kline:BTCUSDT", payload)
        while not fast_queue.empty():
            fast_messages.append(json.loads(fast_queue.get_nowait()))

    fast_candles = [m for m in fast_messages if m["type"] == "candle"]
    assert len(fast_candles) == 150
    assert slow_queue.qsize() == 100

    slow_items = [json.loads(slow_queue.get_nowait()) for _ in range(slow_queue.qsize())]
    assert slow_items[0]["candle"]["close"] == "94050.00000000"
    assert slow_items[-1]["candle"]["close"] == "94149.00000000"


@pytest.mark.asyncio
async def test_backfill_symbol_preserves_extreme_decimal_precision() -> None:
    settings = Settings(enable_market_workers=False, backfill_limit=2)
    captured: list[Sequence[CandleUpsertRow]] = []

    async def _upsert(rows: Sequence[CandleUpsertRow]) -> int:
        captured.append(rows)
        return len(rows)

    repo = MagicMock()
    repo.upsert_candles_1m = AsyncMock(side_effect=_upsert)

    response = MagicMock()
    response.raise_for_status = MagicMock()
    response.json.return_value = [
        [
            1797163200000,
            "0.00000001",
            "99999999999.12345678",
            "0.00000001",
            "1e-8",
            "123456789012.00000001",
            1797163259999,
        ],
    ]
    http_client = MagicMock()
    http_client.get = AsyncMock(return_value=response)

    count = await binance_kline.backfill_symbol(http_client, settings, repo, "btcusdt")
    assert count == 1
    row = captured[0][0]
    assert row.symbol == "BTCUSDT"
    assert row.open == Decimal("0.00000001")
    assert row.high == Decimal("99999999999.12345678")
    assert row.close == Decimal("1e-8")
    assert row.volume == Decimal("123456789012.00000001")
    assert row.is_closed is True


@pytest.mark.asyncio
async def test_run_binance_kline_session_skips_malformed_kline_dict_without_crashing() -> None:
    """Regression test: malformed `data.k` payload must not crash the WS session."""
    settings = Settings(enable_market_workers=False, tracked_crypto_symbols="BTCUSDT")
    captured: list[Sequence[CandleUpsertRow]] = []

    async def _upsert(rows: Sequence[CandleUpsertRow]) -> int:
        captured.append(rows)
        return len(rows)

    repo = MagicMock()
    repo.upsert_candles_1m = AsyncMock(side_effect=_upsert)

    redis_client = MagicMock()
    redis_client.set = AsyncMock()
    redis_client.publish = AsyncMock()

    malformed_k_frame = json.dumps({"stream": "btcusdt@kline_1m", "data": {"k": {}}})
    valid_frame = json.dumps(
        {
            "stream": "btcusdt@kline_1m",
            "data": {
                "e": "kline",
                "k": {
                    "s": "BTCUSDT",
                    "t": 1797163200000,
                    "o": "0.00000001",
                    "h": "99999999999.12345678",
                    "l": "0.00000001",
                    "c": "0.00000001",
                    "v": "0.00000001",
                    "x": True,
                },
            },
        }
    )

    stop_event = asyncio.Event()

    async def _stop_after_frames() -> None:
        await asyncio.sleep(0.1)
        stop_event.set()

    fake_ws = _SequenceWebSocket([malformed_k_frame, valid_frame])
    stopper = asyncio.create_task(_stop_after_frames())
    try:
        with (
            patch.object(binance_kline, "backfill_symbol", AsyncMock(return_value=0)),
            patch.object(binance_kline, "connect", return_value=fake_ws),
        ):
            await binance_kline.run_binance_kline_session(
                settings=settings,
                repo=repo,
                redis_client=redis_client,
                stop_event=stop_event,
            )
    finally:
        if not stopper.done():
            stopper.cancel()

    assert len(captured) == 1
    assert redis_client.publish.await_count == 1


def test_ws_hub_skips_non_finite_timestamps_without_crashing() -> None:
    """Regression: NaN/Infinity timestamps in Redis JSON must not crash _handle_pubsub_message."""
    settings = Settings(enable_market_workers=False)
    hub = MarketWsHub(redis_client=MagicMock(), settings=settings)
    queue = hub.register("SPY")
    _ = queue.get_nowait()  # drain initial heartbeat

    hub._handle_pubsub_message(
        "market:kline:SPY",
        '{"symbol": "SPY", "server_time": NaN, "candle": {"time": Infinity, "close": "580.00"}}',
    )
    assert queue.qsize() >= 1
