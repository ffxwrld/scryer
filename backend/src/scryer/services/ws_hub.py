import asyncio
import json
import math
import random
import time
from contextlib import suppress

import structlog
from redis.asyncio import Redis

from scryer.config import Settings
from scryer.schemas.market import FeedStatus, WsHeartbeatMessage

logger = structlog.get_logger(__name__)

_CLIENT_QUEUE_MAXSIZE = 100
_REDIS_KLINE_PATTERN = "market:kline:*"


def _coerce_finite_timestamp(raw: object, fallback: int) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int | float):
        return fallback
    if isinstance(raw, float) and not math.isfinite(raw):
        return fallback
    try:
        return int(raw)
    except (OverflowError, ValueError):
        return fallback


class MarketWsHub:
    def __init__(
        self,
        redis_client: Redis,
        settings: Settings,
        equity_symbols: set[str] | None = None,
    ) -> None:
        self._redis = redis_client
        self._settings = settings
        self._equity_symbols: set[str] = (
            {s.strip().upper() for s in equity_symbols if s.strip()}
            if equity_symbols is not None
            else set(settings.tracked_equity_symbol_list())
        )
        self._clients: dict[str, set[asyncio.Queue[str]]] = {}
        self._last_tick_time: dict[str, int] = {}
        self._last_tick_mono: dict[str, float] = {}
        self._last_candle_time: dict[str, int] = {}
        self._symbol_status: dict[str, FeedStatus] = {}
        self._last_heartbeat_mono: dict[str, float] = {}
        self._subscribed_event = asyncio.Event()
        self._tasks: list[asyncio.Task[None]] = []

    async def start(self, stop_event: asyncio.Event) -> None:
        self._subscribed_event.clear()
        subscriber_task = asyncio.create_task(
            self._run_redis_subscriber(stop_event),
            name="market-ws-hub-subscriber",
        )
        heartbeat_task = asyncio.create_task(
            self._run_heartbeat_loop(stop_event),
            name="market-ws-hub-heartbeat",
        )
        self._tasks = [subscriber_task, heartbeat_task]

        with suppress(TimeoutError):
            await asyncio.wait_for(self._subscribed_event.wait(), timeout=2.0)

    async def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()

    @property
    def active_connections(self) -> int:
        return sum(len(queues) for queues in self._clients.values())

    def get_status(self, symbol: str) -> FeedStatus:
        normalized = symbol.strip().upper()
        if normalized in self._equity_symbols:
            last_candle_time = self._last_candle_time.get(normalized)
            if last_candle_time is None:
                return "STALE"
            threshold_seconds = self._settings.equity_stale_threshold_hours * 3600.0
            if (time.time() - last_candle_time) < threshold_seconds:
                return "LIVE"
            return "STALE"

        last_mono = self._last_tick_mono.get(normalized)
        if last_mono is None:
            return "STALE"
        if (time.monotonic() - last_mono) < self._settings.feed_stale_threshold_seconds:
            return "LIVE"
        return "STALE"

    def register(self, symbol: str) -> asyncio.Queue[str]:
        normalized = symbol.strip().upper()
        queue: asyncio.Queue[str] = asyncio.Queue(maxsize=_CLIENT_QUEUE_MAXSIZE)
        self._clients.setdefault(normalized, set()).add(queue)

        now_mono = time.monotonic()
        status = self.get_status(normalized)
        self._symbol_status[normalized] = status
        self._last_heartbeat_mono.setdefault(normalized, now_mono)

        initial_hb = WsHeartbeatMessage(
            symbol=normalized,
            status=status,
            last_tick_time=self._last_tick_time.get(normalized),
            server_time=int(time.time()),
        )
        self._enqueue(queue, initial_hb.model_dump_json())
        return queue

    def unregister(self, symbol: str, queue: asyncio.Queue[str]) -> None:
        normalized = symbol.strip().upper()
        queues = self._clients.get(normalized)
        if queues is None:
            return
        queues.discard(queue)
        if not queues:
            self._clients.pop(normalized, None)
            self._last_heartbeat_mono.pop(normalized, None)

    def _enqueue(self, queue: asyncio.Queue[str], payload: str) -> None:
        if queue.full():
            with suppress(asyncio.QueueEmpty):
                queue.get_nowait()
        with suppress(asyncio.QueueFull):
            queue.put_nowait(payload)

    def _broadcast(self, symbol: str, payload: str) -> None:
        queues = self._clients.get(symbol)
        if not queues:
            return
        for queue in list(queues):
            self._enqueue(queue, payload)

    def _build_heartbeat_json(self, symbol: str, status: FeedStatus) -> str:
        msg = WsHeartbeatMessage(
            symbol=symbol,
            status=status,
            last_tick_time=self._last_tick_time.get(symbol),
            server_time=int(time.time()),
        )
        return msg.model_dump_json()

    def _handle_pubsub_message(self, channel: str, raw_data: str) -> None:
        symbol = channel.rsplit(":", 1)[-1].strip().upper()
        if not symbol:
            return

        try:
            parsed = json.loads(raw_data)
        except json.JSONDecodeError:
            logger.warning("ws_hub_invalid_json", channel=channel)
            return

        if not isinstance(parsed, dict):
            logger.warning("ws_hub_unexpected_payload", channel=channel)
            return

        candle = parsed.get("candle")
        tick_time_raw = parsed.get("server_time")
        candle_time_raw = candle.get("time") if isinstance(candle, dict) else None
        if tick_time_raw is None:
            tick_time_raw = candle_time_raw
        if candle_time_raw is None:
            candle_time_raw = tick_time_raw

        now_unix = int(time.time())
        tick_time = _coerce_finite_timestamp(tick_time_raw, now_unix)
        candle_time = _coerce_finite_timestamp(candle_time_raw, tick_time)
        now_mono = time.monotonic()

        self._last_tick_time[symbol] = tick_time
        self._last_tick_mono[symbol] = now_mono
        self._last_candle_time[symbol] = candle_time

        self._broadcast(symbol, raw_data)

        current_status = self.get_status(symbol)
        previous_status = self._symbol_status.get(symbol)
        if previous_status != current_status:
            self._symbol_status[symbol] = current_status
            self._last_heartbeat_mono[symbol] = now_mono
            self._broadcast(symbol, self._build_heartbeat_json(symbol, current_status))

    async def _run_redis_subscriber(self, stop_event: asyncio.Event) -> None:
        backoff = 1.0
        while not stop_event.is_set():
            pubsub = self._redis.pubsub()
            try:
                await pubsub.psubscribe(_REDIS_KLINE_PATTERN)
                self._subscribed_event.set()
                backoff = 1.0

                while not stop_event.is_set():
                    message = await pubsub.get_message(
                        ignore_subscribe_messages=True,
                        timeout=0.5,
                    )
                    if message is None:
                        continue
                    channel = message.get("channel")
                    data = message.get("data")
                    if isinstance(channel, bytes):
                        channel = channel.decode("utf-8", errors="replace")
                    if isinstance(data, bytes):
                        data = data.decode("utf-8", errors="replace")
                    if isinstance(channel, str) and isinstance(data, str):
                        self._handle_pubsub_message(channel, data)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning(
                    "ws_hub_redis_subscriber_retrying",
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
            finally:
                with suppress(Exception):
                    await pubsub.punsubscribe(_REDIS_KLINE_PATTERN)
                with suppress(Exception):
                    await pubsub.aclose()

    async def _run_heartbeat_loop(self, stop_event: asyncio.Event) -> None:
        check_interval = max(
            0.02,
            min(
                self._settings.ws_heartbeat_seconds,
                self._settings.feed_stale_threshold_seconds / 2.0,
                0.5,
            ),
        )
        while not stop_event.is_set():
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=check_interval)
                break
            except TimeoutError:
                pass

            now_mono = time.monotonic()
            for symbol in list(self._clients.keys()):
                if not self._clients.get(symbol):
                    continue
                current_status = self.get_status(symbol)
                previous_status = self._symbol_status.get(symbol)
                last_hb = self._last_heartbeat_mono.get(symbol, 0.0)

                status_changed = current_status != previous_status
                heartbeat_due = (now_mono - last_hb) >= self._settings.ws_heartbeat_seconds

                if status_changed or heartbeat_due:
                    self._symbol_status[symbol] = current_status
                    self._last_heartbeat_mono[symbol] = now_mono
                    self._broadcast(symbol, self._build_heartbeat_json(symbol, current_status))
