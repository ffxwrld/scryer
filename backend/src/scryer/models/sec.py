import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    CHAR,
    Boolean,
    Date,
    DateTime,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from scryer.db import Base


class SecCikMap(Base):
    __tablename__ = "sec_cik_map"

    symbol: Mapped[str] = mapped_column(String, primary_key=True)
    cik: Mapped[str] = mapped_column(CHAR(10), nullable=False)
    entity_name: Mapped[str | None] = mapped_column(String, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("NOW()"),
    )


class SecForm4Transaction(Base):
    __tablename__ = "sec_form4_transactions"
    __table_args__ = (
        UniqueConstraint(
            "accession_number",
            "transaction_index",
            name="uq_sec_form4_accession_tx_idx",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    accession_number: Mapped[str] = mapped_column(String, nullable=False)
    transaction_index: Mapped[int] = mapped_column(Integer, nullable=False)
    symbol: Mapped[str] = mapped_column(String, nullable=False)
    cik: Mapped[str] = mapped_column(CHAR(10), nullable=False)
    insider_name: Mapped[str] = mapped_column(String, nullable=False)
    insider_title: Mapped[str | None] = mapped_column(String, nullable=True)
    is_director: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=text("false"),
    )
    is_officer: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=text("false"),
    )
    is_amendment: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=text("false"),
    )
    is_derivative: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=text("false"),
    )
    transaction_code: Mapped[str] = mapped_column(String, nullable=False)
    transaction_date: Mapped[date] = mapped_column(Date, nullable=False)
    filing_accepted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    shares: Mapped[Decimal] = mapped_column(Numeric(20, 8), nullable=False)
    price_per_share: Mapped[Decimal | None] = mapped_column(Numeric(20, 8), nullable=True)
    total_value_usd: Mapped[Decimal | None] = mapped_column(Numeric(20, 8), nullable=True)
    footnote_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_url: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("NOW()"),
    )
