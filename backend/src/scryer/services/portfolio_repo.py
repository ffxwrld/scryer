import secrets
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Literal, cast
from uuid import UUID

from sqlalchemy import delete, func, insert, or_, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncEngine

from scryer.models.market import Instrument
from scryer.models.portfolio import Portfolio, PortfolioTransaction
from scryer.schemas.market import AssetClass
from scryer.schemas.risk import CsvBroker, SourceBroker

_INSERT_BATCH_SIZE = 1000


@dataclass(frozen=True, slots=True)
class PortfolioRecord:
    id: UUID
    name: str
    base_currency: str
    is_demo: bool
    created_at: datetime
    source_broker: SourceBroker = "demo"
    target_weights: dict[str, str] | None = None
    owner_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class PortfolioListRow:
    id: UUID
    name: str
    base_currency: str
    is_demo: bool
    source_broker: SourceBroker
    transaction_count: int
    created_at: datetime
    owner_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class InstrumentUpsertRow:
    symbol: str
    base_currency: str
    quote_currency: str
    asset_class: AssetClass = "equity"
    source: str = "yahoo"
    is_active: bool = True


@dataclass(frozen=True, slots=True)
class ImportedTxRow:
    symbol: str
    side: Literal["BUY", "SELL"]
    quantity: Decimal
    price: Decimal
    currency: str
    fx_rate_to_base: Decimal
    fee: Decimal
    executed_at: datetime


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


def _make_uuidv7(dt: datetime, seq_idx: int) -> UUID:
    unix_ms = int(_ensure_utc(dt).timestamp() * 1000) & ((1 << 48) - 1)
    rand_a = (seq_idx >> 30) & 0xFFF
    rand_b = ((seq_idx & 0x3FFFFFFF) << 32) | secrets.randbits(32)
    uuid_int = (unix_ms << 80) | (0x7 << 76) | (rand_a << 64) | (0b10 << 62) | rand_b
    return UUID(int=uuid_int)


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
            source_broker=cast(SourceBroker, row.source_broker),
            target_weights=row.target_weights,
            owner_id=row.owner_id,
        )

    async def get_portfolio_by_id(self, portfolio_id: UUID) -> PortfolioRecord | None:
        stmt = select(Portfolio).where(Portfolio.id == portfolio_id).limit(1)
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
            source_broker=cast(SourceBroker, row.source_broker),
            target_weights=row.target_weights,
            owner_id=row.owner_id,
        )

    async def list_portfolios(self, owner_id: UUID | None = None) -> list[PortfolioListRow]:
        ownership_filter = (
            Portfolio.owner_id.is_(None)
            if owner_id is None
            else or_(Portfolio.owner_id.is_(None), Portfolio.owner_id == owner_id)
        )
        stmt = (
            select(
                Portfolio.id,
                Portfolio.name,
                Portfolio.base_currency,
                Portfolio.is_demo,
                Portfolio.source_broker,
                Portfolio.owner_id,
                Portfolio.created_at,
                func.count(PortfolioTransaction.id).label("transaction_count"),
            )
            .outerjoin(
                PortfolioTransaction,
                PortfolioTransaction.portfolio_id == Portfolio.id,
            )
            .where(ownership_filter)
            .group_by(Portfolio.id)
            .order_by(
                Portfolio.is_demo.desc(),
                Portfolio.created_at.desc(),
                Portfolio.id.asc(),
            )
        )
        async with self._engine.connect() as conn:
            result = await conn.execute(stmt)
            rows = result.all()

        return [
            PortfolioListRow(
                id=row.id,
                name=row.name,
                base_currency=row.base_currency,
                is_demo=bool(row.is_demo),
                source_broker=cast(SourceBroker, row.source_broker),
                transaction_count=int(row.transaction_count),
                created_at=_ensure_utc(row.created_at),
                owner_id=row.owner_id,
            )
            for row in rows
        ]

    async def list_existing_instrument_symbols(self, symbols: Sequence[str]) -> set[str]:
        normalized = sorted({s.strip().upper() for s in symbols if s.strip()})
        if not normalized:
            return set()

        stmt = select(Instrument.symbol).where(Instrument.symbol.in_(normalized))
        async with self._engine.connect() as conn:
            result = await conn.execute(stmt)
            rows = result.scalars().all()
        return {str(sym).strip().upper() for sym in rows}

    async def create_imported_portfolio(
        self,
        *,
        name: str,
        base_currency: str,
        source_broker: CsvBroker,
        new_instruments: Sequence[InstrumentUpsertRow],
        transactions: Sequence[ImportedTxRow],
        owner_id: UUID | None = None,
    ) -> PortfolioRecord:
        deduped_instruments: dict[str, dict[str, object]] = {}
        for inst in new_instruments:
            sym = inst.symbol.strip().upper()
            if not sym:
                continue
            deduped_instruments[sym] = {
                "symbol": sym,
                "asset_class": inst.asset_class,
                "base_currency": inst.base_currency.strip().upper(),
                "quote_currency": inst.quote_currency.strip().upper(),
                "source": inst.source,
                "is_active": inst.is_active,
            }

        async with self._engine.begin() as conn:
            if deduped_instruments:
                inst_values = list(deduped_instruments.values())
                for idx in range(0, len(inst_values), _INSERT_BATCH_SIZE):
                    chunk = inst_values[idx : idx + _INSERT_BATCH_SIZE]
                    inst_stmt = (
                        pg_insert(Instrument)
                        .values(chunk)
                        .on_conflict_do_nothing(index_elements=["symbol"])
                    )
                    await conn.execute(inst_stmt)

            portfolio_stmt = (
                insert(Portfolio)
                .values(
                    name=name,
                    base_currency=base_currency.strip().upper(),
                    is_demo=False,
                    owner_id=owner_id,
                    source_broker=source_broker,
                    target_weights=None,
                )
                .returning(
                    Portfolio.id,
                    Portfolio.name,
                    Portfolio.base_currency,
                    Portfolio.is_demo,
                    Portfolio.owner_id,
                    Portfolio.source_broker,
                    Portfolio.target_weights,
                    Portfolio.created_at,
                )
            )
            portfolio_row = (await conn.execute(portfolio_stmt)).one()

            if transactions:
                ordered_txs = sorted(
                    transactions,
                    key=lambda tx: _ensure_utc(tx.executed_at),
                )
                tx_values = [
                    {
                        "id": _make_uuidv7(tx.executed_at, idx),
                        "portfolio_id": portfolio_row.id,
                        "symbol": tx.symbol.strip().upper(),
                        "side": tx.side,
                        "quantity": tx.quantity,
                        "price": tx.price,
                        "currency": tx.currency.strip().upper(),
                        "fx_rate_to_base": tx.fx_rate_to_base,
                        "fee": tx.fee,
                        "executed_at": _ensure_utc(tx.executed_at),
                    }
                    for idx, tx in enumerate(ordered_txs)
                ]
                for idx in range(0, len(tx_values), _INSERT_BATCH_SIZE):
                    chunk = tx_values[idx : idx + _INSERT_BATCH_SIZE]
                    await conn.execute(insert(PortfolioTransaction).values(chunk))

        return PortfolioRecord(
            id=portfolio_row.id,
            name=portfolio_row.name,
            base_currency=portfolio_row.base_currency,
            is_demo=bool(portfolio_row.is_demo),
            created_at=_ensure_utc(portfolio_row.created_at),
            source_broker=cast(SourceBroker, portfolio_row.source_broker),
            target_weights=portfolio_row.target_weights,
            owner_id=portfolio_row.owner_id,
        )

    async def delete_portfolio(self, portfolio_id: UUID) -> bool:
        stmt = delete(Portfolio).where(Portfolio.id == portfolio_id)
        async with self._engine.begin() as conn:
            result = await conn.execute(stmt)
        return bool(result.rowcount and result.rowcount > 0)

    async def get_all_fx_rates(self, pairs: Sequence[str]) -> dict[str, list[tuple[date, Decimal]]]:
        normalized = sorted({p.strip().upper() for p in pairs if p.strip()})
        if not normalized:
            return {}

        query = text(
            """
            SELECT pair, time, rate
            FROM fx_rates
            WHERE pair = ANY(:pairs)
            ORDER BY pair ASC, time ASC
            """
        )
        async with self._engine.connect() as conn:
            result = await conn.execute(query, {"pairs": normalized})
            rows = result.all()

        by_pair_date: dict[str, dict[date, Decimal]] = {pair: {} for pair in normalized}
        for row in rows:
            row_date = _ensure_utc(row.time).date()
            by_pair_date.setdefault(row.pair, {})[row_date] = Decimal(row.rate)

        return {
            pair: sorted(date_map.items(), key=lambda item: item[0])
            for pair, date_map in by_pair_date.items()
        }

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
