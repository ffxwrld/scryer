from datetime import UTC, datetime, timedelta
from decimal import Decimal

from fastapi import APIRouter, Request

from scryer.config import Settings
from scryer.domain.money import q8
from scryer.schemas.fx import FxLatestResponse, FxRateDTO
from scryer.schemas.market import ErrorResponse
from scryer.services.fx_repo import FxRepo

router = APIRouter(tags=["fx"])


def _hours_to_timedelta(hours: float) -> timedelta:
    seconds_dec = Decimal(str(hours)) * Decimal("3600")
    millis = int((seconds_dec * Decimal("1000")).to_integral_value())
    return timedelta(milliseconds=millis)


@router.get(
    "/api/v1/fx/latest",
    response_model=FxLatestResponse,
    responses={500: {"model": ErrorResponse}},
)
async def get_latest_fx_rates(request: Request) -> FxLatestResponse:
    fx_repo: FxRepo = request.app.state.fx_repo
    settings: Settings = request.app.state.settings

    tracked_pairs = [f"{curr}/PLN" for curr in settings.tracked_fx_currency_list()]
    records = await fx_repo.get_latest_fx_rates(tracked_pairs)

    now_utc = datetime.now(UTC)
    stale_delta = _hours_to_timedelta(settings.fx_stale_threshold_hours)

    rates = [
        FxRateDTO(
            pair=rec.pair,
            base_currency=rec.base_currency,
            quote_currency=rec.quote_currency,
            rate=q8(rec.rate),
            source=rec.source,
            timestamp=int(rec.time.timestamp()),
            is_stale=(now_utc - rec.time) > stale_delta,
        )
        for rec in records
    ]
    return FxLatestResponse(base_currency="PLN", rates=rates)
