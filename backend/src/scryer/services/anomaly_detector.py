from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Any

from scryer.domain.money import q8
from scryer.schemas.anomaly import AnomalySeverity, AnomalyType
from scryer.schemas.market import CandleDTO
from scryer.schemas.portfolio import PortfolioSummaryResponse

_ZERO = Decimal("0")
_QUANT_4 = Decimal("0.0001")
_Z_HIGH = Decimal("4.0")
_Z_CRITICAL = Decimal("5.0")


def _q4(value: Decimal) -> Decimal:
    return value.quantize(_QUANT_4, rounding=ROUND_HALF_EVEN)


def _normalize_utc_seconds(dt: datetime) -> datetime:
    dt_utc = dt.astimezone(UTC) if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
    return dt_utc.replace(microsecond=0)


@dataclass(frozen=True, slots=True)
class DetectedAnomaly:
    detected_at: datetime
    symbol: str
    anomaly_type: AnomalyType
    severity: AnomalySeverity
    z_score: Decimal | None
    metric_value: Decimal
    baseline_mean: Decimal | None
    baseline_std: Decimal | None
    metadata: dict[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(self, "detected_at", _normalize_utc_seconds(self.detected_at))
        object.__setattr__(self, "symbol", self.symbol.strip().upper())


def _sample_mean_std(
    samples: Sequence[Decimal],
    *,
    min_samples: int,
) -> tuple[Decimal, Decimal] | None:
    n = len(samples)
    if n < min_samples or n < 2:
        return None
    mean = sum(samples, _ZERO) / Decimal(n)
    variance = sum(((x - mean) ** 2 for x in samples), _ZERO) / Decimal(n - 1)
    std = variance.sqrt()
    if std <= _ZERO:
        return None
    return (mean, std)


def _map_zscore_severity(z_score: Decimal) -> AnomalySeverity:
    abs_z = abs(z_score)
    if abs_z >= _Z_CRITICAL:
        return "CRITICAL"
    if abs_z >= _Z_HIGH:
        return "HIGH"
    return "MEDIUM"


def detect_candle_anomalies(
    symbol: str,
    closed_candles: Sequence[CandleDTO],
    *,
    z_threshold: Decimal = Decimal("3.0"),
    window: int = 30,
    min_samples: int = 20,
) -> list[DetectedAnomaly]:
    norm_symbol = symbol.strip().upper()
    if not norm_symbol:
        return []

    candles = sorted((c for c in closed_candles if c.is_closed), key=lambda c: c.time)
    if len(candles) <= min_samples:
        return []

    idx = len(candles) - 1
    latest = candles[idx]
    detected_at = datetime.fromtimestamp(latest.time, tz=UTC).replace(microsecond=0)
    anomalies: list[DetectedAnomaly] = []

    # 1. VOLUME_SPIKE (one-sided positive spike, strictly excluding candidate candle)
    baseline_vols = [c.volume for c in candles[max(0, idx - window) : idx]]
    vol_stats = _sample_mean_std(baseline_vols, min_samples=min_samples)
    if vol_stats is not None:
        mean_v, std_v = vol_stats
        z_vol = (latest.volume - mean_v) / std_v
        if z_vol > z_threshold:
            anomalies.append(
                DetectedAnomaly(
                    detected_at=detected_at,
                    symbol=norm_symbol,
                    anomaly_type="VOLUME_SPIKE",
                    severity=_map_zscore_severity(z_vol),
                    z_score=_q4(z_vol),
                    metric_value=q8(latest.volume),
                    baseline_mean=q8(mean_v),
                    baseline_std=q8(std_v),
                    metadata={
                        "candle_time": latest.time,
                        "window": len(baseline_vols),
                    },
                )
            )

    # 2. PRICE_MOVE (two-sided return Z-score, strictly excluding candidate return)
    baseline_returns_all: list[Decimal] = []
    ret_t: Decimal | None = None
    for i in range(1, len(candles)):
        prev_c = candles[i - 1]
        curr_c = candles[i]
        if prev_c.close > _ZERO:
            ret = (curr_c.close - prev_c.close) / prev_c.close
            if i == idx:
                ret_t = ret
            else:
                baseline_returns_all.append(ret)

    if ret_t is not None:
        baseline_rets = baseline_returns_all[-window:]
        ret_stats = _sample_mean_std(baseline_rets, min_samples=min_samples)
        if ret_stats is not None:
            mean_r, std_r = ret_stats
            z_ret = (ret_t - mean_r) / std_r
            if abs(z_ret) > z_threshold:
                anomalies.append(
                    DetectedAnomaly(
                        detected_at=detected_at,
                        symbol=norm_symbol,
                        anomaly_type="PRICE_MOVE",
                        severity=_map_zscore_severity(z_ret),
                        z_score=_q4(z_ret),
                        metric_value=q8(ret_t),
                        baseline_mean=q8(mean_r),
                        baseline_std=q8(std_r),
                        metadata={
                            "candle_time": latest.time,
                            "window": len(baseline_rets),
                            "direction": "UP" if ret_t > _ZERO else "DOWN",
                        },
                    )
                )

    return anomalies


def detect_portfolio_anomalies(
    summary: PortfolioSummaryResponse,
    *,
    drawdown_threshold_pct: Decimal = Decimal("10.0"),
    concentration_threshold_pct: Decimal = Decimal("40.0"),
) -> list[DetectedAnomaly]:
    detected_at = datetime.fromtimestamp(summary.as_of, tz=UTC).replace(microsecond=0)
    anomalies: list[DetectedAnomaly] = []

    if summary.max_drawdown_pct is not None:
        dd_mag = abs(summary.max_drawdown_pct)
        if dd_mag >= drawdown_threshold_pct:
            if dd_mag >= drawdown_threshold_pct * Decimal("2"):
                dd_severity: AnomalySeverity = "CRITICAL"
            elif dd_mag >= drawdown_threshold_pct * Decimal("1.5"):
                dd_severity = "HIGH"
            else:
                dd_severity = "MEDIUM"

            anomalies.append(
                DetectedAnomaly(
                    detected_at=detected_at,
                    symbol="PORTFOLIO",
                    anomaly_type="PORTFOLIO_DRAWDOWN",
                    severity=dd_severity,
                    z_score=None,
                    metric_value=q8(dd_mag),
                    baseline_mean=None,
                    baseline_std=None,
                    metadata={
                        "portfolio_id": summary.portfolio_id,
                        "threshold_pct": format(drawdown_threshold_pct, "f"),
                        "raw_max_drawdown_pct": format(summary.max_drawdown_pct, "f"),
                    },
                )
            )

    for pos in summary.positions:
        if pos.weight_pct >= concentration_threshold_pct:
            if pos.weight_pct >= Decimal("75"):
                weight_severity: AnomalySeverity = "CRITICAL"
            elif pos.weight_pct >= Decimal("60"):
                weight_severity = "HIGH"
            else:
                weight_severity = "MEDIUM"

            anomalies.append(
                DetectedAnomaly(
                    detected_at=detected_at,
                    symbol=pos.symbol.strip().upper(),
                    anomaly_type="WEIGHT_DRIFT",
                    severity=weight_severity,
                    z_score=None,
                    metric_value=q8(pos.weight_pct),
                    baseline_mean=None,
                    baseline_std=None,
                    metadata={
                        "portfolio_id": summary.portfolio_id,
                        "threshold_pct": format(concentration_threshold_pct, "f"),
                    },
                )
            )

    return anomalies
