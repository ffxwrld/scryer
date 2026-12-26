from datetime import date

from pydantic import BaseModel, ConfigDict

from scryer.schemas.market import PlainDecimal


class SecForm4TransactionDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    accession_number: str
    transaction_index: int
    symbol: str
    cik: str
    insider_name: str
    insider_title: str | None = None
    is_director: bool
    is_officer: bool
    is_amendment: bool
    is_derivative: bool
    transaction_code: str
    transaction_date: date
    filing_accepted_at: int
    shares: PlainDecimal
    price_per_share: PlainDecimal | None = None
    total_value_usd: PlainDecimal | None = None
    footnote_text: str | None = None
    source_url: str


class SecForm4ListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    transactions: list[SecForm4TransactionDTO]


class SecClusterParticipantDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    insider_name: str
    insider_title: str | None = None
    total_shares: PlainDecimal
    total_value_usd: PlainDecimal
    transaction_date: date
    accession_number: str
    source_url: str


class SecInsiderClusterDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    symbol: str
    cik: str
    window_start: date
    window_end: date
    unique_insiders_count: int
    transaction_count: int
    total_value_usd: PlainDecimal
    latest_filing_accepted_at: int
    participants: list[SecClusterParticipantDTO]


class SecClusterListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    window_days: int
    min_insiders: int
    min_total_value_usd: PlainDecimal
    clusters: list[SecInsiderClusterDTO]
