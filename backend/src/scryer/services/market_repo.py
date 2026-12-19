from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import cast

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncEngine

from scryer.models.market import Instrument, MarketCandle1d, MarketCandle1m
from scryer.schemas.market import AssetClass, CandleDTO, CandleInterval, InstrumentDTO

INTERVAL_SOURCE_MAP: dict[CandleInterval, str] = {
    "1m": "market_candles_1m",
    "5m": "cagg_market_candles_5m",
    "15m": "cagg_market_candles_15m",
    "1h": "cagg_market_candles_1h",
    "1d": "cagg_market_candles_1d",
}

_UPSERT_BATCH_SIZE = 1000


@dataclass(frozen=True, slots=True)
class CandleUpsertRow:
    time: datetime
    symbol: str
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal
    is_closed: bool


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _utc_midnight(dt: datetime) -> datetime:
    return _ensure_utc(dt).replace(hour=0, minute=0, second=0, microsecond=0)


class MarketRepo:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def list_instruments(self, active_only: bool = True) -> list[InstrumentDTO]:
        stmt = select(Instrument).order_by(Instrument.symbol.asc())
        if active_only:
            stmt = stmt.where(Instrument.is_active.is_(True))

        async with self._engine.connect() as conn:
            result = await conn.execute(stmt)
            rows = result.all()

        return [
            InstrumentDTO(
                symbol=row.symbol,
                asset_class=cast(AssetClass, row.asset_class),
                base_currency=row.base_currency,
                quote_currency=row.quote_currency,
                source=row.source,
                is_active=bool(row.is_active),
            )
            for row in rows
        ]

    async def get_instrument(self, symbol: str) -> InstrumentDTO | None:
        normalized = symbol.strip().upper()
        if not normalized:
            return None

        stmt = select(Instrument).where(
            Instrument.symbol == normalized,
            Instrument.is_active.is_(True),
        )
        async with self._engine.connect() as conn:
            result = await conn.execute(stmt)
            row = result.first()

        if row is None:
            return None

        return InstrumentDTO(
            symbol=row.symbol,
            asset_class=cast(AssetClass, row.asset_class),
            base_currency=row.base_currency,
            quote_currency=row.quote_currency,
            source=row.source,
            is_active=bool(row.is_active),
        )

    async def upsert_candles_1m(self, candles: Sequence[CandleUpsertRow]) -> int:
        return await self._upsert_candles(model=MarketCandle1m, candles=candles)

    async def upsert_candles_1d(self, candles: Sequence[CandleUpsertRow]) -> int:
        return await self._upsert_candles(model=MarketCandle1d, candles=candles)

    async def _upsert_candles(
        self,
        *,
        model: type[MarketCandle1m] | type[MarketCandle1d],
        candles: Sequence[CandleUpsertRow],
    ) -> int:
        if not candles:
            return 0

        deduped: dict[tuple[str, datetime], dict[str, object]] = {}
        for row in candles:
            symbol = row.symbol.strip().upper()
            time_utc = _utc_midnight(row.time) if model is MarketCandle1d else _ensure_utc(row.time)
            deduped[(symbol, time_utc)] = {
                "time": time_utc,
                "symbol": symbol,
                "open": row.open,
                "high": row.high,
                "low": row.low,
                "close": row.close,
                "volume": row.volume,
                "is_closed": row.is_closed,
            }

        unique_values = list(deduped.values())
        async with self._engine.begin() as conn:
            for idx in range(0, len(unique_values), _UPSERT_BATCH_SIZE):
                chunk = unique_values[idx : idx + _UPSERT_BATCH_SIZE]
                stmt = pg_insert(model).values(chunk)
                upsert_stmt = stmt.on_conflict_do_update(
                    index_elements=["symbol", "time"],
                    set_={
                        "open": stmt.excluded.open,
                        "high": stmt.excluded.high,
                        "low": stmt.excluded.low,
                        "close": stmt.excluded.close,
                        "volume": stmt.excluded.volume,
                        "is_closed": stmt.excluded.is_closed,
                    },
                )
                await conn.execute(upsert_stmt)

        return len(unique_values)

    async def get_candles(
        self,
        symbol: str,
        interval: CandleInterval,
        limit: int = 500,
    ) -> list[CandleDTO]:
        normalized = symbol.strip().upper()
        if interval == "1d":
            query = text(
                """
                SELECT
                    EXTRACT(EPOCH FROM bucket_time)::BIGINT AS time,
                    open,
                    high,
                    low,
                    close,
                    volume,
                    is_closed
                FROM (
                    SELECT
                        COALESCE(c.time, d.time) AS bucket_time,
                        CASE
                            WHEN c.time IS NOT NULL
                                AND (d.time IS NULL OR NOT COALESCE(c.is_closed, FALSE))
                            THEN c.open
                            ELSE d.open
                        END AS open,
                        CASE
                            WHEN c.time IS NOT NULL
                                AND (d.time IS NULL OR NOT COALESCE(c.is_closed, FALSE))
                            THEN c.high
                            ELSE d.high
                        END AS high,
                        CASE
                            WHEN c.time IS NOT NULL
                                AND (d.time IS NULL OR NOT COALESCE(c.is_closed, FALSE))
                            THEN c.low
                            ELSE d.low
                        END AS low,
                        CASE
                            WHEN c.time IS NOT NULL
                                AND (d.time IS NULL OR NOT COALESCE(c.is_closed, FALSE))
                            THEN c.close
                            ELSE d.close
                        END AS close,
                        CASE
                            WHEN c.time IS NOT NULL
                                AND (d.time IS NULL OR NOT COALESCE(c.is_closed, FALSE))
                            THEN c.volume
                            ELSE d.volume
                        END AS volume,
                        CASE
                            WHEN c.time IS NOT NULL
                                AND (d.time IS NULL OR NOT COALESCE(c.is_closed, FALSE))
                            THEN COALESCE(c.is_closed, FALSE)
                            ELSE d.is_closed
                        END AS is_closed
                    FROM (
                        SELECT time, open, high, low, close, volume, is_closed
                        FROM market_candles_1d
                        WHERE symbol = :symbol
                    ) AS d
                    FULL OUTER JOIN (
                        SELECT time, open, high, low, close, volume, is_closed
                        FROM cagg_market_candles_1d
                        WHERE symbol = :symbol
                    ) AS c
                      ON d.time = c.time
                    ORDER BY COALESCE(c.time, d.time) DESC
                    LIMIT :limit
                ) AS merged_candles
                ORDER BY bucket_time ASC
                """
            )
        else:
            table_name = INTERVAL_SOURCE_MAP[interval]
            query = text(
                f"""
                SELECT
                    EXTRACT(EPOCH FROM time)::BIGINT AS time,
                    open,
                    high,
                    low,
                    close,
                    volume,
                    is_closed
                FROM (
                    SELECT time, open, high, low, close, volume, is_closed
                    FROM {table_name}
                    WHERE symbol = :symbol
                    ORDER BY time DESC
                    LIMIT :limit
                ) AS recent_candles
                ORDER BY time ASC
                """
            )

        async with self._engine.connect() as conn:
            result = await conn.execute(
                query,
                {"symbol": normalized, "limit": limit},
            )
            rows = result.all()

        return [
            CandleDTO(
                time=int(row.time),
                open=Decimal(row.open),
                high=Decimal(row.high),
                low=Decimal(row.low),
                close=Decimal(row.close),
                volume=Decimal(row.volume),
                is_closed=bool(row.is_closed),
            )
            for row in rows
        ]
