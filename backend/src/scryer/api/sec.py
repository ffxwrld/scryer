from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Query, Request

from scryer.config import Settings
from scryer.schemas.market import ErrorResponse
from scryer.schemas.sec import SecClusterListResponse, SecForm4ListResponse
from scryer.services.sec_cluster_detector import detect_insider_clusters
from scryer.services.sec_repo import SecRepo

router = APIRouter(tags=["sec"])


def _normalize_opt(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip().upper()
    return stripped or None


@router.get(
    "/api/v1/sec/form4",
    response_model=SecForm4ListResponse,
    responses={
        422: {"model": ErrorResponse},
        500: {"model": ErrorResponse},
    },
)
async def list_sec_form4_transactions(
    request: Request,
    symbol: Annotated[str | None, Query()] = None,
    code: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> SecForm4ListResponse:
    repo: SecRepo = request.app.state.sec_repo
    transactions = await repo.list_form4_transactions(
        symbol=_normalize_opt(symbol),
        code=_normalize_opt(code),
        limit=limit,
    )
    return SecForm4ListResponse(transactions=transactions)


@router.get(
    "/api/v1/sec/clusters",
    response_model=SecClusterListResponse,
    responses={
        422: {"model": ErrorResponse},
        500: {"model": ErrorResponse},
    },
)
async def list_sec_insider_clusters(
    request: Request,
    symbol: Annotated[str | None, Query()] = None,
    days: Annotated[int, Query(ge=1, le=365)] = 30,
) -> SecClusterListResponse:
    settings: Settings = request.app.state.settings
    repo: SecRepo = request.app.state.sec_repo
    norm_symbol = _normalize_opt(symbol)
    today_utc = datetime.now(UTC).date()
    since_date = today_utc - timedelta(days=days + settings.sec_cluster_window_days)

    buys = await repo.list_open_market_buys_since(
        since_date,
        symbol=norm_symbol,
    )
    clusters = detect_insider_clusters(
        buys,
        window_days=settings.sec_cluster_window_days,
        min_insiders=settings.sec_cluster_min_insiders,
        min_value_usd=settings.sec_cluster_min_value_usd,
        as_of_date=today_utc,
        lookback_days=days,
    )
    return SecClusterListResponse(
        window_days=settings.sec_cluster_window_days,
        min_insiders=settings.sec_cluster_min_insiders,
        min_total_value_usd=settings.sec_cluster_min_value_usd,
        clusters=clusters,
    )
