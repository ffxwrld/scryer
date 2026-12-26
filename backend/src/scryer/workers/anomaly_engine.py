import asyncio
import random
import time

import structlog
from redis.asyncio import Redis

from scryer.config import Settings
from scryer.services.anomaly_detector import (
    DetectedAnomaly,
    detect_candle_anomalies,
    detect_portfolio_anomalies,
)
from scryer.services.anomaly_repo import AnomalyRepo
from scryer.services.market_repo import MarketRepo
from scryer.services.portfolio_engine import (
    FxRateUnavailableError,
    MarketDataUnavailableError,
    PortfolioEngine,
    PortfolioNotFoundError,
)
from scryer.services.worker_health import WorkerHealthRegistry

logger = structlog.get_logger(__name__)

_STREAM_KEY = "stream:anomalies"
_PUBSUB_CHANNEL = "market:anomalies"
_COOLDOWN_PREFIX = "scryer:anomaly:cooldown"


class AnomalyEngineWorker:
    def __init__(
        self,
        settings: Settings,
        anomaly_repo: AnomalyRepo,
        market_repo: MarketRepo,
        portfolio_engine: PortfolioEngine,
        redis_client: Redis,
        worker_health: WorkerHealthRegistry | None = None,
    ) -> None:
        self._settings = settings
        self._anomaly_repo = anomaly_repo
        self._market_repo = market_repo
        self._portfolio_engine = portfolio_engine
        self._redis = redis_client
        self._worker_health = worker_health
        self._last_evaluated_candle_time: dict[str, int] = {}

    async def run_once(self) -> int:
        instruments = await self._market_repo.list_instruments(active_only=True)
        detected: list[DetectedAnomaly] = []

        now_unix = int(time.time())
        min_candle_time = now_unix - 2 * self._settings.anomaly_cooldown_seconds
        candle_limit = self._settings.anomaly_baseline_window + 5

        for inst in instruments:
            if inst.asset_class not in ("crypto", "equity"):
                continue
            sym = inst.symbol.strip().upper()
            if not sym:
                continue

            candles = await self._anomaly_repo.get_recent_closed_candles(
                sym,
                limit=candle_limit,
            )
            if not candles:
                continue

            latest_closed = candles[-1]
            last_seen = self._last_evaluated_candle_time.get(sym, -1)
            if latest_closed.time <= last_seen:
                continue

            if latest_closed.time < min_candle_time:
                self._last_evaluated_candle_time[sym] = latest_closed.time
                continue

            detected.extend(
                detect_candle_anomalies(
                    sym,
                    candles,
                    z_threshold=self._settings.anomaly_zscore_threshold,
                    window=self._settings.anomaly_baseline_window,
                    min_samples=self._settings.anomaly_min_samples,
                )
            )
            self._last_evaluated_candle_time[sym] = latest_closed.time

        try:
            summary = await self._portfolio_engine.evaluate_demo_portfolio()
        except (
            PortfolioNotFoundError,
            FxRateUnavailableError,
            MarketDataUnavailableError,
        ) as exc:
            logger.debug("anomaly_engine_portfolio_skipped", reason=type(exc).__name__)
        else:
            detected.extend(
                detect_portfolio_anomalies(
                    summary,
                    drawdown_threshold_pct=self._settings.portfolio_drawdown_alert_pct,
                    concentration_threshold_pct=self._settings.portfolio_concentration_alert_pct,
                )
            )

        emitted = 0
        for anomaly in detected:
            cooldown_key = f"{_COOLDOWN_PREFIX}:{anomaly.symbol}:{anomaly.anomaly_type}"
            acquired = await self._redis.set(
                cooldown_key,
                "1",
                nx=True,
                ex=self._settings.anomaly_cooldown_seconds,
            )
            if not acquired:
                continue

            dto = await self._anomaly_repo.insert_anomaly(
                anomaly,
                delivery_status="PENDING",
            )
            payload_json = dto.model_dump_json()
            await self._redis.xadd(
                _STREAM_KEY,
                {
                    "payload": payload_json,
                    "id": dto.id,
                    "detected_at": str(dto.detected_at),
                },
                maxlen=10_000,
                approximate=True,
            )
            await self._redis.publish(_PUBSUB_CHANNEL, payload_json)
            emitted += 1

        if self._worker_health is not None:
            self._worker_health.record_success("anomaly_engine")

        return emitted

    async def run_session(self, stop_event: asyncio.Event) -> None:
        while not stop_event.is_set():
            await self.run_once()
            try:
                await asyncio.wait_for(
                    stop_event.wait(),
                    timeout=self._settings.anomaly_poll_interval_seconds,
                )
                break
            except TimeoutError:
                pass


async def supervise_anomaly_worker(
    settings: Settings,
    anomaly_repo: AnomalyRepo,
    market_repo: MarketRepo,
    portfolio_engine: PortfolioEngine,
    redis_client: Redis,
    stop_event: asyncio.Event,
    worker_health: WorkerHealthRegistry | None = None,
) -> None:
    worker = AnomalyEngineWorker(
        settings=settings,
        anomaly_repo=anomaly_repo,
        market_repo=market_repo,
        portfolio_engine=portfolio_engine,
        redis_client=redis_client,
        worker_health=worker_health,
    )
    backoff = 1.0
    while not stop_event.is_set():
        session_started = time.monotonic()
        try:
            await worker.run_session(stop_event)
            backoff = 1.0
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            if worker_health is not None:
                worker_health.record_error("anomaly_engine", "ERR_ANOMALY_ENGINE_FAILED")
            if (time.monotonic() - session_started) >= 30.0:
                backoff = 1.0
            logger.warning(
                "anomaly_engine_retrying",
                error=str(exc),
                backoff_seconds=round(backoff, 2),
            )
            delay = min(backoff * random.uniform(0.8, 1.2), 60.0)
            backoff = min(backoff * 2.0, 60.0)
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=delay)
                break
            except TimeoutError:
                pass
