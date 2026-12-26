import asyncio
import random
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from uuid import UUID

import httpx
import structlog
from pydantic import ValidationError
from redis.asyncio import Redis
from redis.exceptions import ResponseError

from scryer.config import Settings
from scryer.schemas.anomaly import AnomalyEventDTO, DeliveryStatus
from scryer.services.anomaly_repo import AnomalyRepo
from scryer.services.webhook_client import send_discord_alert, send_telegram_alert
from scryer.services.worker_health import WorkerHealthRegistry

logger = structlog.get_logger(__name__)

_STREAM_KEY = "stream:anomalies"
_GROUP_NAME = "scryer-alert-dispatchers"


def _decode_str(value: object) -> str | None:
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    if isinstance(value, str):
        return value
    return None


def _extract_payload(fields: Mapping[Any, Any] | None) -> str | None:
    if not isinstance(fields, Mapping):
        return None
    if "payload" in fields:
        return _decode_str(fields["payload"])
    if b"payload" in fields:
        return _decode_str(fields[b"payload"])
    return None


def _extract_stream_entries(
    raw: Any,
) -> list[tuple[str | bytes, Mapping[Any, Any] | None]]:
    if not raw:
        return []
    entries: list[tuple[str | bytes, Mapping[Any, Any] | None]] = []
    if isinstance(raw, dict):
        for stream_entries in raw.values():
            if isinstance(stream_entries, list):
                for item in stream_entries:
                    if isinstance(item, tuple) and len(item) >= 2:
                        entries.append((item[0], item[1]))
        return entries
    if isinstance(raw, list):
        for stream_item in raw:
            if isinstance(stream_item, list | tuple) and len(stream_item) >= 2:
                stream_entries = stream_item[1]
                if isinstance(stream_entries, list):
                    for item in stream_entries:
                        if isinstance(item, tuple) and len(item) >= 2:
                            entries.append((item[0], item[1]))
    return entries


@dataclass(frozen=True, slots=True)
class PelRecoveryResult:
    processed: int
    errors: int


class AlertDispatcherWorker:
    def __init__(
        self,
        settings: Settings,
        anomaly_repo: AnomalyRepo,
        redis_client: Redis,
        *,
        worker_health: WorkerHealthRegistry | None = None,
        consumer_name: str = "alert-dispatcher-1",
        claim_min_idle_ms: int = 60_000,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._settings = settings
        self._anomaly_repo = anomaly_repo
        self._redis = redis_client
        self._worker_health = worker_health
        self._consumer_name = consumer_name
        self._claim_min_idle_ms = claim_min_idle_ms
        self._injected_http_client = http_client

    async def ensure_group(self) -> None:
        try:
            await self._redis.xgroup_create(
                _STREAM_KEY,
                _GROUP_NAME,
                id="0",
                mkstream=True,
            )
        except ResponseError as exc:
            if "BUSYGROUP" not in str(exc):
                raise

    async def _process_stream_message(
        self,
        http_client: httpx.AsyncClient,
        msg_id: str | bytes,
        fields: Mapping[Any, Any] | None,
    ) -> None:
        raw_payload = _extract_payload(fields)
        if raw_payload is None:
            logger.warning("alert_dispatcher_poison_pill_missing_payload")
            await self._redis.xack(_STREAM_KEY, _GROUP_NAME, msg_id)
            return

        try:
            dto = AnomalyEventDTO.model_validate_json(raw_payload)
            UUID(dto.id)
        except (ValidationError, ValueError) as exc:
            logger.warning(
                "alert_dispatcher_poison_pill_invalid_payload",
                error_type=type(exc).__name__,
            )
            await self._redis.xack(_STREAM_KEY, _GROUP_NAME, msg_id)
            return

        discord_url = (
            self._settings.discord_webhook_url.strip() if self._settings.discord_webhook_url else ""
        )
        tg_token = (
            self._settings.telegram_bot_token.strip() if self._settings.telegram_bot_token else ""
        )
        tg_chat_id = (
            self._settings.telegram_chat_id.strip() if self._settings.telegram_chat_id else ""
        )

        discord_enabled = bool(discord_url)
        telegram_enabled = bool(tg_token and tg_chat_id)

        if not discord_enabled and not telegram_enabled:
            status: DeliveryStatus = "SKIPPED"
        else:
            results: list[DeliveryStatus] = []
            if discord_enabled:
                results.append(
                    await send_discord_alert(
                        http_client,
                        discord_url,
                        dto,
                        timeout_seconds=self._settings.webhook_timeout_seconds,
                    )
                )
            if telegram_enabled:
                results.append(
                    await send_telegram_alert(
                        http_client,
                        tg_token,
                        tg_chat_id,
                        dto,
                        timeout_seconds=self._settings.webhook_timeout_seconds,
                    )
                )
            status = "SENT" if results and all(r == "SENT" for r in results) else "FAILED"

        updated = await self._anomaly_repo.update_delivery_status(
            dto.id,
            dto.detected_at,
            status,
        )
        if not updated:
            logger.warning(
                "alert_dispatcher_missing_anomaly_row",
                anomaly_id=dto.id,
            )

        await self._redis.xack(_STREAM_KEY, _GROUP_NAME, msg_id)

    async def _drain_own_pel(
        self,
        http_client: httpx.AsyncClient,
        stop_event: asyncio.Event,
    ) -> PelRecoveryResult:
        processed = 0
        errors = 0
        last_id: str | bytes = "0-0"

        while not stop_event.is_set():
            resp = await self._redis.xreadgroup(
                _GROUP_NAME,
                self._consumer_name,
                {_STREAM_KEY: last_id},
                count=50,
            )
            entries = _extract_stream_entries(resp)
            if not entries:
                break

            last_id = entries[-1][0]
            for msg_id, fields in entries:
                if stop_event.is_set():
                    break
                try:
                    await self._process_stream_message(http_client, msg_id, fields)
                    processed += 1
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    errors += 1
                    logger.warning(
                        "alert_dispatcher_pel_message_failed",
                        error_type=type(exc).__name__,
                    )
                    if self._worker_health is not None:
                        self._worker_health.record_error(
                            "alert_dispatcher",
                            "ERR_ALERT_DISPATCHER_FAILED",
                        )

        return PelRecoveryResult(processed=processed, errors=errors)

    async def _reclaim_stale_pel(
        self,
        http_client: httpx.AsyncClient,
        stop_event: asyncio.Event,
    ) -> PelRecoveryResult:
        processed = 0
        errors = 0
        start_id: str | bytes = "0-0"

        while not stop_event.is_set():
            resp = await self._redis.xautoclaim(
                name=_STREAM_KEY,
                groupname=_GROUP_NAME,
                consumername=self._consumer_name,
                min_idle_time=self._claim_min_idle_ms,
                start_id=start_id,
                count=50,
            )
            next_cursor = resp[0]
            claimed_entries = resp[1] if len(resp) > 1 else []
            next_cursor_str = _decode_str(next_cursor) or "0-0"

            for item in claimed_entries:
                if stop_event.is_set():
                    break
                msg_id, fields = item[0], item[1]
                try:
                    await self._process_stream_message(http_client, msg_id, fields)
                    processed += 1
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    errors += 1
                    logger.warning(
                        "alert_dispatcher_autoclaim_message_failed",
                        error_type=type(exc).__name__,
                    )
                    if self._worker_health is not None:
                        self._worker_health.record_error(
                            "alert_dispatcher",
                            "ERR_ALERT_DISPATCHER_FAILED",
                        )

            if next_cursor_str in ("0-0", "0"):
                break
            if next_cursor == start_id and not claimed_entries:
                break
            start_id = next_cursor

        return PelRecoveryResult(processed=processed, errors=errors)

    async def recover_pending(
        self,
        stop_event: asyncio.Event,
        *,
        http_client: httpx.AsyncClient | None = None,
    ) -> PelRecoveryResult:
        await self.ensure_group()
        if http_client is not None:
            own_res = await self._drain_own_pel(http_client, stop_event)
            claim_res = await self._reclaim_stale_pel(http_client, stop_event)
            return PelRecoveryResult(
                processed=own_res.processed + claim_res.processed,
                errors=own_res.errors + claim_res.errors,
            )

        if self._injected_http_client is not None:
            own_res = await self._drain_own_pel(self._injected_http_client, stop_event)
            claim_res = await self._reclaim_stale_pel(self._injected_http_client, stop_event)
            return PelRecoveryResult(
                processed=own_res.processed + claim_res.processed,
                errors=own_res.errors + claim_res.errors,
            )

        async with httpx.AsyncClient(
            follow_redirects=False,
            timeout=self._settings.webhook_timeout_seconds,
        ) as owned_client:
            own_res = await self._drain_own_pel(owned_client, stop_event)
            claim_res = await self._reclaim_stale_pel(owned_client, stop_event)
            return PelRecoveryResult(
                processed=own_res.processed + claim_res.processed,
                errors=own_res.errors + claim_res.errors,
            )

    async def _run_with_client(
        self,
        http_client: httpx.AsyncClient,
        stop_event: asyncio.Event,
    ) -> None:
        recovery = await self.recover_pending(stop_event, http_client=http_client)
        if recovery.errors > 0:
            raise RuntimeError("transient_pel_delivery_failure")

        last_autoclaim_mono = time.monotonic()
        block_ms = min(5000, max(50, self._claim_min_idle_ms))

        while not stop_event.is_set():
            resp = await self._redis.xreadgroup(
                _GROUP_NAME,
                self._consumer_name,
                {_STREAM_KEY: ">"},
                count=50,
                block=block_ms,
            )
            entries = _extract_stream_entries(resp)
            for msg_id, fields in entries:
                if stop_event.is_set():
                    break
                await self._process_stream_message(http_client, msg_id, fields)

            now_mono = time.monotonic()
            if (now_mono - last_autoclaim_mono) * 1000.0 >= float(self._claim_min_idle_ms):
                claim_res = await self._reclaim_stale_pel(http_client, stop_event)
                last_autoclaim_mono = time.monotonic()
                if claim_res.errors > 0:
                    raise RuntimeError("transient_autoclaim_delivery_failure")

            if self._worker_health is not None and not stop_event.is_set():
                self._worker_health.record_success("alert_dispatcher")

    async def run_session(self, stop_event: asyncio.Event) -> None:
        await self.ensure_group()
        if self._injected_http_client is not None:
            await self._run_with_client(self._injected_http_client, stop_event)
            return

        async with httpx.AsyncClient(
            follow_redirects=False,
            timeout=self._settings.webhook_timeout_seconds,
        ) as http_client:
            await self._run_with_client(http_client, stop_event)


async def supervise_alert_dispatcher(
    settings: Settings,
    anomaly_repo: AnomalyRepo,
    redis_client: Redis,
    stop_event: asyncio.Event,
    worker_health: WorkerHealthRegistry | None = None,
    consumer_name: str = "alert-dispatcher-1",
    claim_min_idle_ms: int = 60_000,
) -> None:
    worker = AlertDispatcherWorker(
        settings=settings,
        anomaly_repo=anomaly_repo,
        redis_client=redis_client,
        worker_health=worker_health,
        consumer_name=consumer_name,
        claim_min_idle_ms=claim_min_idle_ms,
    )
    backoff = 1.0
    while not stop_event.is_set():
        session_started = time.monotonic()
        try:
            await worker.run_session(stop_event)
            backoff = 1.0
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            if worker_health is not None:
                worker_health.record_error("alert_dispatcher", "ERR_ALERT_DISPATCHER_FAILED")
            if (time.monotonic() - session_started) >= 30.0:
                backoff = 1.0
            logger.warning(
                "alert_dispatcher_retrying",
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
