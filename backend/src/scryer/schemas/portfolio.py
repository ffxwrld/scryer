from pydantic import BaseModel, ConfigDict

from scryer.schemas.market import AssetClass, PlainDecimal


class PortfolioPositionDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    symbol: str
    asset_class: AssetClass
    currency: str
    quantity: PlainDecimal
    avg_entry_price: PlainDecimal
    current_price: PlainDecimal
    avg_entry_fx_rate: PlainDecimal
    current_fx_rate: PlainDecimal
    market_value_base: PlainDecimal
    cost_basis_base: PlainDecimal
    weight_pct: PlainDecimal
    asset_pnl_base: PlainDecimal
    fx_impact_base: PlainDecimal
    fees_base: PlainDecimal
    total_pnl_base: PlainDecimal
    total_pnl_pct: PlainDecimal
    price_is_stale: bool


class PortfolioSummaryResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    portfolio_id: str
    name: str
    base_currency: str
    as_of: int
    total_value_base: PlainDecimal
    total_cost_basis_base: PlainDecimal
    total_fees_base: PlainDecimal
    total_pnl_base: PlainDecimal
    total_pnl_pct: PlainDecimal
    asset_pnl_base: PlainDecimal
    fx_impact_base: PlainDecimal
    max_drawdown_pct: PlainDecimal | None = None
    annualized_volatility_pct: PlainDecimal | None = None
    has_stale_prices: bool
    positions: list[PortfolioPositionDTO]
