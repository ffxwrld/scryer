import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress

import structlog
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from scryer.api.health import router as health_router
from scryer.api.market import ScryerApiError
from scryer.api.market import router as market_router
from scryer.cache import create_redis_client
from scryer.config import Settings
from scryer.db import create_db_engine
from scryer.schemas.market import ErrorResponse
from scryer.services.market_repo import MarketRepo
from scryer.services.ws_hub import MarketWsHub
from scryer.workers.binance_kline import supervise_binance_worker

logger = structlog.get_logger(__name__)


def _error_response(status_code: int, error_code: str, meta: dict[str, object]) -> JSONResponse:
    payload = ErrorResponse(error_code=error_code, meta=meta)
    return JSONResponse(status_code=status_code, content=payload.model_dump(mode="json"))


def create_app(settings: Settings | None = None) -> FastAPI:
    app_settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        stop_event = asyncio.Event()
        db_engine = create_db_engine(app_settings.database_url)
        redis_client = create_redis_client(app_settings.redis_url)
        market_repo = MarketRepo(db_engine)
        ws_hub = MarketWsHub(redis_client=redis_client, settings=app_settings)

        app.state.settings = app_settings
        app.state.stop_event = stop_event
        app.state.db_engine = db_engine
        app.state.redis_client = redis_client
        app.state.market_repo = market_repo
        app.state.ws_hub = ws_hub

        await ws_hub.start(stop_event)

        worker_task: asyncio.Task[None] | None = None
        if app_settings.enable_market_workers:
            worker_task = asyncio.create_task(
                supervise_binance_worker(
                    settings=app_settings,
                    repo=market_repo,
                    redis_client=redis_client,
                    stop_event=stop_event,
                ),
                name="binance-kline-worker",
            )

        logger.info("scryer_backend_started", env=app_settings.app_env)
        try:
            yield
        finally:
            stop_event.set()
            if worker_task is not None:
                worker_task.cancel()
                with suppress(asyncio.CancelledError, Exception):
                    await worker_task
            await ws_hub.stop()
            await redis_client.aclose()
            await db_engine.dispose()
            logger.info("scryer_backend_stopped")

    app = FastAPI(
        title="Scryer API",
        version="0.1.0",
        lifespan=lifespan,
    )

    @app.exception_handler(ScryerApiError)
    async def handle_scryer_api_error(
        _request: Request,
        exc: ScryerApiError,
    ) -> JSONResponse:
        return _error_response(exc.status_code, exc.error_code, exc.meta)

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        _request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        errors = exc.errors()
        for err in errors:
            if "interval" in err.get("loc", ()):
                return _error_response(
                    422,
                    "ERR_INVALID_INTERVAL",
                    {"interval": str(err.get("input", ""))},
                )
        return _error_response(
            422,
            "ERR_VALIDATION_FAILED",
            {"fields": [list(err.get("loc", ())) for err in errors]},
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(
        _request: Request,
        exc: StarletteHTTPException,
    ) -> JSONResponse:
        return _error_response(
            exc.status_code,
            "ERR_HTTP_ERROR",
            {"status_code": exc.status_code},
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_exception(
        _request: Request,
        exc: Exception,
    ) -> JSONResponse:
        logger.exception("unhandled_exception", error=str(exc))
        return _error_response(500, "ERR_INTERNAL_SERVER_ERROR", {})

    app.add_middleware(
        CORSMiddleware,
        allow_origins=app_settings.cors_origin_list(),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(health_router)
    app.include_router(market_router)
    return app


app = create_app()
