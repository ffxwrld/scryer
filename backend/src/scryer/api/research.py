from typing import Annotated

from fastapi import APIRouter, Query, Request

from scryer.api.client_ip import extract_client_ip
from scryer.api.market import ScryerApiError
from scryer.config import Settings
from scryer.schemas.market import ErrorResponse
from scryer.schemas.research import (
    ResearchBriefRequest,
    ResearchBriefResponse,
    ResearchLang,
)
from scryer.services.evidence_builder import InstrumentNotFoundError
from scryer.services.research_service import (
    BriefGenerationInProgressError,
    BriefNotCachedError,
    ResearchRateLimitedError,
    ResearchService,
)

router = APIRouter(tags=["research"])


@router.get(
    "/api/v1/research/{symbol}/brief",
    response_model=ResearchBriefResponse,
    responses={
        404: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        500: {"model": ErrorResponse},
    },
)
async def get_research_brief(
    symbol: str,
    request: Request,
    lang: Annotated[ResearchLang, Query()] = "en",
) -> ResearchBriefResponse:
    service: ResearchService = request.app.state.research_service
    normalized_symbol = symbol.strip().upper()
    try:
        return await service.get_cached_brief(normalized_symbol, lang)
    except InstrumentNotFoundError as exc:
        raise ScryerApiError(
            status_code=404,
            error_code="ERR_INSTRUMENT_NOT_FOUND",
            meta={"symbol": exc.symbol},
        ) from exc
    except BriefNotCachedError as exc:
        raise ScryerApiError(
            status_code=404,
            error_code="ERR_BRIEF_NOT_CACHED",
            meta={"symbol": exc.symbol, "lang": exc.lang},
        ) from exc


@router.post(
    "/api/v1/research/{symbol}/brief",
    response_model=ResearchBriefResponse,
    responses={
        404: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        429: {"model": ErrorResponse},
        500: {"model": ErrorResponse},
    },
)
async def generate_research_brief(
    symbol: str,
    payload: ResearchBriefRequest,
    request: Request,
) -> ResearchBriefResponse:
    settings: Settings = request.app.state.settings
    service: ResearchService = request.app.state.research_service
    normalized_symbol = symbol.strip().upper()
    client_ip = extract_client_ip(request, settings.trust_proxy_headers)

    try:
        return await service.generate_brief(
            normalized_symbol,
            payload.lang,
            client_ip=client_ip,
            force_refresh=payload.force_refresh,
        )
    except InstrumentNotFoundError as exc:
        raise ScryerApiError(
            status_code=404,
            error_code="ERR_INSTRUMENT_NOT_FOUND",
            meta={"symbol": exc.symbol},
        ) from exc
    except ResearchRateLimitedError as exc:
        raise ScryerApiError(
            status_code=429,
            error_code="ERR_RESEARCH_RATE_LIMITED",
            meta={"retry_after_seconds": exc.retry_after_seconds},
        ) from exc
    except BriefGenerationInProgressError as exc:
        raise ScryerApiError(
            status_code=429,
            error_code="ERR_BRIEF_GENERATION_IN_PROGRESS",
            meta={"symbol": exc.symbol},
        ) from exc
