from collections.abc import Callable, Sequence
from typing import Annotated
from uuid import UUID

import structlog
from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from redis.asyncio import Redis

from scryer.api.deps import AuthenticatedUser, get_current_user, get_optional_current_user
from scryer.api.market import ScryerApiError
from scryer.schemas.market import ErrorResponse
from scryer.schemas.portfolio import PortfolioSummaryResponse
from scryer.schemas.risk import (
    CsvBroker,
    CsvImportResponse,
    PortfolioDeleteResponse,
    PortfolioListItemDTO,
    PortfolioListResponse,
    PortfolioRiskResponse,
    RebalanceRequest,
    RebalanceResponse,
    StressTestRequest,
    StressTestResponse,
)
from scryer.services.csv_importer import CsvImporter, CsvImportError
from scryer.services.portfolio_engine import (
    FxRateUnavailableError,
    MarketDataUnavailableError,
    PortfolioEngine,
    PortfolioNotFoundError,
    RebalanceValidationError,
    StressTestValidationError,
    compute_tax_aware_rebalance,
    run_stress_test,
)
from scryer.services.portfolio_repo import PortfolioRepo
from scryer.services.risk_engine import RiskEngine

router = APIRouter(tags=["risk"])
logger = structlog.get_logger(__name__)


async def _ensure_portfolio_read_access(
    repo: PortfolioRepo,
    portfolio_id: UUID,
    current_user: AuthenticatedUser | None,
) -> None:
    portfolio = await repo.get_portfolio_by_id(portfolio_id)
    if portfolio is None:
        raise ScryerApiError(
            status_code=404,
            error_code="ERR_PORTFOLIO_NOT_FOUND",
            meta={"portfolio_id": str(portfolio_id)},
        )
    if portfolio.owner_id is not None and (
        current_user is None or portfolio.owner_id != current_user.id
    ):
        raise ScryerApiError(
            status_code=403,
            error_code="ERR_FORBIDDEN",
            meta={"portfolio_id": str(portfolio_id)},
        )


@router.get(
    "/api/v1/portfolios",
    response_model=PortfolioListResponse,
    responses={
        401: {"model": ErrorResponse},
        500: {"model": ErrorResponse},
    },
)
async def list_portfolios(
    request: Request,
    current_user: Annotated[AuthenticatedUser | None, Depends(get_optional_current_user)],
) -> PortfolioListResponse:
    repo: PortfolioRepo = request.app.state.portfolio_repo
    rows = await repo.list_portfolios(
        owner_id=current_user.id if current_user is not None else None,
    )
    return PortfolioListResponse(
        portfolios=[
            PortfolioListItemDTO(
                id=str(row.id),
                name=row.name,
                base_currency=row.base_currency,
                is_demo=row.is_demo,
                is_owned_by_current_user=bool(
                    current_user is not None and row.owner_id == current_user.id
                ),
                source_broker=row.source_broker,
                transaction_count=row.transaction_count,
                created_at=int(row.created_at.timestamp()),
            )
            for row in rows
        ]
    )


@router.post(
    "/api/v1/portfolio/import/csv",
    response_model=CsvImportResponse,
    responses={
        401: {"model": ErrorResponse},
        413: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        500: {"model": ErrorResponse},
    },
)
async def import_portfolio_csv(
    request: Request,
    file: Annotated[UploadFile, File()],
    broker: Annotated[CsvBroker, Form()],
    current_user: Annotated[AuthenticatedUser | None, Depends(get_optional_current_user)],
    portfolio_name: Annotated[str, Form()] = "",
    dry_run: Annotated[bool, Form()] = True,
) -> CsvImportResponse:
    importer: CsvImporter = request.app.state.csv_importer
    try:
        result = await importer.import_csv(
            file=file,
            broker=broker,
            portfolio_name=portfolio_name,
            dry_run=dry_run,
            owner_id=current_user.id if current_user is not None else None,
        )
    except CsvImportError as exc:
        raise ScryerApiError(
            status_code=exc.status_code,
            error_code=exc.error_code,
            meta=exc.meta,
        ) from exc

    if not result.dry_run and result.new_instruments:
        scheduler: Callable[[Sequence[str]], None] | None = getattr(
            request.app.state,
            "schedule_equity_backfill",
            None,
        )
        if scheduler is not None:
            scheduler(result.new_instruments)

    return result


@router.delete(
    "/api/v1/portfolio/{portfolio_id}",
    response_model=PortfolioDeleteResponse,
    responses={
        401: {"model": ErrorResponse},
        403: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        500: {"model": ErrorResponse},
    },
)
async def delete_portfolio(
    portfolio_id: UUID,
    request: Request,
    current_user: Annotated[AuthenticatedUser, Depends(get_current_user)],
) -> PortfolioDeleteResponse:
    repo: PortfolioRepo = request.app.state.portfolio_repo
    portfolio = await repo.get_portfolio_by_id(portfolio_id)
    if portfolio is None:
        raise ScryerApiError(
            status_code=404,
            error_code="ERR_PORTFOLIO_NOT_FOUND",
            meta={"portfolio_id": str(portfolio_id)},
        )
    if portfolio.is_demo:
        raise ScryerApiError(
            status_code=403,
            error_code="ERR_DEMO_PORTFOLIO_PROTECTED",
            meta={"portfolio_id": str(portfolio_id)},
        )
    if portfolio.owner_id is None or portfolio.owner_id != current_user.id:
        raise ScryerApiError(
            status_code=403,
            error_code="ERR_FORBIDDEN",
            meta={"portfolio_id": str(portfolio_id)},
        )

    deleted = await repo.delete_portfolio(portfolio_id)
    if not deleted:
        raise ScryerApiError(
            status_code=404,
            error_code="ERR_PORTFOLIO_NOT_FOUND",
            meta={"portfolio_id": str(portfolio_id)},
        )

    redis_client: Redis = request.app.state.redis_client
    try:
        keys_to_delete: list[str] = []
        async for key in redis_client.scan_iter(
            match=f"scryer:risk:{portfolio_id}:*",
            count=100,
        ):
            decoded_key = key.decode("utf-8") if isinstance(key, bytes) else str(key)
            keys_to_delete.append(decoded_key)
            if len(keys_to_delete) >= 100:
                await redis_client.delete(*keys_to_delete)
                keys_to_delete.clear()
        if keys_to_delete:
            await redis_client.delete(*keys_to_delete)
    except Exception as exc:
        logger.warning(
            "portfolio_risk_cache_invalidation_failed",
            portfolio_id=str(portfolio_id),
            error=str(exc),
        )

    return PortfolioDeleteResponse(deleted_portfolio_id=str(portfolio_id))


@router.get(
    "/api/v1/portfolio/{portfolio_id}/summary",
    response_model=PortfolioSummaryResponse,
    responses={
        401: {"model": ErrorResponse},
        403: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        500: {"model": ErrorResponse},
        503: {"model": ErrorResponse},
    },
)
async def get_portfolio_summary(
    portfolio_id: UUID,
    request: Request,
    current_user: Annotated[AuthenticatedUser | None, Depends(get_optional_current_user)],
) -> PortfolioSummaryResponse:
    repo: PortfolioRepo = request.app.state.portfolio_repo
    await _ensure_portfolio_read_access(repo, portfolio_id, current_user)
    engine: PortfolioEngine = request.app.state.portfolio_engine
    try:
        return await engine.evaluate_portfolio_by_id(portfolio_id)
    except PortfolioNotFoundError as exc:
        raise ScryerApiError(
            status_code=404,
            error_code="ERR_PORTFOLIO_NOT_FOUND",
            meta={"portfolio_id": str(portfolio_id)},
        ) from exc
    except FxRateUnavailableError as exc:
        raise ScryerApiError(
            status_code=503,
            error_code="ERR_FX_RATE_UNAVAILABLE",
            meta={"pair": exc.pair},
        ) from exc
    except MarketDataUnavailableError as exc:
        raise ScryerApiError(
            status_code=503,
            error_code="ERR_MARKET_DATA_UNAVAILABLE",
            meta={"symbols": exc.symbols},
        ) from exc


@router.get(
    "/api/v1/portfolio/{portfolio_id}/risk",
    response_model=PortfolioRiskResponse,
    responses={
        401: {"model": ErrorResponse},
        403: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        500: {"model": ErrorResponse},
        503: {"model": ErrorResponse},
    },
)
async def get_portfolio_risk(
    portfolio_id: UUID,
    request: Request,
    current_user: Annotated[AuthenticatedUser | None, Depends(get_optional_current_user)],
    seed: Annotated[int | None, Query(ge=0, le=2**31 - 1)] = None,
) -> PortfolioRiskResponse:
    repo: PortfolioRepo = request.app.state.portfolio_repo
    await _ensure_portfolio_read_access(repo, portfolio_id, current_user)
    risk_engine: RiskEngine = request.app.state.risk_engine
    try:
        return await risk_engine.compute_risk(portfolio_id, seed=seed)
    except PortfolioNotFoundError as exc:
        raise ScryerApiError(
            status_code=404,
            error_code="ERR_PORTFOLIO_NOT_FOUND",
            meta={"portfolio_id": str(portfolio_id)},
        ) from exc
    except FxRateUnavailableError as exc:
        raise ScryerApiError(
            status_code=503,
            error_code="ERR_FX_RATE_UNAVAILABLE",
            meta={"pair": exc.pair},
        ) from exc
    except MarketDataUnavailableError as exc:
        raise ScryerApiError(
            status_code=503,
            error_code="ERR_MARKET_DATA_UNAVAILABLE",
            meta={"symbols": exc.symbols},
        ) from exc


@router.post(
    "/api/v1/portfolio/{portfolio_id}/stress-test",
    response_model=StressTestResponse,
    responses={
        401: {"model": ErrorResponse},
        403: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        500: {"model": ErrorResponse},
        503: {"model": ErrorResponse},
    },
)
async def run_portfolio_stress_test(
    portfolio_id: UUID,
    body: StressTestRequest,
    request: Request,
    current_user: Annotated[AuthenticatedUser | None, Depends(get_optional_current_user)],
) -> StressTestResponse:
    repo: PortfolioRepo = request.app.state.portfolio_repo
    await _ensure_portfolio_read_access(repo, portfolio_id, current_user)
    engine: PortfolioEngine = request.app.state.portfolio_engine
    try:
        summary = await engine.evaluate_portfolio_by_id(portfolio_id)
        return run_stress_test(
            summary=summary,
            scenario=body.scenario,
            custom_shocks=body.custom_shocks,
        )
    except PortfolioNotFoundError as exc:
        raise ScryerApiError(
            status_code=404,
            error_code="ERR_PORTFOLIO_NOT_FOUND",
            meta={"portfolio_id": str(portfolio_id)},
        ) from exc
    except FxRateUnavailableError as exc:
        raise ScryerApiError(
            status_code=503,
            error_code="ERR_FX_RATE_UNAVAILABLE",
            meta={"pair": exc.pair},
        ) from exc
    except MarketDataUnavailableError as exc:
        raise ScryerApiError(
            status_code=503,
            error_code="ERR_MARKET_DATA_UNAVAILABLE",
            meta={"symbols": exc.symbols},
        ) from exc
    except StressTestValidationError as exc:
        raise ScryerApiError(
            status_code=422,
            error_code=exc.error_code,
            meta=exc.meta,
        ) from exc


@router.post(
    "/api/v1/portfolio/{portfolio_id}/rebalance",
    response_model=RebalanceResponse,
    responses={
        401: {"model": ErrorResponse},
        403: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        500: {"model": ErrorResponse},
        503: {"model": ErrorResponse},
    },
)
async def rebalance_portfolio(
    portfolio_id: UUID,
    body: RebalanceRequest,
    request: Request,
    current_user: Annotated[AuthenticatedUser | None, Depends(get_optional_current_user)],
) -> RebalanceResponse:
    repo: PortfolioRepo = request.app.state.portfolio_repo
    await _ensure_portfolio_read_access(repo, portfolio_id, current_user)
    engine: PortfolioEngine = request.app.state.portfolio_engine
    try:
        summary = await engine.evaluate_portfolio_by_id(portfolio_id)
        return compute_tax_aware_rebalance(
            summary=summary,
            new_deposit_base=body.new_deposit_base,
            target_weights=body.target_weights,
        )
    except PortfolioNotFoundError as exc:
        raise ScryerApiError(
            status_code=404,
            error_code="ERR_PORTFOLIO_NOT_FOUND",
            meta={"portfolio_id": str(portfolio_id)},
        ) from exc
    except FxRateUnavailableError as exc:
        raise ScryerApiError(
            status_code=503,
            error_code="ERR_FX_RATE_UNAVAILABLE",
            meta={"pair": exc.pair},
        ) from exc
    except MarketDataUnavailableError as exc:
        raise ScryerApiError(
            status_code=503,
            error_code="ERR_MARKET_DATA_UNAVAILABLE",
            meta={"symbols": exc.symbols},
        ) from exc
    except RebalanceValidationError as exc:
        raise ScryerApiError(
            status_code=422,
            error_code=exc.error_code,
            meta=exc.meta,
        ) from exc
