import asyncio
import csv
import io
import json
import random
import time
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Protocol

import httpx
import structlog
from redis.asyncio import Redis

from scryer.config import Settings
from scryer.schemas.market import CandleDTO, FeedStatus, WsCandleMessage
from scryer.services.market_repo import CandleUpsertRow, MarketRepo
from scryer.services.worker_health import WorkerHealthRegistry

logger = structlog.get_logger(__name__)

_RANGE_DAYS_MAP: dict[str, int] = {
    "1d": 7,
    "5d": 10,
    "1mo": 35,
    "3mo": 95,
    "6mo": 185,
    "1y": 366,
    "2y": 732,
    "5y": 1830,
}


class EquityFeedError(Exception):
    """Raised when an equity market data provider fails or returns invalid data."""


class EquityFeedProvider(Protocol):
    async def fetch_1m_candles(
        self,
        symbol: str,
        range_str: str = "5d",
    ) -> list[CandleUpsertRow]: ...

    async def fetch_daily_candles(
        self,
        symbol: str,
        range_str: str = "6mo",
    ) -> list[CandleUpsertRow]: ...


def _parse_positive_decimal(raw_value: object) -> Decimal:
    if raw_value is None or isinstance(raw_value, bool | float):
        raise ValueError("invalid_decimal_input")
    value = raw_value if isinstance(raw_value, Decimal) else Decimal(str(raw_value))
    if not value.is_finite() or value <= Decimal("0"):
        raise ValueError("non_positive_or_non_finite_decimal")
    return value


def _parse_non_negative_decimal(raw_value: object) -> Decimal:
    if raw_value is None or raw_value == "":
        return Decimal("0")
    if isinstance(raw_value, bool | float):
        raise ValueError("invalid_decimal_input")
    value = raw_value if isinstance(raw_value, Decimal) else Decimal(str(raw_value))
    if not value.is_finite() or value < Decimal("0"):
        raise ValueError("negative_or_non_finite_decimal")
    return value


class YahooEquityFeedProvider:
    def __init__(self, client: httpx.AsyncClient, settings: Settings) -> None:
        self._client = client
        self._settings = settings

    async def fetch_1m_candles(
        self,
        symbol: str,
        range_str: str = "5d",
    ) -> list[CandleUpsertRow]:
        return await self._fetch_chart(symbol=symbol, interval="1m", range_str=range_str)

    async def fetch_daily_candles(
        self,
        symbol: str,
        range_str: str = "6mo",
    ) -> list[CandleUpsertRow]:
        return await self._fetch_chart(symbol=symbol, interval="1d", range_str=range_str)

    async def _fetch_chart(
        self,
        *,
        symbol: str,
        interval: str,
        range_str: str,
    ) -> list[CandleUpsertRow]:
        normalized = symbol.strip().upper()
        url = f"{self._settings.yahoo_chart_url.rstrip('/')}/{normalized}"
        headers = {
            "User-Agent": self._settings.yahoo_user_agent,
            "Accept": "application/json",
        }
        try:
            response = await self._client.get(
                url,
                params={
                    "interval": interval,
                    "range": range_str,
                    "includePrePost": "false",
                },
                headers=headers,
            )
        except httpx.HTTPError as exc:
            raise EquityFeedError(f"Yahoo HTTP error for {normalized}: {exc}") from exc

        if response.status_code == 429 or response.status_code >= 400:
            raise EquityFeedError(f"Yahoo returned HTTP {response.status_code} for {normalized}")

        try:
            payload = json.loads(response.text, parse_float=Decimal)
        except json.JSONDecodeError as exc:
            raise EquityFeedError(f"Yahoo malformed JSON for {normalized}") from exc

        if not isinstance(payload, dict):
            raise EquityFeedError(f"Yahoo unexpected payload for {normalized}")

        chart = payload.get("chart")
        if not isinstance(chart, dict):
            raise EquityFeedError(f"Yahoo missing chart object for {normalized}")

        if chart.get("error") is not None:
            raise EquityFeedError(f"Yahoo chart error for {normalized}: {chart.get('error')}")

        results = chart.get("result")
        if not isinstance(results, list) or not results or not isinstance(results[0], dict):
            raise EquityFeedError(f"Yahoo empty chart result for {normalized}")

        result = results[0]
        timestamps = result.get("timestamp")
        indicators = result.get("indicators")
        if not isinstance(timestamps, list) or not isinstance(indicators, dict):
            raise EquityFeedError(f"Yahoo missing timestamp/indicators for {normalized}")

        quotes = indicators.get("quote")
        if not isinstance(quotes, list) or not quotes or not isinstance(quotes[0], dict):
            raise EquityFeedError(f"Yahoo missing quote array for {normalized}")

        quote = quotes[0]
        opens = quote.get("open")
        highs = quote.get("high")
        lows = quote.get("low")
        closes = quote.get("close")
        volumes = quote.get("volume")
        if not all(isinstance(arr, list) for arr in (opens, highs, lows, closes)):
            raise EquityFeedError(f"Yahoo malformed OHLC arrays for {normalized}")

        assert isinstance(opens, list)
        assert isinstance(highs, list)
        assert isinstance(lows, list)
        assert isinstance(closes, list)

        now_utc = datetime.now(UTC)
        current_minute = now_utc.replace(second=0, microsecond=0)
        rows: list[CandleUpsertRow] = []

        for idx, raw_ts in enumerate(timestamps):
            if raw_ts is None or isinstance(raw_ts, bool):
                continue
            try:
                ts_sec = int(raw_ts)
                raw_o = opens[idx] if idx < len(opens) else None
                raw_h = highs[idx] if idx < len(highs) else None
                raw_l = lows[idx] if idx < len(lows) else None
                raw_c = closes[idx] if idx < len(closes) else None
                raw_v = volumes[idx] if isinstance(volumes, list) and idx < len(volumes) else None

                open_p = _parse_positive_decimal(raw_o)
                high_p = _parse_positive_decimal(raw_h)
                low_p = _parse_positive_decimal(raw_l)
                close_p = _parse_positive_decimal(raw_c)
                volume_val = _parse_non_negative_decimal(raw_v)

                dt_utc = datetime.fromtimestamp(ts_sec, tz=UTC)
                if interval == "1d":
                    bar_time = dt_utc.replace(hour=0, minute=0, second=0, microsecond=0)
                    is_closed = True
                else:
                    bar_time = dt_utc.replace(second=0, microsecond=0)
                    is_closed = bar_time < current_minute

                rows.append(
                    CandleUpsertRow(
                        time=bar_time,
                        symbol=normalized,
                        open=open_p,
                        high=high_p,
                        low=low_p,
                        close=close_p,
                        volume=volume_val,
                        is_closed=is_closed,
                    )
                )
            except (TypeError, ValueError, InvalidOperation, OverflowError, OSError):
                continue

        if not rows:
            raise EquityFeedError(f"Yahoo returned zero valid bars for {normalized}")

        rows.sort(key=lambda r: r.time)
        return rows


class StooqEquityFeedProvider:
    def __init__(self, client: httpx.AsyncClient, settings: Settings) -> None:
        self._client = client
        self._settings = settings

    async def fetch_1m_candles(
        self,
        symbol: str,
        range_str: str = "5d",
    ) -> list[CandleUpsertRow]:
        _ = (symbol, range_str)
        return []

    async def fetch_daily_candles(
        self,
        symbol: str,
        range_str: str = "6mo",
    ) -> list[CandleUpsertRow]:
        normalized = symbol.strip().upper()
        stooq_ticker = normalized.lower() if "." in normalized else f"{normalized.lower()}.us"
        headers = {
            "User-Agent": self._settings.yahoo_user_agent,
            "Accept": "text/csv",
        }
        try:
            response = await self._client.get(
                self._settings.stooq_csv_url,
                params={"s": stooq_ticker, "i": "d"},
                headers=headers,
            )
        except httpx.HTTPError as exc:
            raise EquityFeedError(f"Stooq HTTP error for {normalized}: {exc}") from exc

        if response.status_code >= 400:
            raise EquityFeedError(f"Stooq returned HTTP {response.status_code} for {normalized}")

        body = response.text.strip()
        if not body or "no data" in body.lower():
            return []

        reader = csv.DictReader(io.StringIO(body))
        fieldnames = reader.fieldnames or []
        required = {"Date", "Open", "High", "Low", "Close"}
        if not required.issubset(set(fieldnames)):
            raise EquityFeedError(f"Stooq malformed CSV header for {normalized}")

        days_window = _RANGE_DAYS_MAP.get(range_str, 185)
        cutoff_date = datetime.now(UTC).date() - timedelta(days=days_window)
        rows: list[CandleUpsertRow] = []

        for raw_row in reader:
            try:
                raw_date = raw_row.get("Date")
                if not raw_date:
                    continue
                bar_date = date.fromisoformat(raw_date.strip())
                if bar_date < cutoff_date:
                    continue

                open_p = _parse_positive_decimal(raw_row.get("Open"))
                high_p = _parse_positive_decimal(raw_row.get("High"))
                low_p = _parse_positive_decimal(raw_row.get("Low"))
                close_p = _parse_positive_decimal(raw_row.get("Close"))
                volume_val = _parse_non_negative_decimal(raw_row.get("Volume"))

                rows.append(
                    CandleUpsertRow(
                        time=datetime(
                            bar_date.year,
                            bar_date.month,
                            bar_date.day,
                            0,
                            0,
                            0,
                            tzinfo=UTC,
                        ),
                        symbol=normalized,
                        open=open_p,
                        high=high_p,
                        low=low_p,
                        close=close_p,
                        volume=volume_val,
                        is_closed=True,
                    )
                )
            except (TypeError, ValueError, InvalidOperation):
                continue

        rows.sort(key=lambda r: r.time)
        return rows


class FallbackEquityFeedProvider:
    def __init__(
        self,
        primary: EquityFeedProvider,
        secondary: EquityFeedProvider,
    ) -> None:
        self._primary = primary
        self._secondary = secondary

    async def fetch_1m_candles(
        self,
        symbol: str,
        range_str: str = "5d",
    ) -> list[CandleUpsertRow]:
        try:
            rows = await self._primary.fetch_1m_candles(symbol, range_str=range_str)
            if rows:
                return rows
            reason = "empty_result"
        except (EquityFeedError, httpx.HTTPError, ValueError) as exc:
            reason = str(exc)

        logger.warning(
            "equity_feed_fallback_triggered",
            symbol=symbol.strip().upper(),
            interval="1m",
            reason=reason,
        )
        return await self._secondary.fetch_1m_candles(symbol, range_str=range_str)

    async def fetch_daily_candles(
        self,
        symbol: str,
        range_str: str = "6mo",
    ) -> list[CandleUpsertRow]:
        try:
            rows = await self._primary.fetch_daily_candles(symbol, range_str=range_str)
            if rows:
                return rows
            reason = "empty_result"
        except (EquityFeedError, httpx.HTTPError, ValueError) as exc:
            reason = str(exc)

        logger.warning(
            "equity_feed_fallback_triggered",
            symbol=symbol.strip().upper(),
            interval="1d",
            reason=reason,
        )
        return await self._secondary.fetch_daily_candles(symbol, range_str=range_str)


def _hours_to_timedelta(hours: float) -> timedelta:
    seconds_dec = Decimal(str(hours)) * Decimal("3600")
    millis = int((seconds_dec * Decimal("1000")).to_integral_value())
    return timedelta(milliseconds=millis)


async def _pace_request(stop_event: asyncio.Event, delay_seconds: float = 0.25) -> bool:
    try:
        await asyncio.wait_for(stop_event.wait(), timeout=delay_seconds)
        return True
    except TimeoutError:
        return False


class EquityFeedWorker:
    def __init__(
        self,
        settings: Settings,
        repo: MarketRepo,
        redis_client: Redis,
        provider: EquityFeedProvider | None = None,
        worker_health: WorkerHealthRegistry | None = None,
        in_flight_backfills: set[str] | None = None,
    ) -> None:
        self._settings = settings
        self._repo = repo
        self._redis = redis_client
        self._provider = provider
        self._worker_health = worker_health
        self._in_flight_backfills: set[str] = (
            in_flight_backfills if in_flight_backfills is not None else set()
        )

    async def _load_active_equity_symbols(self) -> list[str]:
        instruments = await self._repo.list_instruments(active_only=True)
        db_symbols = [
            inst.symbol.strip().upper()
            for inst in instruments
            if inst.asset_class == "equity" and inst.symbol.strip()
        ]
        if db_symbols:
            return list(dict.fromkeys(db_symbols))
        return self._settings.tracked_equity_symbol_list()

    async def backfill_symbols(
        self,
        symbols: Sequence[str],
        stop_event: asyncio.Event,
    ) -> None:
        normalized = list(dict.fromkeys(s.strip().upper() for s in symbols if s.strip()))
        if not normalized or stop_event.is_set():
            return

        async with httpx.AsyncClient(timeout=15) as http_client:
            provider = self._provider or FallbackEquityFeedProvider(
                primary=YahooEquityFeedProvider(client=http_client, settings=self._settings),
                secondary=StooqEquityFeedProvider(client=http_client, settings=self._settings),
            )

            for idx, symbol in enumerate(normalized):
                if stop_event.is_set():
                    return
                if symbol in self._in_flight_backfills:
                    continue

                self._in_flight_backfills.add(symbol)
                try:
                    candles_1m: list[CandleUpsertRow] = []
                    candles_1d: list[CandleUpsertRow] = []

                    try:
                        candles_1m = await provider.fetch_1m_candles(symbol, range_str="5d")
                        if candles_1m:
                            await self._repo.upsert_candles_1m(candles_1m)
                    except asyncio.CancelledError:
                        raise
                    except Exception as exc:
                        logger.warning(
                            "equity_ondemand_1m_backfill_failed",
                            symbol=symbol,
                            error=str(exc),
                        )

                    if await _pace_request(stop_event):
                        return

                    try:
                        candles_1d = await provider.fetch_daily_candles(symbol, range_str="6mo")
                        if candles_1d:
                            await self._repo.upsert_candles_1d(candles_1d)
                    except asyncio.CancelledError:
                        raise
                    except Exception as exc:
                        logger.warning(
                            "equity_ondemand_1d_backfill_failed",
                            symbol=symbol,
                            error=str(exc),
                        )

                    latest = (
                        candles_1m[-1] if candles_1m else (candles_1d[-1] if candles_1d else None)
                    )
                    if latest is not None:
                        try:
                            await self._publish_latest_candle(symbol, latest)
                        except asyncio.CancelledError:
                            raise
                        except Exception as exc:
                            logger.warning(
                                "equity_ondemand_publish_failed",
                                symbol=symbol,
                                error=str(exc),
                            )

                    logger.info(
                        "equity_ondemand_backfill_completed",
                        symbol=symbol,
                        count_1m=len(candles_1m),
                        count_1d=len(candles_1d),
                    )
                finally:
                    self._in_flight_backfills.discard(symbol)

                if idx < len(normalized) - 1 and await _pace_request(stop_event):
                    return

    async def _publish_latest_candle(
        self,
        symbol: str,
        candle: CandleUpsertRow,
    ) -> None:
        now_utc = datetime.now(UTC)
        now_unix = int(now_utc.timestamp())
        stale_delta = _hours_to_timedelta(self._settings.equity_stale_threshold_hours)
        status: FeedStatus = "LIVE" if (now_utc - candle.time) <= stale_delta else "STALE"
        ttl_seconds = max(3600, int(self._settings.equity_poll_interval_seconds * 4))

        await self._redis.set(
            f"market:last_tick:{symbol}",
            str(now_unix),
            ex=ttl_seconds,
        )
        ws_msg = WsCandleMessage(
            symbol=symbol,
            status=status,
            server_time=now_unix,
            candle=CandleDTO(
                time=int(candle.time.timestamp()),
                open=candle.open,
                high=candle.high,
                low=candle.low,
                close=candle.close,
                volume=candle.volume,
                is_closed=candle.is_closed,
            ),
        )
        await self._redis.publish(f"market:kline:{symbol}", ws_msg.model_dump_json())

    async def run_session(self, stop_event: asyncio.Event) -> None:
        symbols = await self._load_active_equity_symbols()
        if not symbols:
            await stop_event.wait()
            return

        async with httpx.AsyncClient(timeout=15) as http_client:
            provider = self._provider or FallbackEquityFeedProvider(
                primary=YahooEquityFeedProvider(client=http_client, settings=self._settings),
                secondary=StooqEquityFeedProvider(client=http_client, settings=self._settings),
            )

            latest_daily_by_symbol: dict[str, CandleUpsertRow] = {}
            backfill_successes = 0
            for idx, symbol in enumerate(symbols):
                if stop_event.is_set():
                    return
                if symbol in self._in_flight_backfills:
                    continue

                self._in_flight_backfills.add(symbol)
                try:
                    candles_1m: list[CandleUpsertRow] = []
                    candles_1d: list[CandleUpsertRow] = []
                    symbol_succeeded = False
                    try:
                        candles_1m = await provider.fetch_1m_candles(symbol, range_str="5d")
                        if candles_1m:
                            await self._repo.upsert_candles_1m(candles_1m)
                            symbol_succeeded = True
                    except asyncio.CancelledError:
                        raise
                    except Exception as exc:
                        logger.warning(
                            "equity_startup_1m_backfill_failed",
                            symbol=symbol,
                            error=str(exc),
                        )

                    if await _pace_request(stop_event):
                        return

                    try:
                        candles_1d = await provider.fetch_daily_candles(symbol, range_str="6mo")
                        if candles_1d:
                            await self._repo.upsert_candles_1d(candles_1d)
                            latest_daily_by_symbol[symbol] = candles_1d[-1]
                            symbol_succeeded = True
                    except asyncio.CancelledError:
                        raise
                    except Exception as exc:
                        logger.warning(
                            "equity_startup_1d_backfill_failed",
                            symbol=symbol,
                            error=str(exc),
                        )

                    if symbol_succeeded:
                        backfill_successes += 1

                    latest = candles_1m[-1] if candles_1m else latest_daily_by_symbol.get(symbol)
                    if latest is not None:
                        await self._publish_latest_candle(symbol, latest)
                    logger.info(
                        "equity_backfill_completed",
                        symbol=symbol,
                        count_1m=len(candles_1m),
                        count_1d=len(candles_1d),
                    )
                finally:
                    self._in_flight_backfills.discard(symbol)
                if idx < len(symbols) - 1 and await _pace_request(stop_event):
                    return

            if self._worker_health is not None and not stop_event.is_set():
                if backfill_successes > 0:
                    self._worker_health.record_success("equity_feed")
                else:
                    self._worker_health.record_error(
                        "equity_feed",
                        "ERR_EQUITY_FEED_FETCH_FAILED",
                    )

            while not stop_event.is_set():
                try:
                    await asyncio.wait_for(
                        stop_event.wait(),
                        timeout=self._settings.equity_poll_interval_seconds,
                    )
                    break
                except TimeoutError:
                    pass

                symbols = await self._load_active_equity_symbols()
                poll_successes = 0
                for idx, symbol in enumerate(symbols):
                    if stop_event.is_set():
                        return
                    if symbol in self._in_flight_backfills:
                        continue

                    self._in_flight_backfills.add(symbol)
                    try:
                        symbol_succeeded = False
                        candles_1m = []
                        try:
                            candles_1m = await provider.fetch_1m_candles(symbol, range_str="1d")
                            if candles_1m:
                                await self._repo.upsert_candles_1m(candles_1m)
                                symbol_succeeded = True
                        except asyncio.CancelledError:
                            raise
                        except Exception as exc:
                            logger.warning(
                                "equity_poll_1m_failed",
                                symbol=symbol,
                                error=str(exc),
                            )

                        if candles_1m:
                            await self._publish_latest_candle(symbol, candles_1m[-1])
                        else:
                            if await _pace_request(stop_event):
                                return
                            try:
                                candles_1d = await provider.fetch_daily_candles(
                                    symbol, range_str="5d"
                                )
                                if candles_1d:
                                    await self._repo.upsert_candles_1d(candles_1d)
                                    latest_daily_by_symbol[symbol] = candles_1d[-1]
                                    symbol_succeeded = True
                            except asyncio.CancelledError:
                                raise
                            except Exception as exc:
                                logger.warning(
                                    "equity_poll_1d_failed",
                                    symbol=symbol,
                                    error=str(exc),
                                )

                            fallback_latest = latest_daily_by_symbol.get(symbol)
                            if fallback_latest is not None:
                                await self._publish_latest_candle(symbol, fallback_latest)

                        if symbol_succeeded:
                            poll_successes += 1
                    finally:
                        self._in_flight_backfills.discard(symbol)

                    if idx < len(symbols) - 1 and await _pace_request(stop_event):
                        return

                if self._worker_health is not None and not stop_event.is_set():
                    if poll_successes > 0:
                        self._worker_health.record_success("equity_feed")
                    else:
                        self._worker_health.record_error(
                            "equity_feed",
                            "ERR_EQUITY_FEED_FETCH_FAILED",
                        )


async def run_equity_feed_session(
    settings: Settings,
    repo: MarketRepo,
    redis_client: Redis,
    stop_event: asyncio.Event,
    worker_health: WorkerHealthRegistry | None = None,
    in_flight_backfills: set[str] | None = None,
) -> None:
    worker = EquityFeedWorker(
        settings=settings,
        repo=repo,
        redis_client=redis_client,
        worker_health=worker_health,
        in_flight_backfills=in_flight_backfills,
    )
    await worker.run_session(stop_event)


async def supervise_equity_worker(
    settings: Settings,
    repo: MarketRepo,
    redis_client: Redis,
    stop_event: asyncio.Event,
    worker_health: WorkerHealthRegistry | None = None,
    in_flight_backfills: set[str] | None = None,
) -> None:
    backoff = 1.0
    while not stop_event.is_set():
        session_started = time.monotonic()
        try:
            await run_equity_feed_session(
                settings=settings,
                repo=repo,
                redis_client=redis_client,
                stop_event=stop_event,
                worker_health=worker_health,
                in_flight_backfills=in_flight_backfills,
            )
            backoff = 1.0
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            if worker_health is not None:
                worker_health.record_error("equity_feed", "ERR_EQUITY_WORKER_FAILED")
            if (time.monotonic() - session_started) >= 30.0:
                backoff = 1.0
            logger.warning(
                "equity_worker_retrying",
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
