import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import DateTime, Numeric, String, Uuid, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from scryer.db import Base


class AnomalyEvent(Base):
    __tablename__ = "anomaly_events"

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    detected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    symbol: Mapped[str] = mapped_column(String, nullable=False)
    anomaly_type: Mapped[str] = mapped_column(String, nullable=False)
    severity: Mapped[str] = mapped_column(String, nullable=False)
    z_score: Mapped[Decimal | None] = mapped_column(Numeric(12, 4), nullable=True)
    metric_value: Mapped[Decimal] = mapped_column(Numeric(20, 8), nullable=False)
    baseline_mean: Mapped[Decimal | None] = mapped_column(Numeric(20, 8), nullable=True)
    baseline_std: Mapped[Decimal | None] = mapped_column(Numeric(20, 8), nullable=True)
    metadata_: Mapped[dict[str, Any]] = mapped_column(
        "metadata",
        JSONB,
        nullable=False,
        server_default=text("'{}'::jsonb"),
    )
    delivery_status: Mapped[str] = mapped_column(
        String,
        nullable=False,
        server_default=text("'PENDING'"),
    )
