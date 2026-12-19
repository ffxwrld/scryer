from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer, WithJsonSchema

CandleInterval = Literal["1m", "5m", "15m", "1h", "1d"]
FeedStatus = Literal["LIVE", "STALE"]
AssetClass = Literal["crypto", "equity", "fx"]


def _serialize_plain_decimal(value: Decimal) -> str:
    return format(value, "f")


PlainDecimal = Annotated[
    Decimal,
    Field(allow_inf_nan=False),
    PlainSerializer(_serialize_plain_decimal, return_type=str, when_used="json"),
    WithJsonSchema({"type": "string", "pattern": r"^-?\d+(\.\d+)?$"}),
]


class CandleDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    time: int
    open: PlainDecimal
    high: PlainDecimal
    low: PlainDecimal
    close: PlainDecimal
    volume: PlainDecimal
    is_closed: bool


class MarketCandlesResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    symbol: str
    interval: CandleInterval
    candles: list[CandleDTO]


class InstrumentDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    symbol: str
    asset_class: AssetClass
    base_currency: str
    quote_currency: str
    source: str
    is_active: bool


class InstrumentsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    instruments: list[InstrumentDTO]


class WsCandleMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["candle"] = "candle"
    symbol: str
    interval: Literal["1m"] = "1m"
    status: FeedStatus
    server_time: int
    candle: CandleDTO


class WsHeartbeatMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["heartbeat"] = "heartbeat"
    symbol: str
    status: FeedStatus
    last_tick_time: int | None = None
    server_time: int


class ErrorResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    error_code: str
    meta: dict[str, Any] = Field(default_factory=dict)
