from pydantic import BaseModel, ConfigDict

from scryer.schemas.market import PlainDecimal


class AdminOverviewResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    users_count: int
    active_users_count: int
    portfolios_count: int
    demo_portfolios_count: int
    private_portfolios_count: int
    llm_daily_date: str
    llm_daily_requests: int
    llm_daily_max_requests: int
    llm_daily_spend_usd: PlainDecimal
    llm_daily_budget_usd: PlainDecimal
    generated_at: int
