import asyncio
import json
import random
import time
from contextlib import suppress

import structlog
from pydantic import ValidationError
from redis.asyncio import Redis

from scryer.config import Settings
from scryer.schemas.anomaly import (
    AnomalyEventDTO,
    WsAnomalyHeartbeatMessage,
    WsAnomalyMessage,
)

logger = structlog.get_logger(__name__)

_CLIENT_QUEUE_MAXSIZE = 100
_REDIS_ANOMALIES_CHANNEL = "market:anomalies"


class AnomalyWsHub:
    def __init__(self, redis_client: Redis, settings: Settings) -> None:
        self._redis = redis_client
        self._settings = settings
        self._clients: set[asyncio.Queue[str]] = set()
        self._subscribed_event = asyncio.Event()
        self._tasks: list[asyncio.Task[None]] = []

    async def start(self, stop_event: asyncio.Event) -> None:
        self._subscribed_event.clear()
        subscriber_task = asyncio.create_task(
            self._run_redis_subscriber(stop_event),
            name="anomaly-ws-hub-subscriber",
        )
        heartbeat_task = asyncio.create_task(
            self._run_heartbeat_loop(stop_event),
            name="anomaly-ws-hub-heartbeat",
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
        return len(self._clients)

    def register(self) -> asyncio.Queue[str]:
        queue: asyncio.Queue[str] = asyncio.Queue(maxsize=_CLIENT_QUEUE_MAXSIZE)
        self._clients.add(queue)
        initial_hb = WsAnomalyHeartbeatMessage(
            type="heartbeat",
            status="LIVE",
            server_time=int(time.time()),
        )
        self._enqueue(queue, initial_hb.model_dump_json())
        return queue

    def unregister(self, queue: asyncio.Queue[str]) -> None:
        self._clients.discard(queue)

    def _enqueue(self, queue: asyncio.Queue[str], payload: str) -> None:
        if queue.full():
            with suppress(asyncio.QueueEmpty):
                queue.get_nowait()
        with suppress(asyncio.QueueFull):
            queue.put_nowait(payload)

    def _broadcast(self, payload: str) -> None:
        if not self._clients:
            return
        for queue in list(self._clients):
            self._enqueue(queue, payload)

    def _handle_pubsub_message(self, raw_data: str) -> None:
        try:
            parsed = json.loads(raw_data)
        except json.JSONDecodeError:
            logger.warning("anomaly_ws_hub_invalid_json")
            return

        if not isinstance(parsed, dict):
            logger.warning("anomaly_ws_hub_unexpected_payload")
            return

        try:
            if "anomaly" in parsed:
                ws_msg = WsAnomalyMessage.model_validate(parsed)
            else:
                dto = AnomalyEventDTO.model_validate(parsed)
                ws_msg = WsAnomalyMessage(
                    type="anomaly",
                    status="LIVE",
                    server_time=int(time.time()),
                    anomaly=dto,
                )
        except ValidationError:
            logger.warning("anomaly_ws_hub_invalid_payload")
            return

        self._broadcast(ws_msg.model_dump_json())

    async def _run_redis_subscriber(self, stop_event: asyncio.Event) -> None:
        backoff = 1.0
        while not stop_event.is_set():
            pubsub = self._redis.pubsub()
            try:
                await pubsub.subscribe(_REDIS_ANOMALIES_CHANNEL)
                self._subscribed_event.set()
                backoff = 1.0

                while not stop_event.is_set():
                    message = await pubsub.get_message(
                        ignore_subscribe_messages=True,
                        timeout=0.5,
                    )
                    if message is None:
                        continue
                    data = message.get("data")
                    if isinstance(data, bytes):
                        data = data.decode("utf-8", errors="replace")
                    if isinstance(data, str):
                        self._handle_pubsub_message(data)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning(
                    "anomaly_ws_hub_redis_subscriber_retrying",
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
                    await pubsub.unsubscribe(_REDIS_ANOMALIES_CHANNEL)
                with suppress(Exception):
                    await pubsub.aclose()

    async def _run_heartbeat_loop(self, stop_event: asyncio.Event) -> None:
        while not stop_event.is_set():
            try:
                await asyncio.wait_for(
                    stop_event.wait(),
                    timeout=self._settings.ws_heartbeat_seconds,
                )
                break
            except TimeoutError:
                pass

            if not self._clients:
                continue

            hb = WsAnomalyHeartbeatMessage(
                type="heartbeat",
                status="LIVE",
                server_time=int(time.time()),
            )
            self._broadcast(hb.model_dump_json())
