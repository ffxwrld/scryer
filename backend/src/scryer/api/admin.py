from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from redis.asyncio import Redis

from scryer.api.deps import AuthenticatedUser, require_role
from scryer.config import Settings
from scryer.domain.money import q8
from scryer.schemas.admin import AdminOverviewResponse
from scryer.schemas.market import ErrorResponse
from scryer.services.auth_repo import AuthRepo

router = APIRouter(prefix="/api/v1/admin", tags=["admin"])


@router.get(
    "/overview",
    response_model=AdminOverviewResponse,
    responses={
        401: {"model": ErrorResponse},
        403: {"model": ErrorResponse},
        500: {"model": ErrorResponse},
    },
)
async def get_admin_overview(
    request: Request,
    _admin_user: Annotated[AuthenticatedUser, Depends(require_role("admin"))],
) -> AdminOverviewResponse:
    settings: Settings = request.app.state.settings
    auth_repo: AuthRepo = request.app.state.auth_repo
    redis_client: Redis = request.app.state.redis_client

    counts = await auth_repo.get_admin_counts()
    now_utc = datetime.now(UTC)
    today_str = now_utc.strftime("%Y-%m-%d")
    req_key = f"scryer:llm:daily:requests:{today_str}"
    spend_key = f"scryer:llm:daily:spend_usd:{today_str}"

    req_raw = await redis_client.get(req_key)
    spend_raw = await redis_client.get(spend_key)

    daily_requests = 0
    if req_raw is not None:
        try:
            daily_requests = int(req_raw)
        except ValueError:
            daily_requests = 0

    daily_spend = q8(Decimal("0"))
    if spend_raw is not None:
        try:
            parsed_spend = Decimal(str(spend_raw))
            if parsed_spend.is_finite():
                daily_spend = q8(parsed_spend)
        except (InvalidOperation, ValueError):
            daily_spend = q8(Decimal("0"))

    return AdminOverviewResponse(
        users_count=counts.users_count,
        active_users_count=counts.active_users_count,
        portfolios_count=counts.portfolios_count,
        demo_portfolios_count=counts.demo_portfolios_count,
        private_portfolios_count=counts.private_portfolios_count,
        llm_daily_date=today_str,
        llm_daily_requests=daily_requests,
        llm_daily_max_requests=settings.llm_daily_max_requests,
        llm_daily_spend_usd=daily_spend,
        llm_daily_budget_usd=q8(settings.llm_daily_budget_usd),
        generated_at=int(now_utc.timestamp()),
    )
