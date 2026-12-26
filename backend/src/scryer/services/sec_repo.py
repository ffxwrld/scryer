from collections.abc import Sequence
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncEngine

from scryer.models.sec import SecCikMap, SecForm4Transaction
from scryer.schemas.sec import SecForm4TransactionDTO
from scryer.services.sec_form4_parser import ParsedForm4Transaction

_UPSERT_BATCH_SIZE = 500

_FORM4_COLUMNS = (
    SecForm4Transaction.id,
    SecForm4Transaction.accession_number,
    SecForm4Transaction.transaction_index,
    SecForm4Transaction.symbol,
    SecForm4Transaction.cik,
    SecForm4Transaction.insider_name,
    SecForm4Transaction.insider_title,
    SecForm4Transaction.is_director,
    SecForm4Transaction.is_officer,
    SecForm4Transaction.is_amendment,
    SecForm4Transaction.is_derivative,
    SecForm4Transaction.transaction_code,
    SecForm4Transaction.transaction_date,
    SecForm4Transaction.filing_accepted_at,
    SecForm4Transaction.shares,
    SecForm4Transaction.price_per_share,
    SecForm4Transaction.total_value_usd,
    SecForm4Transaction.footnote_text,
    SecForm4Transaction.source_url,
)


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _row_to_dto(row: Any) -> SecForm4TransactionDTO:
    accepted_dt = _ensure_utc(row.filing_accepted_at)
    return SecForm4TransactionDTO(
        id=str(row.id),
        accession_number=str(row.accession_number),
        transaction_index=int(row.transaction_index),
        symbol=str(row.symbol),
        cik=str(row.cik),
        insider_name=str(row.insider_name),
        insider_title=str(row.insider_title) if row.insider_title is not None else None,
        is_director=bool(row.is_director),
        is_officer=bool(row.is_officer),
        is_amendment=bool(row.is_amendment),
        is_derivative=bool(row.is_derivative),
        transaction_code=str(row.transaction_code),
        transaction_date=row.transaction_date,
        filing_accepted_at=int(accepted_dt.timestamp()),
        shares=Decimal(row.shares),
        price_per_share=Decimal(row.price_per_share) if row.price_per_share is not None else None,
        total_value_usd=Decimal(row.total_value_usd) if row.total_value_usd is not None else None,
        footnote_text=str(row.footnote_text) if row.footnote_text is not None else None,
        source_url=str(row.source_url),
    )


class SecRepo:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def get_cik_map(self) -> dict[str, str]:
        stmt = select(SecCikMap.symbol, SecCikMap.cik).order_by(SecCikMap.symbol.asc())
        async with self._engine.connect() as conn:
            result = await conn.execute(stmt)
            rows = result.all()
        return {str(row.symbol).strip().upper(): str(row.cik).strip() for row in rows}

    async def upsert_cik_entries(
        self,
        entries: Sequence[tuple[str, str, str | None]],
    ) -> int:
        if not entries:
            return 0

        deduped: dict[str, dict[str, object]] = {}
        for symbol, cik, entity_name in entries:
            norm_symbol = symbol.strip().upper()
            if not norm_symbol:
                continue
            deduped[norm_symbol] = {
                "symbol": norm_symbol,
                "cik": cik.strip(),
                "entity_name": entity_name.strip() if entity_name else None,
            }

        if not deduped:
            return 0

        values = list(deduped.values())
        async with self._engine.begin() as conn:
            for idx in range(0, len(values), _UPSERT_BATCH_SIZE):
                chunk = values[idx : idx + _UPSERT_BATCH_SIZE]
                stmt = pg_insert(SecCikMap).values(chunk)
                upsert_stmt = stmt.on_conflict_do_update(
                    index_elements=["symbol"],
                    set_={
                        "cik": stmt.excluded.cik,
                        "entity_name": stmt.excluded.entity_name,
                        "updated_at": text("NOW()"),
                    },
                )
                await conn.execute(upsert_stmt)

        return len(values)

    async def upsert_form4_transactions(
        self,
        rows: Sequence[ParsedForm4Transaction],
    ) -> int:
        if not rows:
            return 0

        deduped: dict[tuple[str, int], dict[str, object]] = {}
        for row in rows:
            key = (row.accession_number, row.transaction_index)
            deduped[key] = {
                "accession_number": row.accession_number,
                "transaction_index": row.transaction_index,
                "symbol": row.symbol.strip().upper(),
                "cik": row.cik,
                "insider_name": row.insider_name,
                "insider_title": row.insider_title,
                "is_director": row.is_director,
                "is_officer": row.is_officer,
                "is_amendment": row.is_amendment,
                "is_derivative": row.is_derivative,
                "transaction_code": row.transaction_code.strip().upper(),
                "transaction_date": row.transaction_date,
                "filing_accepted_at": _ensure_utc(row.filing_accepted_at),
                "shares": row.shares,
                "price_per_share": row.price_per_share,
                "total_value_usd": row.total_value_usd,
                "footnote_text": row.footnote_text,
                "source_url": row.source_url,
            }

        unique_values = list(deduped.values())
        async with self._engine.begin() as conn:
            for idx in range(0, len(unique_values), _UPSERT_BATCH_SIZE):
                chunk = unique_values[idx : idx + _UPSERT_BATCH_SIZE]
                stmt = pg_insert(SecForm4Transaction).values(chunk)
                upsert_stmt = stmt.on_conflict_do_update(
                    constraint="uq_sec_form4_accession_tx_idx",
                    set_={
                        "symbol": stmt.excluded.symbol,
                        "cik": stmt.excluded.cik,
                        "insider_name": stmt.excluded.insider_name,
                        "insider_title": stmt.excluded.insider_title,
                        "is_director": stmt.excluded.is_director,
                        "is_officer": stmt.excluded.is_officer,
                        "is_amendment": stmt.excluded.is_amendment,
                        "is_derivative": stmt.excluded.is_derivative,
                        "transaction_code": stmt.excluded.transaction_code,
                        "transaction_date": stmt.excluded.transaction_date,
                        "filing_accepted_at": stmt.excluded.filing_accepted_at,
                        "shares": stmt.excluded.shares,
                        "price_per_share": stmt.excluded.price_per_share,
                        "total_value_usd": stmt.excluded.total_value_usd,
                        "footnote_text": stmt.excluded.footnote_text,
                        "source_url": stmt.excluded.source_url,
                    },
                )
                await conn.execute(upsert_stmt)

        return len(unique_values)

    async def list_form4_transactions(
        self,
        *,
        symbol: str | None = None,
        code: str | None = None,
        limit: int = 50,
    ) -> list[SecForm4TransactionDTO]:
        stmt = select(*_FORM4_COLUMNS)
        if symbol is not None:
            norm_sym = symbol.strip().upper()
            if norm_sym:
                stmt = stmt.where(SecForm4Transaction.symbol == norm_sym)
        if code is not None:
            norm_code = code.strip().upper()
            if norm_code:
                stmt = stmt.where(SecForm4Transaction.transaction_code == norm_code)

        stmt = stmt.order_by(
            SecForm4Transaction.filing_accepted_at.desc(),
            SecForm4Transaction.transaction_date.desc(),
            SecForm4Transaction.transaction_index.asc(),
        ).limit(limit)

        async with self._engine.connect() as conn:
            result = await conn.execute(stmt)
            rows = result.all()

        return [_row_to_dto(row) for row in rows]

    async def list_open_market_buys_since(
        self,
        since_date: date,
        *,
        symbol: str | None = None,
    ) -> list[SecForm4TransactionDTO]:
        stmt = select(*_FORM4_COLUMNS).where(
            SecForm4Transaction.transaction_code == "P",
            SecForm4Transaction.is_derivative.is_(False),
            SecForm4Transaction.transaction_date >= since_date,
        )
        if symbol is not None:
            norm_sym = symbol.strip().upper()
            if norm_sym:
                stmt = stmt.where(SecForm4Transaction.symbol == norm_sym)

        stmt = stmt.order_by(
            SecForm4Transaction.transaction_date.asc(),
            SecForm4Transaction.filing_accepted_at.asc(),
            SecForm4Transaction.accession_number.asc(),
            SecForm4Transaction.transaction_index.asc(),
        )

        async with self._engine.connect() as conn:
            result = await conn.execute(stmt)
            rows = result.all()

        return [_row_to_dto(row) for row in rows]
