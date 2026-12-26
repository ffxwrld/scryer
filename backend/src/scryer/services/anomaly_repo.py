from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, cast
from uuid import UUID

from sqlalchemy import insert, select, text, update
from sqlalchemy.ext.asyncio import AsyncEngine

from scryer.models.anomaly import AnomalyEvent
from scryer.schemas.anomaly import (
    AnomalyEventDTO,
    AnomalySeverity,
    AnomalyType,
    DeliveryStatus,
)
from scryer.schemas.market import CandleDTO
from scryer.services.anomaly_detector import DetectedAnomaly


def _normalize_utc_seconds(dt: datetime) -> datetime:
    dt_utc = dt.astimezone(UTC) if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
    return dt_utc.replace(microsecond=0)


_ANOMALY_COLUMNS = (
    AnomalyEvent.id,
    AnomalyEvent.detected_at,
    AnomalyEvent.symbol,
    AnomalyEvent.anomaly_type,
    AnomalyEvent.severity,
    AnomalyEvent.z_score,
    AnomalyEvent.metric_value,
    AnomalyEvent.baseline_mean,
    AnomalyEvent.baseline_std,
    AnomalyEvent.metadata_,
    AnomalyEvent.delivery_status,
)


def _row_to_dto(row: Any) -> AnomalyEventDTO:
    detected_dt = _normalize_utc_seconds(row.detected_at)
    raw_meta = (
        row._mapping["metadata"]
        if hasattr(row, "_mapping") and "metadata" in row._mapping
        else getattr(row, "metadata_", None)
    )
    return AnomalyEventDTO(
        id=str(row.id),
        detected_at=int(detected_dt.timestamp()),
        symbol=str(row.symbol),
        anomaly_type=cast(AnomalyType, row.anomaly_type),
        severity=cast(AnomalySeverity, row.severity),
        z_score=Decimal(row.z_score) if row.z_score is not None else None,
        metric_value=Decimal(row.metric_value),
        baseline_mean=Decimal(row.baseline_mean) if row.baseline_mean is not None else None,
        baseline_std=Decimal(row.baseline_std) if row.baseline_std is not None else None,
        metadata=dict(raw_meta) if isinstance(raw_meta, dict) else {},
        delivery_status=cast(DeliveryStatus, row.delivery_status),
    )


class AnomalyRepo:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def insert_anomaly(
        self,
        anomaly: DetectedAnomaly,
        *,
        delivery_status: DeliveryStatus = "PENDING",
    ) -> AnomalyEventDTO:
        detected_dt = _normalize_utc_seconds(anomaly.detected_at)
        stmt = (
            insert(AnomalyEvent)
            .values(
                detected_at=detected_dt,
                symbol=anomaly.symbol.strip().upper(),
                anomaly_type=anomaly.anomaly_type,
                severity=anomaly.severity,
                z_score=anomaly.z_score,
                metric_value=anomaly.metric_value,
                baseline_mean=anomaly.baseline_mean,
                baseline_std=anomaly.baseline_std,
                metadata_=dict(anomaly.metadata),
                delivery_status=delivery_status,
            )
            .returning(*_ANOMALY_COLUMNS)
        )

        async with self._engine.begin() as conn:
            row = (await conn.execute(stmt)).one()

        return _row_to_dto(row)

    async def update_delivery_status(
        self,
        anomaly_id: UUID | str,
        detected_at: datetime | int,
        status: DeliveryStatus,
    ) -> bool:
        anomaly_uuid = anomaly_id if isinstance(anomaly_id, UUID) else UUID(str(anomaly_id))
        if isinstance(detected_at, int):
            detected_dt = datetime.fromtimestamp(detected_at, tz=UTC).replace(microsecond=0)
        else:
            detected_dt = _normalize_utc_seconds(detected_at)

        stmt = (
            update(AnomalyEvent)
            .where(
                AnomalyEvent.id == anomaly_uuid,
                AnomalyEvent.detected_at == detected_dt,
            )
            .values(delivery_status=status)
        )

        async with self._engine.begin() as conn:
            result = await conn.execute(stmt)

        return bool(result.rowcount and result.rowcount > 0)

    async def list_anomalies(
        self,
        *,
        symbol: str | None = None,
        severity: AnomalySeverity | None = None,
        limit: int = 50,
    ) -> list[AnomalyEventDTO]:
        stmt = select(*_ANOMALY_COLUMNS)
        if symbol is not None:
            normalized = symbol.strip().upper()
            if normalized:
                stmt = stmt.where(AnomalyEvent.symbol == normalized)
        if severity is not None:
            stmt = stmt.where(AnomalyEvent.severity == severity)

        stmt = stmt.order_by(
            AnomalyEvent.detected_at.desc(),
            AnomalyEvent.id.desc(),
        ).limit(limit)

        async with self._engine.connect() as conn:
            result = await conn.execute(stmt)
            rows = result.all()

        return [_row_to_dto(row) for row in rows]

    async def get_recent_closed_candles(
        self,
        symbol: str,
        limit: int = 60,
    ) -> list[CandleDTO]:
        normalized = symbol.strip().upper()
        if not normalized or limit <= 0:
            return []

        query = text(
            """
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
                FROM market_candles_1m
                WHERE symbol = :symbol
                  AND is_closed = TRUE
                ORDER BY time DESC
                LIMIT :limit
            ) AS recent_closed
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
