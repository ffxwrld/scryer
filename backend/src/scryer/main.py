import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from scryer.api.health import router as health_router
from scryer.cache import create_redis_client
from scryer.config import Settings
from scryer.db import create_db_engine

logger = structlog.get_logger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    app_settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        stop_event = asyncio.Event()
        db_engine = create_db_engine(app_settings.database_url)
        redis_client = create_redis_client(app_settings.redis_url)

        app.state.settings = app_settings
        app.state.stop_event = stop_event
        app.state.db_engine = db_engine
        app.state.redis_client = redis_client

        logger.info("scryer_backend_started", env=app_settings.app_env)
        try:
            yield
        finally:
            stop_event.set()
            await redis_client.aclose()
            await db_engine.dispose()
            logger.info("scryer_backend_stopped")

    app = FastAPI(
        title="Scryer API",
        version="0.1.0",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=app_settings.cors_origin_list(),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(health_router)
    return app


app = create_app()
