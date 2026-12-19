import asyncio
import json
import random
import time
from contextlib import suppress
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation

import httpx
import structlog
from redis.asyncio import Redis
from websockets.asyncio.client import connect

from scryer.config import Settings
from scryer.schemas.market import CandleDTO, WsCandleMessage
from scryer.services.market_repo import CandleUpsertRow, MarketRepo
from scryer.services.worker_health import WorkerHealthRegistry

logger = structlog.get_logger(__name__)

_OPEN_CANDLE_DB_THROTTLE_SECONDS = 1.0


def _parse_finite_decimal(raw_value: object) -> Decimal:
    if raw_value is None or isinstance(raw_value, bool):
        raise ValueError("invalid_decimal_input")
    value = Decimal(str(raw_value))
    if not value.is_finite():
        raise ValueError("non_finite_decimal")
    return value


async def backfill_symbol(
    client: httpx.AsyncClient,
    settings: Settings,
    repo: MarketRepo,
    symbol: str,
    *,
    interval: str = "1m",
    limit: int | None = None,
) -> int:
    normalized = symbol.strip().upper()
    effective_limit = limit if limit is not None else settings.backfill_limit
    url = f"{settings.binance_rest_url.rstrip('/')}/api/v3/klines"
    response = await client.get(
        url,
        params={
            "symbol": normalized,
            "interval": interval,
            "limit": effective_limit,
        },
    )
    response.raise_for_status()
    raw_klines = response.json()

    now_ms = int(time.time() * 1000)
    rows: list[CandleUpsertRow] = []
    for item in raw_klines:
        try:
            open_time_ms = int(item[0])
            close_time_ms = int(item[6])
            bar_time = datetime.fromtimestamp(open_time_ms // 1000, tz=UTC)
            if interval == "1d":
                bar_time = bar_time.replace(hour=0, minute=0, second=0, microsecond=0)
            rows.append(
                CandleUpsertRow(
                    time=bar_time,
                    symbol=normalized,
                    open=_parse_finite_decimal(item[1]),
                    high=_parse_finite_decimal(item[2]),
                    low=_parse_finite_decimal(item[3]),
                    close=_parse_finite_decimal(item[4]),
                    volume=_parse_finite_decimal(item[5]),
                    is_closed=close_time_ms < now_ms,
                )
            )
        except (
            IndexError,
            KeyError,
            TypeError,
            ValueError,
            InvalidOperation,
            OverflowError,
            OSError,
        ):
            logger.warning("binance_rest_malformed_kline", symbol=normalized)
            continue

    if interval == "1d":
        return await repo.upsert_candles_1d(rows)
    return await repo.upsert_candles_1m(rows)


async def run_binance_kline_session(
    settings: Settings,
    repo: MarketRepo,
    redis_client: Redis,
    stop_event: asyncio.Event,
    worker_health: WorkerHealthRegistry | None = None,
) -> None:
    symbols = settings.tracked_crypto_symbol_list()
    if not symbols:
        await stop_event.wait()
        return

    async with httpx.AsyncClient(timeout=15.0) as http_client:
        for symbol in symbols:
            if stop_event.is_set():
                return
            upserted_1m = await backfill_symbol(http_client, settings, repo, symbol)
            upserted_1d = await backfill_symbol(
                http_client,
                settings,
                repo,
                symbol,
                interval="1d",
                limit=settings.daily_backfill_limit,
            )
            logger.info(
                "binance_backfill_completed",
                symbol=symbol,
                count_1m=upserted_1m,
                count_1d=upserted_1d,
            )

    if stop_event.is_set():
        return

    if worker_health is not None:
        worker_health.record_success("binance_ws")

    streams = "/".join(f"{symbol.lower()}@kline_1m" for symbol in symbols)
    ws_url = f"{settings.binance_ws_url}?streams={streams}"

    last_db_upsert_mono: dict[str, float] = {}
    last_tick_at: dict[str, int] = {}
    ttl_seconds = max(60, int(settings.feed_stale_threshold_seconds * 4))

    async with connect(
        ws_url,
        open_timeout=15.0,
        ping_interval=20.0,
        ping_timeout=20.0,
    ) as websocket:
        logger.info("binance_ws_connected", symbols=symbols)
        while not stop_event.is_set():
            recv_task = asyncio.create_task(websocket.recv())
            stop_task = asyncio.create_task(stop_event.wait())
            try:
                done, pending = await asyncio.wait(
                    {recv_task, stop_task},
                    return_when=asyncio.FIRST_COMPLETED,
                )
                for task in pending:
                    task.cancel()
                if pending:
                    await asyncio.gather(*pending, return_exceptions=True)

                if stop_task in done and stop_event.is_set():
                    break

                raw_message = recv_task.result()
            finally:
                for task in (recv_task, stop_task):
                    if not task.done():
                        task.cancel()
                        with suppress(asyncio.CancelledError):
                            await task

            if isinstance(raw_message, bytes):
                raw_text = raw_message.decode("utf-8", errors="replace")
            else:
                raw_text = raw_message

            try:
                payload = json.loads(raw_text)
            except json.JSONDecodeError:
                logger.warning("binance_ws_invalid_json")
                continue

            if not isinstance(payload, dict):
                continue

            data = payload.get("data", payload)
            if not isinstance(data, dict):
                continue

            kline = data.get("k")
            if not isinstance(kline, dict):
                continue

            try:
                raw_symbol = kline["s"]
                if not isinstance(raw_symbol, str) or not raw_symbol.strip():
                    raise ValueError("invalid_symbol")
                symbol = raw_symbol.strip().upper()
                open_time_ms = int(kline["t"])
                open_unix = open_time_ms // 1000
                open_time = datetime.fromtimestamp(open_unix, tz=UTC)
                open_price = _parse_finite_decimal(kline["o"])
                high_price = _parse_finite_decimal(kline["h"])
                low_price = _parse_finite_decimal(kline["l"])
                close_price = _parse_finite_decimal(kline["c"])
                volume = _parse_finite_decimal(kline["v"])
                is_closed = bool(kline["x"])
            except (
                KeyError,
                TypeError,
                ValueError,
                InvalidOperation,
                OverflowError,
                OSError,
            ):
                logger.warning("binance_ws_malformed_kline")
                continue

            now_mono = time.monotonic()
            last_persist = last_db_upsert_mono.get(symbol, 0.0)
            if is_closed or (now_mono - last_persist) >= _OPEN_CANDLE_DB_THROTTLE_SECONDS:
                await repo.upsert_candles_1m(
                    [
                        CandleUpsertRow(
                            time=open_time,
                            symbol=symbol,
                            open=open_price,
                            high=high_price,
                            low=low_price,
                            close=close_price,
                            volume=volume,
                            is_closed=is_closed,
                        )
                    ]
                )
                last_db_upsert_mono[symbol] = now_mono

            now_unix = int(time.time())
            last_tick_at[symbol] = now_unix
            await redis_client.set(
                f"market:last_tick:{symbol}",
                str(now_unix),
                ex=ttl_seconds,
            )

            ws_msg = WsCandleMessage(
                symbol=symbol,
                status="LIVE",
                server_time=now_unix,
                candle=CandleDTO(
                    time=open_unix,
                    open=open_price,
                    high=high_price,
                    low=low_price,
                    close=close_price,
                    volume=volume,
                    is_closed=is_closed,
                ),
            )
            await redis_client.publish(f"market:kline:{symbol}", ws_msg.model_dump_json())
            if worker_health is not None:
                worker_health.record_success("binance_ws")


async def supervise_binance_worker(
    settings: Settings,
    repo: MarketRepo,
    redis_client: Redis,
    stop_event: asyncio.Event,
    worker_health: WorkerHealthRegistry | None = None,
) -> None:
    backoff = 1.0
    while not stop_event.is_set():
        session_started = time.monotonic()
        try:
            await run_binance_kline_session(
                settings,
                repo,
                redis_client,
                stop_event,
                worker_health=worker_health,
            )
            backoff = 1.0
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            if worker_health is not None:
                worker_health.record_error("binance_ws", "ERR_BINANCE_WS_DISCONNECTED")
            if (time.monotonic() - session_started) >= 30.0:
                backoff = 1.0
            logger.warning(
                "binance_worker_retrying",
                error=str(exc),
                backoff_seconds=round(backoff, 2),
            )
            delay = min(backoff * random.uniform(0.8, 1.2), 60.0)
            backoff = min(backoff * 2.0, 60.0)
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=delay)
                break
            except TimeoutError:
                pass
