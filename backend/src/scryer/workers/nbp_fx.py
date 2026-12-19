import asyncio
import json
import random
import time
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation

import httpx
import structlog

from scryer.config import Settings
from scryer.services.fx_repo import FxRateUpsertRow, FxRepo
from scryer.services.worker_health import WorkerHealthRegistry

logger = structlog.get_logger(__name__)

_NBP_STARTUP_BACKFILL_COUNT = 180
_NBP_POLL_COUNT = 5


def _parse_positive_decimal(raw_value: object) -> Decimal:
    if raw_value is None or isinstance(raw_value, bool | float):
        raise ValueError("invalid_decimal_input")
    value = raw_value if isinstance(raw_value, Decimal) else Decimal(str(raw_value))
    if not value.is_finite() or value <= Decimal("0"):
        raise ValueError("non_positive_or_non_finite_decimal")
    return value


def parse_nbp_rates_payload(raw_text: str, currency: str) -> list[FxRateUpsertRow]:
    normalized_currency = currency.strip().upper()
    pair = f"{normalized_currency}/PLN"

    try:
        payload = json.loads(raw_text, parse_float=Decimal)
    except json.JSONDecodeError as exc:
        logger.warning("nbp_fx_invalid_json", currency=normalized_currency, error=str(exc))
        return []

    if not isinstance(payload, dict):
        logger.warning("nbp_fx_unexpected_payload", currency=normalized_currency)
        return []

    rates = payload.get("rates")
    if not isinstance(rates, list):
        logger.warning("nbp_fx_missing_rates_list", currency=normalized_currency)
        return []

    rows: list[FxRateUpsertRow] = []
    for entry in rates:
        if not isinstance(entry, dict):
            logger.warning("nbp_fx_malformed_entry", currency=normalized_currency)
            continue
        try:
            raw_date = entry["effectiveDate"]
            if not isinstance(raw_date, str):
                raise ValueError("invalid_effective_date")
            parsed_date = date.fromisoformat(raw_date.strip())
            rate_val = _parse_positive_decimal(entry["mid"])
            rows.append(
                FxRateUpsertRow(
                    time=datetime(
                        parsed_date.year,
                        parsed_date.month,
                        parsed_date.day,
                        0,
                        0,
                        0,
                        tzinfo=UTC,
                    ),
                    pair=pair,
                    rate=rate_val,
                    source="nbp",
                )
            )
        except (KeyError, TypeError, ValueError, InvalidOperation):
            logger.warning("nbp_fx_malformed_entry", currency=normalized_currency)
            continue

    return rows


async def fetch_nbp_rates(
    client: httpx.AsyncClient,
    settings: Settings,
    currency: str,
    count: int,
) -> list[FxRateUpsertRow]:
    normalized_currency = currency.strip().upper()
    url = (
        f"{settings.nbp_api_url.rstrip('/')}/rates/A/"
        f"{normalized_currency}/last/{count}/?format=json"
    )
    response = await client.get(url, headers={"Accept": "application/json"})
    if response.status_code == 404:
        logger.info("nbp_fx_no_data", currency=normalized_currency, status_code=404)
        return []
    response.raise_for_status()
    return parse_nbp_rates_payload(response.text, normalized_currency)


class NbpFxWorker:
    def __init__(
        self,
        settings: Settings,
        fx_repo: FxRepo,
        worker_health: WorkerHealthRegistry | None = None,
    ) -> None:
        self._settings = settings
        self._fx_repo = fx_repo
        self._worker_health = worker_health

    async def backfill_and_poll(self, stop_event: asyncio.Event) -> None:
        currencies = self._settings.tracked_fx_currency_list()
        if not currencies:
            await stop_event.wait()
            return

        async with httpx.AsyncClient(timeout=15) as http_client:
            for currency in currencies:
                if stop_event.is_set():
                    return
                rows = await fetch_nbp_rates(
                    http_client,
                    self._settings,
                    currency,
                    _NBP_STARTUP_BACKFILL_COUNT,
                )
                upserted = await self._fx_repo.upsert_fx_rates(rows)
                logger.info("nbp_fx_backfill_completed", currency=currency, count=upserted)

            if self._worker_health is not None and not stop_event.is_set():
                self._worker_health.record_success("nbp_fx")

            while not stop_event.is_set():
                try:
                    await asyncio.wait_for(
                        stop_event.wait(),
                        timeout=self._settings.fx_poll_interval_seconds,
                    )
                    break
                except TimeoutError:
                    pass

                poll_succeeded = False
                for currency in currencies:
                    if stop_event.is_set():
                        return
                    try:
                        rows = await fetch_nbp_rates(
                            http_client,
                            self._settings,
                            currency,
                            _NBP_POLL_COUNT,
                        )
                        if rows:
                            await self._fx_repo.upsert_fx_rates(rows)
                        poll_succeeded = True
                    except httpx.HTTPError as exc:
                        logger.warning(
                            "nbp_fx_poll_failed",
                            currency=currency,
                            error=str(exc),
                        )

                if self._worker_health is not None and not stop_event.is_set():
                    if poll_succeeded:
                        self._worker_health.record_success("nbp_fx")
                    else:
                        self._worker_health.record_error(
                            "nbp_fx",
                            "ERR_NBP_FX_FETCH_FAILED",
                        )


async def run_nbp_fx_session(
    settings: Settings,
    fx_repo: FxRepo,
    stop_event: asyncio.Event,
    worker_health: WorkerHealthRegistry | None = None,
) -> None:
    worker = NbpFxWorker(
        settings=settings,
        fx_repo=fx_repo,
        worker_health=worker_health,
    )
    await worker.backfill_and_poll(stop_event)


async def supervise_nbp_fx_worker(
    settings: Settings,
    fx_repo: FxRepo,
    stop_event: asyncio.Event,
    worker_health: WorkerHealthRegistry | None = None,
) -> None:
    backoff = 1.0
    while not stop_event.is_set():
        session_started = time.monotonic()
        try:
            await run_nbp_fx_session(
                settings=settings,
                fx_repo=fx_repo,
                stop_event=stop_event,
                worker_health=worker_health,
            )
            backoff = 1.0
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            if worker_health is not None:
                worker_health.record_error("nbp_fx", "ERR_NBP_FX_WORKER_FAILED")
            if (time.monotonic() - session_started) >= 30.0:
                backoff = 1.0
            logger.warning(
                "nbp_fx_worker_retrying",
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
