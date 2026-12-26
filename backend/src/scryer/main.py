import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime

import structlog
from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from scryer.api.admin import router as admin_router
from scryer.api.anomalies import router as anomalies_router
from scryer.api.auth import router as auth_router
from scryer.api.fx import router as fx_router
from scryer.api.health import router as health_router
from scryer.api.market import ScryerApiError
from scryer.api.market import router as market_router
from scryer.api.portfolio import router as portfolio_router
from scryer.api.research import router as research_router
from scryer.api.risk import router as risk_router
from scryer.api.sec import router as sec_router
from scryer.api.system import router as system_router
from scryer.cache import create_redis_client
from scryer.config import Settings
from scryer.db import create_db_engine
from scryer.schemas.market import ErrorResponse
from scryer.services.anomaly_repo import AnomalyRepo
from scryer.services.anomaly_ws_hub import AnomalyWsHub
from scryer.services.auth_repo import AuthRepo
from scryer.services.auth_service import AuthService
from scryer.services.csv_importer import CsvImporter
from scryer.services.evidence_builder import EvidencePackBuilder
from scryer.services.fx_repo import FxRepo
from scryer.services.llm_provider import OpenAICompatibleLlmProvider
from scryer.services.market_repo import MarketRepo
from scryer.services.portfolio_engine import PortfolioEngine
from scryer.services.portfolio_repo import PortfolioRepo
from scryer.services.research_service import ResearchService
from scryer.services.risk_engine import RiskEngine
from scryer.services.sec_rate_limiter import SecRateLimiter
from scryer.services.sec_repo import SecRepo
from scryer.services.worker_health import WorkerHealthRegistry
from scryer.services.ws_hub import MarketWsHub
from scryer.workers.alert_dispatcher import supervise_alert_dispatcher
from scryer.workers.anomaly_engine import supervise_anomaly_worker
from scryer.workers.binance_kline import supervise_binance_worker
from scryer.workers.equity_feed import EquityFeedWorker, supervise_equity_worker
from scryer.workers.nbp_fx import supervise_nbp_fx_worker
from scryer.workers.sec_edgar import supervise_sec_edgar_worker

logger = structlog.get_logger(__name__)


def _apply_auth_cache_headers(request: Request, response: Response) -> None:
    if request.url.path.startswith("/api/v1/auth"):
        response.headers["Cache-Control"] = "no-store"
        response.headers["Pragma"] = "no-cache"


def _error_response(
    request: Request,
    status_code: int,
    error_code: str,
    meta: dict[str, object],
    *,
    clear_auth_cookie: bool = False,
    settings: Settings | None = None,
) -> JSONResponse:
    payload = ErrorResponse(error_code=error_code, meta=meta)
    response = JSONResponse(status_code=status_code, content=payload.model_dump(mode="json"))
    if clear_auth_cookie and settings is not None:
        response.delete_cookie(
            key=settings.auth_cookie_name,
            path="/api/v1/auth",
            secure=settings.cookie_secure,
            httponly=True,
            samesite="lax",
        )
    _apply_auth_cache_headers(request, response)
    return response


def create_app(settings: Settings | None = None) -> FastAPI:
    app_settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        stop_event = asyncio.Event()
        db_engine = create_db_engine(app_settings.database_url)
        redis_client = create_redis_client(app_settings.redis_url)
        market_repo = MarketRepo(db_engine)
        fx_repo = FxRepo(db_engine)
        portfolio_repo = PortfolioRepo(db_engine)
        auth_repo = AuthRepo(db_engine)
        auth_service = AuthService(
            auth_repo=auth_repo,
            redis_client=redis_client,
            settings=app_settings,
        )
        anomaly_repo = AnomalyRepo(db_engine)
        sec_repo = SecRepo(db_engine)
        sec_rate_limiter = SecRateLimiter(
            redis_client=redis_client,
            max_requests_per_second=app_settings.sec_rate_limit_per_second,
        )
        portfolio_engine = PortfolioEngine(
            portfolio_repo=portfolio_repo,
            fx_repo=fx_repo,
            settings=app_settings,
        )
        risk_engine = RiskEngine(
            portfolio_repo=portfolio_repo,
            fx_repo=fx_repo,
            portfolio_engine=portfolio_engine,
            redis_client=redis_client,
            settings=app_settings,
        )
        csv_importer = CsvImporter(
            portfolio_repo=portfolio_repo,
            settings=app_settings,
        )
        evidence_builder = EvidencePackBuilder(
            market_repo=market_repo,
            anomaly_repo=anomaly_repo,
            sec_repo=sec_repo,
            redis_client=redis_client,
            settings=app_settings,
            sec_rate_limiter=sec_rate_limiter,
            sec_client=None,
        )
        llm_provider = OpenAICompatibleLlmProvider(settings=app_settings)
        research_service = ResearchService(
            market_repo=market_repo,
            evidence_builder=evidence_builder,
            llm_provider=llm_provider,
            redis_client=redis_client,
            settings=app_settings,
        )
        ws_hub = MarketWsHub(redis_client=redis_client, settings=app_settings)
        anomaly_ws_hub = AnomalyWsHub(redis_client=redis_client, settings=app_settings)
        worker_health = WorkerHealthRegistry(app_settings)
        started_at = datetime.now(UTC)
        equity_in_flight_backfills: set[str] = set()
        backfill_tasks: set[asyncio.Task[None]] = set()

        def schedule_equity_backfill(symbols: Sequence[str]) -> None:
            cleaned = list(dict.fromkeys(s.strip().upper() for s in symbols if s.strip()))
            if not cleaned or not app_settings.enable_market_workers or stop_event.is_set():
                return

            worker = EquityFeedWorker(
                settings=app_settings,
                repo=market_repo,
                redis_client=redis_client,
                worker_health=worker_health,
                in_flight_backfills=equity_in_flight_backfills,
            )
            task = asyncio.create_task(
                worker.backfill_symbols(cleaned, stop_event),
                name=f"equity-backfill-{','.join(cleaned[:3])}",
            )
            backfill_tasks.add(task)
            task.add_done_callback(backfill_tasks.discard)

        app.state.settings = app_settings
        app.state.stop_event = stop_event
        app.state.db_engine = db_engine
        app.state.redis_client = redis_client
        app.state.market_repo = market_repo
        app.state.fx_repo = fx_repo
        app.state.portfolio_repo = portfolio_repo
        app.state.auth_repo = auth_repo
        app.state.auth_service = auth_service
        app.state.anomaly_repo = anomaly_repo
        app.state.sec_repo = sec_repo
        app.state.sec_rate_limiter = sec_rate_limiter
        app.state.portfolio_engine = portfolio_engine
        app.state.risk_engine = risk_engine
        app.state.csv_importer = csv_importer
        app.state.evidence_builder = evidence_builder
        app.state.llm_provider = llm_provider
        app.state.research_service = research_service
        app.state.ws_hub = ws_hub
        app.state.anomaly_ws_hub = anomaly_ws_hub
        app.state.worker_health = worker_health
        app.state.started_at = started_at
        app.state.equity_in_flight_backfills = equity_in_flight_backfills
        app.state.backfill_tasks = backfill_tasks
        app.state.schedule_equity_backfill = schedule_equity_backfill

        await ws_hub.start(stop_event)
        await anomaly_ws_hub.start(stop_event)

        worker_tasks: list[asyncio.Task[None]] = []
        if app_settings.enable_market_workers:
            worker_tasks.extend(
                [
                    asyncio.create_task(
                        supervise_binance_worker(
                            settings=app_settings,
                            repo=market_repo,
                            redis_client=redis_client,
                            stop_event=stop_event,
                            worker_health=worker_health,
                        ),
                        name="binance-kline-worker",
                    ),
                    asyncio.create_task(
                        supervise_nbp_fx_worker(
                            settings=app_settings,
                            fx_repo=fx_repo,
                            stop_event=stop_event,
                            worker_health=worker_health,
                        ),
                        name="nbp-fx-worker",
                    ),
                    asyncio.create_task(
                        supervise_equity_worker(
                            settings=app_settings,
                            repo=market_repo,
                            redis_client=redis_client,
                            stop_event=stop_event,
                            worker_health=worker_health,
                            in_flight_backfills=equity_in_flight_backfills,
                        ),
                        name="equity-feed-worker",
                    ),
                    asyncio.create_task(
                        supervise_anomaly_worker(
                            settings=app_settings,
                            anomaly_repo=anomaly_repo,
                            market_repo=market_repo,
                            portfolio_engine=portfolio_engine,
                            redis_client=redis_client,
                            stop_event=stop_event,
                            worker_health=worker_health,
                        ),
                        name="anomaly-engine-worker",
                    ),
                    asyncio.create_task(
                        supervise_alert_dispatcher(
                            settings=app_settings,
                            anomaly_repo=anomaly_repo,
                            redis_client=redis_client,
                            stop_event=stop_event,
                            worker_health=worker_health,
                        ),
                        name="alert-dispatcher-worker",
                    ),
                    asyncio.create_task(
                        supervise_sec_edgar_worker(
                            settings=app_settings,
                            sec_repo=sec_repo,
                            market_repo=market_repo,
                            rate_limiter=sec_rate_limiter,
                            stop_event=stop_event,
                            worker_health=worker_health,
                        ),
                        name="sec-edgar-worker",
                    ),
                ]
            )

        logger.info("scryer_backend_started", env=app_settings.app_env)
        try:
            yield
        finally:
            stop_event.set()
            all_tasks = [*worker_tasks, *list(backfill_tasks)]
            for task in all_tasks:
                task.cancel()
            if all_tasks:
                with suppress(asyncio.CancelledError, Exception):
                    await asyncio.gather(*all_tasks, return_exceptions=True)
            await anomaly_ws_hub.stop()
            await ws_hub.stop()
            await llm_provider.aclose()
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
        request: Request,
        exc: ScryerApiError,
    ) -> JSONResponse:
        return _error_response(
            request,
            exc.status_code,
            exc.error_code,
            exc.meta,
            clear_auth_cookie=exc.clear_auth_cookie,
            settings=app_settings,
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        errors = exc.errors()
        for err in errors:
            if "interval" in err.get("loc", ()):
                return _error_response(
                    request,
                    422,
                    "ERR_INVALID_INTERVAL",
                    {"interval": str(err.get("input", ""))},
                )
        return _error_response(
            request,
            422,
            "ERR_VALIDATION_FAILED",
            {"fields": [list(err.get("loc", ())) for err in errors]},
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(
        request: Request,
        exc: StarletteHTTPException,
    ) -> JSONResponse:
        return _error_response(
            request,
            exc.status_code,
            "ERR_HTTP_ERROR",
            {"status_code": exc.status_code},
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_exception(
        request: Request,
        exc: Exception,
    ) -> JSONResponse:
        logger.exception("unhandled_exception", error=str(exc))
        return _error_response(request, 500, "ERR_INTERNAL_SERVER_ERROR", {})

    @app.middleware("http")
    async def auth_cache_control_middleware(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        response = await call_next(request)
        _apply_auth_cache_headers(request, response)
        return response

    app.add_middleware(
        CORSMiddleware,
        allow_origins=app_settings.cors_origin_list(),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(health_router)
    app.include_router(system_router)
    app.include_router(auth_router)
    app.include_router(admin_router)
    app.include_router(market_router)
    app.include_router(fx_router)
    app.include_router(portfolio_router)
    app.include_router(risk_router)
    app.include_router(anomalies_router)
    app.include_router(sec_router)
    app.include_router(research_router)
    return app


app = create_app()
