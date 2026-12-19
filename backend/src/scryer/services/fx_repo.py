from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncEngine

from scryer.models.portfolio import FxRateModel

_UPSERT_BATCH_SIZE = 1000


@dataclass(frozen=True, slots=True)
class FxRateUpsertRow:
    time: datetime
    pair: str
    rate: Decimal
    source: str


@dataclass(frozen=True, slots=True)
class FxRateRecord:
    pair: str
    base_currency: str
    quote_currency: str
    rate: Decimal
    source: str
    time: datetime


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _split_pair(pair: str) -> tuple[str, str]:
    normalized = pair.strip().upper()
    if "/" not in normalized:
        return normalized, "PLN"
    base, quote = normalized.split("/", 1)
    return base.strip(), quote.strip()


class FxRepo:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def upsert_fx_rates(self, rows: Sequence[FxRateUpsertRow]) -> int:
        if not rows:
            return 0

        deduped: dict[tuple[str, datetime], dict[str, object]] = {}
        for row in rows:
            pair = row.pair.strip().upper()
            time_utc = _ensure_utc(row.time)
            deduped[(pair, time_utc)] = {
                "time": time_utc,
                "pair": pair,
                "rate": row.rate,
                "source": row.source.strip(),
            }

        unique_values = list(deduped.values())
        async with self._engine.begin() as conn:
            for idx in range(0, len(unique_values), _UPSERT_BATCH_SIZE):
                chunk = unique_values[idx : idx + _UPSERT_BATCH_SIZE]
                stmt = pg_insert(FxRateModel).values(chunk)
                upsert_stmt = stmt.on_conflict_do_update(
                    index_elements=["pair", "time"],
                    set_={
                        "rate": stmt.excluded.rate,
                        "source": stmt.excluded.source,
                    },
                )
                await conn.execute(upsert_stmt)

        return len(unique_values)

    async def get_latest_fx_rates(
        self,
        pairs: Sequence[str] | None = None,
    ) -> list[FxRateRecord]:
        normalized_pairs = [p.strip().upper() for p in pairs if p.strip()] if pairs else None
        if normalized_pairs is not None and not normalized_pairs:
            return []

        if normalized_pairs is None:
            query = text(
                """
                SELECT DISTINCT ON (pair)
                    pair,
                    rate,
                    source,
                    time
                FROM fx_rates
                ORDER BY pair ASC, time DESC
                """
            )
            params: dict[str, object] = {}
        else:
            query = text(
                """
                SELECT DISTINCT ON (pair)
                    pair,
                    rate,
                    source,
                    time
                FROM fx_rates
                WHERE pair = ANY(:pairs)
                ORDER BY pair ASC, time DESC
                """
            )
            params = {"pairs": normalized_pairs}

        async with self._engine.connect() as conn:
            result = await conn.execute(query, params)
            db_rows = result.all()

        records: list[FxRateRecord] = []
        for row in db_rows:
            base_curr, quote_curr = _split_pair(row.pair)
            records.append(
                FxRateRecord(
                    pair=row.pair,
                    base_currency=base_curr,
                    quote_currency=quote_curr,
                    rate=Decimal(row.rate),
                    source=row.source,
                    time=_ensure_utc(row.time),
                )
            )
        return records

    async def get_fx_history(
        self,
        pairs: Sequence[str],
        start_date: date,
        end_date: date,
    ) -> dict[str, dict[date, Decimal]]:
        normalized_pairs = sorted({p.strip().upper() for p in pairs if p.strip()})
        if not normalized_pairs or end_date < start_date:
            return {}

        lookback_start = datetime.combine(start_date - timedelta(days=14), time.min, tzinfo=UTC)
        end_exclusive = datetime.combine(end_date + timedelta(days=1), time.min, tzinfo=UTC)

        query = text(
            """
            SELECT pair, time, rate
            FROM fx_rates
            WHERE pair = ANY(:pairs)
              AND time >= :start_ts
              AND time < :end_ts
            ORDER BY pair ASC, time ASC
            """
        )

        async with self._engine.connect() as conn:
            result = await conn.execute(
                query,
                {
                    "pairs": normalized_pairs,
                    "start_ts": lookback_start,
                    "end_ts": end_exclusive,
                },
            )
            db_rows = result.all()

        history: dict[str, dict[date, Decimal]] = {pair: {} for pair in normalized_pairs}
        for row in db_rows:
            row_date = _ensure_utc(row.time).date()
            history.setdefault(row.pair, {})[row_date] = Decimal(row.rate)
        return history
