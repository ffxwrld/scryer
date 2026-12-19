from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Literal, cast
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine

from scryer.models.market import Instrument
from scryer.models.portfolio import Portfolio, PortfolioTransaction
from scryer.schemas.market import AssetClass


@dataclass(frozen=True, slots=True)
class PortfolioRecord:
    id: UUID
    name: str
    base_currency: str
    is_demo: bool
    created_at: datetime


@dataclass(frozen=True, slots=True)
class PortfolioTxRecord:
    id: UUID
    portfolio_id: UUID
    symbol: str
    asset_class: AssetClass
    side: Literal["BUY", "SELL"]
    quantity: Decimal
    price: Decimal
    currency: str
    fx_rate_to_base: Decimal
    fee: Decimal
    executed_at: datetime


@dataclass(frozen=True, slots=True)
class LatestPriceRecord:
    symbol: str
    price: Decimal
    time: datetime


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


class PortfolioRepo:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def get_demo_portfolio(self) -> PortfolioRecord | None:
        stmt = select(Portfolio).where(Portfolio.is_demo.is_(True)).limit(1)
        async with self._engine.connect() as conn:
            result = await conn.execute(stmt)
            row = result.first()

        if row is None:
            return None

        return PortfolioRecord(
            id=row.id,
            name=row.name,
            base_currency=row.base_currency,
            is_demo=bool(row.is_demo),
            created_at=_ensure_utc(row.created_at),
        )

    async def get_transactions(self, portfolio_id: UUID) -> list[PortfolioTxRecord]:
        stmt = (
            select(
                PortfolioTransaction.id,
                PortfolioTransaction.portfolio_id,
                PortfolioTransaction.symbol,
                Instrument.asset_class,
                PortfolioTransaction.side,
                PortfolioTransaction.quantity,
                PortfolioTransaction.price,
                PortfolioTransaction.currency,
                PortfolioTransaction.fx_rate_to_base,
                PortfolioTransaction.fee,
                PortfolioTransaction.executed_at,
            )
            .join(Instrument, Instrument.symbol == PortfolioTransaction.symbol)
            .where(PortfolioTransaction.portfolio_id == portfolio_id)
            .order_by(PortfolioTransaction.executed_at.asc(), PortfolioTransaction.id.asc())
        )
        async with self._engine.connect() as conn:
            result = await conn.execute(stmt)
            rows = result.all()

        return [
            PortfolioTxRecord(
                id=row.id,
                portfolio_id=row.portfolio_id,
                symbol=row.symbol,
                asset_class=cast(AssetClass, row.asset_class),
                side=cast(Literal["BUY", "SELL"], row.side),
                quantity=Decimal(row.quantity),
                price=Decimal(row.price),
                currency=row.currency,
                fx_rate_to_base=Decimal(row.fx_rate_to_base),
                fee=Decimal(row.fee),
                executed_at=_ensure_utc(row.executed_at),
            )
            for row in rows
        ]

    async def get_latest_prices(self, symbols: Sequence[str]) -> dict[str, LatestPriceRecord]:
        normalized = sorted({s.strip().upper() for s in symbols if s.strip()})
        if not normalized:
            return {}

        query = text(
            """
            SELECT DISTINCT ON (symbol)
                symbol,
                close AS price,
                time
            FROM (
                SELECT symbol, close, time, 1 AS src_prio
                FROM market_candles_1m
                WHERE symbol = ANY(:symbols)
                UNION ALL
                SELECT symbol, close, time, 2 AS src_prio
                FROM market_candles_1d
                WHERE symbol = ANY(:symbols)
            ) AS combined
            ORDER BY symbol ASC, time DESC, src_prio ASC
            """
        )

        async with self._engine.connect() as conn:
            result = await conn.execute(query, {"symbols": normalized})
            rows = result.all()

        return {
            row.symbol: LatestPriceRecord(
                symbol=row.symbol,
                price=Decimal(row.price),
                time=_ensure_utc(row.time),
            )
            for row in rows
        }

    async def get_daily_closes(
        self,
        symbols: Sequence[str],
        start_date: date,
        end_date: date,
    ) -> dict[str, dict[date, Decimal]]:
        normalized = sorted({s.strip().upper() for s in symbols if s.strip()})
        if not normalized or end_date < start_date:
            return {}

        lookback_start = datetime.combine(start_date - timedelta(days=14), time.min, tzinfo=UTC)
        end_exclusive = datetime.combine(end_date + timedelta(days=1), time.min, tzinfo=UTC)

        query = text(
            """
            SELECT
                COALESCE(c.symbol, d.symbol) AS symbol,
                COALESCE(c.time, d.time) AS time,
                CASE
                    WHEN c.time IS NOT NULL AND (d.time IS NULL OR NOT COALESCE(c.is_closed, FALSE))
                    THEN c.close
                    ELSE d.close
                END AS close
            FROM (
                SELECT symbol, time, close, is_closed
                FROM market_candles_1d
                WHERE symbol = ANY(:symbols)
                  AND time >= :start_ts
                  AND time < :end_ts
            ) AS d
            FULL OUTER JOIN (
                SELECT symbol, time, close, is_closed
                FROM cagg_market_candles_1d
                WHERE symbol = ANY(:symbols)
                  AND time >= :start_ts
                  AND time < :end_ts
            ) AS c
              ON d.symbol = c.symbol
             AND d.time = c.time
            ORDER BY COALESCE(c.symbol, d.symbol) ASC, COALESCE(c.time, d.time) ASC
            """
        )

        async with self._engine.connect() as conn:
            result = await conn.execute(
                query,
                {
                    "symbols": normalized,
                    "start_ts": lookback_start,
                    "end_ts": end_exclusive,
                },
            )
            rows = result.all()

        closes: dict[str, dict[date, Decimal]] = {sym: {} for sym in normalized}
        for row in rows:
            row_date = _ensure_utc(row.time).date()
            closes.setdefault(row.symbol, {})[row_date] = Decimal(row.close)
        return closes
