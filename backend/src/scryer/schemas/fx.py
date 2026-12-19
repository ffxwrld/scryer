from pydantic import BaseModel, ConfigDict

from scryer.schemas.market import PlainDecimal


class FxRateDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pair: str
    base_currency: str
    quote_currency: str
    rate: PlainDecimal
    source: str
    timestamp: int
    is_stale: bool


class FxLatestResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base_currency: str = "PLN"
    rates: list[FxRateDTO]
