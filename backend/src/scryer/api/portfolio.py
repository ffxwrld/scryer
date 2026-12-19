from fastapi import APIRouter, Request

from scryer.api.market import ScryerApiError
from scryer.schemas.market import ErrorResponse
from scryer.schemas.portfolio import PortfolioSummaryResponse
from scryer.services.portfolio_engine import (
    FxRateUnavailableError,
    MarketDataUnavailableError,
    PortfolioEngine,
    PortfolioNotFoundError,
)

router = APIRouter(tags=["portfolio"])


@router.get(
    "/api/v1/portfolio/demo/summary",
    response_model=PortfolioSummaryResponse,
    responses={
        404: {"model": ErrorResponse},
        500: {"model": ErrorResponse},
        503: {"model": ErrorResponse},
    },
)
async def get_demo_portfolio_summary(request: Request) -> PortfolioSummaryResponse:
    engine: PortfolioEngine = request.app.state.portfolio_engine
    try:
        return await engine.evaluate_demo_portfolio()
    except PortfolioNotFoundError as exc:
        raise ScryerApiError(
            status_code=404,
            error_code="ERR_PORTFOLIO_NOT_FOUND",
            meta={"portfolio": "demo"},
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
