from dataclasses import dataclass
from datetime import UTC, datetime

from scryer.config import Settings
from scryer.schemas.system_health import SystemStatus, WorkerHealthDTO

WORKER_NAMES: tuple[str, ...] = (
    "binance_ws",
    "equity_feed",
    "nbp_fx",
    "anomaly_engine",
    "alert_dispatcher",
    "sec_edgar",
)


def _normalize_utc(dt: datetime | None) -> datetime:
    if dt is None:
        return datetime.now(UTC)
    return dt.astimezone(UTC) if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


@dataclass
class _WorkerHealthState:
    threshold_seconds: float
    last_success_at: datetime | None = None
    last_error_at: datetime | None = None
    consecutive_errors: int = 0
    last_error_code: str | None = None


class WorkerHealthRegistry:
    def __init__(self, settings: Settings) -> None:
        self._entries: dict[str, _WorkerHealthState] = {
            "binance_ws": _WorkerHealthState(
                threshold_seconds=float(settings.feed_stale_threshold_seconds),
            ),
            "equity_feed": _WorkerHealthState(
                threshold_seconds=float(settings.equity_stale_threshold_hours) * 3600.0,
            ),
            "nbp_fx": _WorkerHealthState(
                threshold_seconds=float(settings.fx_stale_threshold_hours) * 3600.0,
            ),
            "anomaly_engine": _WorkerHealthState(
                threshold_seconds=max(60.0, float(settings.anomaly_poll_interval_seconds) * 3.0),
            ),
            "alert_dispatcher": _WorkerHealthState(
                threshold_seconds=60.0,
            ),
            "sec_edgar": _WorkerHealthState(
                threshold_seconds=max(7200.0, float(settings.sec_poll_interval_seconds) * 2.0),
            ),
        }

    def record_success(self, worker_name: str, at: datetime | None = None) -> None:
        if worker_name not in self._entries:
            raise KeyError(f"Unknown worker: {worker_name}")
        entry = self._entries[worker_name]
        entry.last_success_at = _normalize_utc(at)
        entry.consecutive_errors = 0
        entry.last_error_code = None

    def record_error(
        self,
        worker_name: str,
        error_code: str,
        at: datetime | None = None,
    ) -> None:
        if worker_name not in self._entries:
            raise KeyError(f"Unknown worker: {worker_name}")
        entry = self._entries[worker_name]
        entry.last_error_at = _normalize_utc(at)
        entry.consecutive_errors += 1
        entry.last_error_code = error_code

    def snapshot(self, now_utc: datetime | None = None) -> dict[str, WorkerHealthDTO]:
        now = _normalize_utc(now_utc)
        result: dict[str, WorkerHealthDTO] = {}

        for worker_name in WORKER_NAMES:
            entry = self._entries[worker_name]
            if entry.last_success_at is not None:
                staleness: float | None = max(
                    0.0,
                    round((now - entry.last_success_at).total_seconds(), 2),
                )
                last_success_unix: int | None = int(entry.last_success_at.timestamp())
            else:
                staleness = None
                last_success_unix = None

            if entry.consecutive_errors >= 3 and (
                entry.last_success_at is None
                or (staleness is not None and staleness > 2.0 * entry.threshold_seconds)
            ):
                worker_status: SystemStatus = "DOWN"
            elif (
                entry.last_success_at is not None
                and staleness is not None
                and staleness <= entry.threshold_seconds
                and entry.consecutive_errors == 0
            ):
                worker_status = "OK"
            else:
                worker_status = "DEGRADED"

            result[worker_name] = WorkerHealthDTO(
                status=worker_status,
                last_success_at=last_success_unix,
                feed_staleness_seconds=staleness,
                consecutive_errors=entry.consecutive_errors,
                last_error_code=entry.last_error_code,
            )

        return result
