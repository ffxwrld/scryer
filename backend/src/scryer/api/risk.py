from collections.abc import Callable, Sequence
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, File, Form, Query, Request, UploadFile

from scryer.api.market import ScryerApiError
from scryer.schemas.market import ErrorResponse
from scryer.schemas.portfolio import PortfolioSummaryResponse
from scryer.schemas.risk import (
    CsvBroker,
    CsvImportResponse,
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


@router.get(
    "/api/v1/portfolios",
    response_model=PortfolioListResponse,
    responses={500: {"model": ErrorResponse}},
)
async def list_portfolios(request: Request) -> PortfolioListResponse:
    repo: PortfolioRepo = request.app.state.portfolio_repo
    rows = await repo.list_portfolios()
    return PortfolioListResponse(
        portfolios=[
            PortfolioListItemDTO(
                id=str(row.id),
                name=row.name,
                base_currency=row.base_currency,
                is_demo=row.is_demo,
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
        413: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        500: {"model": ErrorResponse},
    },
)
async def import_portfolio_csv(
    request: Request,
    file: Annotated[UploadFile, File()],
    broker: Annotated[CsvBroker, Form()],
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


@router.get(
    "/api/v1/portfolio/{portfolio_id}/summary",
    response_model=PortfolioSummaryResponse,
    responses={
        404: {"model": ErrorResponse},
        500: {"model": ErrorResponse},
        503: {"model": ErrorResponse},
    },
)
async def get_portfolio_summary(
    portfolio_id: UUID,
    request: Request,
) -> PortfolioSummaryResponse:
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
        404: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        500: {"model": ErrorResponse},
        503: {"model": ErrorResponse},
    },
)
async def get_portfolio_risk(
    portfolio_id: UUID,
    request: Request,
    seed: Annotated[int | None, Query(ge=0, le=2**31 - 1)] = None,
) -> PortfolioRiskResponse:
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
) -> StressTestResponse:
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
) -> RebalanceResponse:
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
