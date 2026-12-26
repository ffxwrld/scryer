from typing import Literal

from pydantic import BaseModel, ConfigDict

from scryer.schemas.market import AssetClass, PlainDecimal

SourceBroker = Literal["demo", "xtb", "ibkr"]
CsvBroker = Literal["xtb", "ibkr"]
StressScenario = Literal[
    "gfc_2008",
    "covid_2020",
    "rate_shock_2022",
    "fx_shock_usd_pln",
    "custom",
]


class PortfolioListItemDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    name: str
    base_currency: str
    is_demo: bool
    is_owned_by_current_user: bool = False
    source_broker: SourceBroker
    transaction_count: int
    created_at: int


class PortfolioListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    portfolios: list[PortfolioListItemDTO]


class PortfolioDeleteResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    deleted_portfolio_id: str


class CorrelationMatrixDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    symbols: list[str]
    matrix: list[list[PlainDecimal | None]]


class PortfolioRiskResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    portfolio_id: str
    base_currency: str
    benchmark_symbol: str = "SPY"
    as_of: int
    observation_days: int
    risk_free_rate_annual_pct: PlainDecimal
    sharpe_ratio: PlainDecimal | None = None
    sortino_ratio: PlainDecimal | None = None
    beta_vs_benchmark: PlainDecimal | None = None
    max_drawdown_pct: PlainDecimal | None = None
    annualized_volatility_pct: PlainDecimal | None = None
    historical_var_95_pct: PlainDecimal | None = None
    historical_var_95_base: PlainDecimal | None = None
    historical_var_99_pct: PlainDecimal | None = None
    historical_var_99_base: PlainDecimal | None = None
    monte_carlo_var_95_pct: PlainDecimal | None = None
    monte_carlo_var_95_base: PlainDecimal | None = None
    monte_carlo_var_99_pct: PlainDecimal | None = None
    monte_carlo_var_99_base: PlainDecimal | None = None
    monte_carlo_simulations: int
    monte_carlo_seed: int | None = None
    correlation_matrix: CorrelationMatrixDTO
    cache_hit: bool


class CustomShocksDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    equity_shock_pct: PlainDecimal
    crypto_shock_pct: PlainDecimal
    fx_usd_pln_shock_pct: PlainDecimal


class StressTestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scenario: StressScenario
    custom_shocks: CustomShocksDTO | None = None


class StressTestPositionDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    symbol: str
    asset_class: AssetClass
    currency: str
    applied_asset_shock_pct: PlainDecimal
    applied_fx_shock_pct: PlainDecimal
    current_value_base: PlainDecimal
    stressed_value_base: PlainDecimal
    asset_shock_impact_base: PlainDecimal
    fx_shock_impact_base: PlainDecimal
    total_impact_base: PlainDecimal
    total_impact_pct: PlainDecimal


class StressTestResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    portfolio_id: str
    base_currency: str
    scenario: StressScenario
    applied_shocks: CustomShocksDTO
    current_total_value_base: PlainDecimal
    stressed_total_value_base: PlainDecimal
    asset_shock_impact_base: PlainDecimal
    fx_shock_impact_base: PlainDecimal
    total_impact_base: PlainDecimal
    total_impact_pct: PlainDecimal
    positions: list[StressTestPositionDTO]


class RebalanceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    new_deposit_base: PlainDecimal
    target_weights: dict[str, PlainDecimal]


class RebalanceAllocationDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    symbol: str
    current_value_base: PlainDecimal
    current_weight_pct: PlainDecimal
    target_weight_pct: PlainDecimal
    buy_amount_base: PlainDecimal
    post_value_base: PlainDecimal
    post_weight_pct: PlainDecimal
    drift_before_pct: PlainDecimal
    drift_after_pct: PlainDecimal


class RebalanceResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    portfolio_id: str
    base_currency: str
    current_total_value_base: PlainDecimal
    new_deposit_base: PlainDecimal
    post_total_value_base: PlainDecimal
    allocated_total_base: PlainDecimal
    tax_events_count: Literal[0] = 0
    allocations: list[RebalanceAllocationDTO]


class CsvRowErrorDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    line_number: int
    field: str
    error_code: str


class CsvPreviewTxDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    line_number: int
    symbol: str
    side: Literal["BUY", "SELL"]
    quantity: PlainDecimal
    price: PlainDecimal
    currency: str
    fx_rate_to_base: PlainDecimal
    fee: PlainDecimal
    executed_at: int


class CsvImportResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dry_run: bool
    broker: CsvBroker
    portfolio_id: str | None
    portfolio_name: str
    total_rows: int
    valid_rows: int
    error_rows: int
    detected_symbols: list[str]
    new_instruments: list[str]
    warnings: list[str]
    errors: list[CsvRowErrorDTO]
    preview: list[CsvPreviewTxDTO]
