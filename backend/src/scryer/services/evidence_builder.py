import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import httpx
import structlog
from redis.asyncio import Redis

from scryer.config import Settings
from scryer.domain.money import q2
from scryer.schemas.research import EvidenceSourceDTO
from scryer.services.anomaly_repo import AnomalyRepo
from scryer.services.market_repo import MarketRepo
from scryer.services.portfolio_engine import compute_risk_metrics
from scryer.services.sec_cluster_detector import detect_insider_clusters
from scryer.services.sec_form4_parser import normalize_cik
from scryer.services.sec_rate_limiter import SecRateLimiter
from scryer.services.sec_repo import SecRepo
from scryer.workers.sec_edgar import PeriodicFilingMeta, SecConfigError, SecEdgarClient

logger = structlog.get_logger(__name__)

_ZERO = Decimal("0")
_HUNDRED = Decimal("100")
_SEC_FILINGS_CACHE_TTL_SECONDS = 21_600
_MARKET_CANDLE_LIMIT = 90
_ANOMALY_LIMIT = 5
_CLUSTER_LOOKBACK_DAYS = 90
_CLUSTER_LIMIT = 3
_FORM4_LIMIT = 8
_PERIODIC_FILING_LIMIT = 3


class InstrumentNotFoundError(Exception):
    """Raised when the requested symbol does not exist or is inactive."""

    def __init__(self, symbol: str) -> None:
        self.symbol = symbol
        super().__init__(f"Instrument {symbol} not found")


@dataclass(frozen=True, slots=True)
class EvidencePack:
    symbol: str
    sources: list[EvidenceSourceDTO]
    evidence_hash: str


def compute_evidence_hash(sources: list[EvidenceSourceDTO]) -> str:
    canonical = json.dumps(
        [source.model_dump(mode="json") for source in sources],
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def _format_price(value: Decimal) -> str:
    if abs(value) >= Decimal("1"):
        return format(q2(value), "f")
    normalized = value.normalize()
    return format(normalized, "f")


def _format_signed_pct(value: Decimal) -> str:
    quantized = q2(value)
    prefix = "+" if quantized > _ZERO else ""
    return f"{prefix}{format(quantized, 'f')}%"


def _sec_filings_cache_key(cik10: str) -> str:
    return f"scryer:sec:filings_meta:{cik10}"


class EvidencePackBuilder:
    def __init__(
        self,
        *,
        market_repo: MarketRepo,
        anomaly_repo: AnomalyRepo,
        sec_repo: SecRepo,
        redis_client: Redis,
        settings: Settings,
        sec_rate_limiter: SecRateLimiter | None = None,
        sec_client: SecEdgarClient | None = None,
    ) -> None:
        self._market_repo = market_repo
        self._anomaly_repo = anomaly_repo
        self._sec_repo = sec_repo
        self._redis = redis_client
        self._settings = settings
        self._sec_rate_limiter = sec_rate_limiter
        self._sec_client = sec_client

    async def _load_periodic_filings(self, symbol: str, cik10: str) -> list[PeriodicFilingMeta]:
        cache_key = _sec_filings_cache_key(cik10)
        try:
            cached_raw = await self._redis.get(cache_key)
        except Exception as exc:
            logger.warning(
                "sec_filings_cache_read_failed",
                symbol=symbol,
                cik=cik10,
                error=str(exc),
            )
            cached_raw = None

        if cached_raw is not None:
            try:
                parsed = json.loads(cached_raw)
                if isinstance(parsed, list):
                    return [
                        PeriodicFilingMeta(
                            form=str(item["form"]),
                            accession_number=str(item["accession_number"]),
                            filing_date=(
                                str(item["filing_date"])
                                if item.get("filing_date") is not None
                                else None
                            ),
                            report_date=(
                                str(item["report_date"])
                                if item.get("report_date") is not None
                                else None
                            ),
                            accepted_at=(
                                int(item["accepted_at"])
                                if item.get("accepted_at") is not None
                                else None
                            ),
                            primary_document=str(item.get("primary_document", "")),
                            description=(
                                str(item["description"])
                                if item.get("description") is not None
                                else None
                            ),
                            source_url=str(item["source_url"]),
                        )
                        for item in parsed
                        if isinstance(item, dict)
                    ]
            except (KeyError, TypeError, ValueError) as exc:
                logger.warning(
                    "sec_filings_cache_corrupt",
                    symbol=symbol,
                    cik=cik10,
                    error=str(exc),
                )

        if not self._settings.llm_fetch_sec_filings_meta:
            return []
        if self._sec_client is None and not self._settings.enable_market_workers:
            return []

        filings: list[PeriodicFilingMeta]
        try:
            if self._sec_client is not None:
                filings = await self._sec_client.fetch_recent_periodic_filings(
                    cik10,
                    limit=_PERIODIC_FILING_LIMIT,
                )
            else:
                rate_limiter = self._sec_rate_limiter or SecRateLimiter(
                    redis_client=self._redis,
                    max_requests_per_second=self._settings.sec_rate_limit_per_second,
                )
                async with httpx.AsyncClient(timeout=20.0) as http_client:
                    client = SecEdgarClient(
                        http_client=http_client,
                        settings=self._settings,
                        rate_limiter=rate_limiter,
                    )
                    filings = await client.fetch_recent_periodic_filings(
                        cik10,
                        limit=_PERIODIC_FILING_LIMIT,
                    )
        except (httpx.HTTPError, SecConfigError, ValueError) as exc:
            logger.warning(
                "sec_periodic_filings_fetch_failed",
                symbol=symbol,
                cik=cik10,
                error=str(exc),
            )
            return []

        try:
            payload = json.dumps([asdict(item) for item in filings], separators=(",", ":"))
            await self._redis.set(cache_key, payload, ex=_SEC_FILINGS_CACHE_TTL_SECONDS)
        except Exception as exc:
            logger.warning(
                "sec_filings_cache_write_failed",
                symbol=symbol,
                cik=cik10,
                error=str(exc),
            )

        return filings

    async def build(self, symbol: str) -> EvidencePack:
        norm_symbol = symbol.strip().upper()
        instrument = await self._market_repo.get_instrument(norm_symbol)
        if instrument is None:
            raise InstrumentNotFoundError(norm_symbol)

        draft_sources: list[EvidenceSourceDTO] = []

        # 1. Market metrics (1d candles, up to 90 bars)
        candles = await self._market_repo.get_candles(
            norm_symbol,
            interval="1d",
            limit=_MARKET_CANDLE_LIMIT,
        )
        if candles:
            last_candle = candles[-1]
            summary_parts = [
                f"Last close: {_format_price(last_candle.close)} {instrument.quote_currency}"
            ]
            if len(candles) >= 2:
                lookback_idx = min(31, len(candles))
                base_close = candles[-lookback_idx].close
                if base_close > _ZERO:
                    return_pct = ((last_candle.close - base_close) / base_close) * _HUNDRED
                    window_label = "30d" if len(candles) >= 31 else f"{len(candles) - 1}d"
                    summary_parts.append(f"{window_label} return: {_format_signed_pct(return_pct)}")

            max_drawdown_pct, annualized_vol_pct = compute_risk_metrics([c.close for c in candles])
            if max_drawdown_pct is not None:
                summary_parts.append(f"90d Max DD: {format(max_drawdown_pct, 'f')}%")
            if annualized_vol_pct is not None:
                summary_parts.append(f"Annualized Vol: {format(annualized_vol_pct, 'f')}%")

            draft_sources.append(
                EvidenceSourceDTO(
                    source_id="",
                    source_type="market_metrics",
                    title=f"{norm_symbol} 90d Market & Volatility Snapshot",
                    published_at=last_candle.time,
                    summary="; ".join(summary_parts),
                    accession_number=None,
                    source_url=None,
                )
            )

        # 2. Recent anomalies
        anomalies = await self._anomaly_repo.list_anomalies(
            symbol=norm_symbol,
            limit=_ANOMALY_LIMIT,
        )
        for anomaly in anomalies:
            z_part = (
                f"; Z-score: {format(q2(anomaly.z_score), 'f')}"
                if anomaly.z_score is not None
                else ""
            )
            draft_sources.append(
                EvidenceSourceDTO(
                    source_id="",
                    source_type="anomaly_event",
                    title=f"{anomaly.anomaly_type} ({anomaly.severity}) — {norm_symbol}",
                    published_at=anomaly.detected_at,
                    summary=(
                        f"Severity: {anomaly.severity}; "
                        f"Metric value: {format(q2(anomaly.metric_value), 'f')}"
                        f"{z_part}"
                    ),
                    accession_number=None,
                    source_url=None,
                )
            )

        # 3. SEC Form 4 insider clusters
        today_utc = datetime.now(UTC).date()
        since_date = today_utc - timedelta(
            days=_CLUSTER_LOOKBACK_DAYS + self._settings.sec_cluster_window_days
        )
        open_market_buys = await self._sec_repo.list_open_market_buys_since(
            since_date,
            symbol=norm_symbol,
        )
        clusters = detect_insider_clusters(
            open_market_buys,
            window_days=self._settings.sec_cluster_window_days,
            min_insiders=self._settings.sec_cluster_min_insiders,
            min_value_usd=self._settings.sec_cluster_min_value_usd,
            as_of_date=today_utc,
            lookback_days=_CLUSTER_LOOKBACK_DAYS,
        )
        for cluster in clusters[:_CLUSTER_LIMIT]:
            lead = cluster.participants[0] if cluster.participants else None
            draft_sources.append(
                EvidenceSourceDTO(
                    source_id="",
                    source_type="sec_cluster",
                    title=(
                        f"Insider Cluster Buy — {norm_symbol} "
                        f"({cluster.unique_insiders_count} insiders)"
                    ),
                    published_at=cluster.latest_filing_accepted_at,
                    summary=(
                        f"{cluster.unique_insiders_count} insiders executed "
                        f"{cluster.transaction_count} open-market purchases totaling "
                        f"{format(q2(cluster.total_value_usd), 'f')} USD "
                        f"({cluster.window_start.isoformat()} to {cluster.window_end.isoformat()})"
                    ),
                    accession_number=lead.accession_number if lead is not None else None,
                    source_url=lead.source_url if lead is not None else None,
                )
            )

        # 4. Recent SEC Form 4 transactions
        form4_txs = await self._sec_repo.list_form4_transactions(
            symbol=norm_symbol,
            limit=_FORM4_LIMIT,
        )
        for tx in form4_txs:
            role_part = f" [{tx.insider_title}]" if tx.insider_title else ""
            price_part = (
                f" @ {_format_price(tx.price_per_share)} USD"
                if tx.price_per_share is not None
                else ""
            )
            value_part = (
                f" ({format(q2(tx.total_value_usd), 'f')} USD)"
                if tx.total_value_usd is not None
                else ""
            )
            draft_sources.append(
                EvidenceSourceDTO(
                    source_id="",
                    source_type="sec_form4",
                    title=f"Form 4 ({tx.transaction_code}) — {tx.insider_name} ({norm_symbol})",
                    published_at=tx.filing_accepted_at,
                    summary=(
                        f"Code {tx.transaction_code}{role_part}, "
                        f"{format(tx.shares.normalize(), 'f')} shares"
                        f"{price_part}{value_part} on {tx.transaction_date.isoformat()}"
                    ),
                    accession_number=tx.accession_number,
                    source_url=tx.source_url,
                )
            )

        # 5. SEC periodic filings (10-K / 10-Q)
        cik_map = await self._sec_repo.get_cik_map()
        raw_cik = cik_map.get(norm_symbol)
        if raw_cik is not None:
            try:
                cik10 = normalize_cik(raw_cik)
            except ValueError:
                cik10 = None
            if cik10 is not None:
                filings = await self._load_periodic_filings(norm_symbol, cik10)
                for filing in filings[:_PERIODIC_FILING_LIMIT]:
                    meta_parts = [f"Form {filing.form}"]
                    if filing.filing_date is not None:
                        meta_parts.append(f"filed {filing.filing_date}")
                    if filing.report_date is not None:
                        meta_parts.append(f"period ending {filing.report_date}")
                    if filing.description is not None:
                        meta_parts.append(filing.description)
                    elif filing.primary_document:
                        meta_parts.append(filing.primary_document)

                    draft_sources.append(
                        EvidenceSourceDTO(
                            source_id="",
                            source_type="sec_filing",
                            title=f"SEC {filing.form} Filing — {norm_symbol}",
                            published_at=filing.accepted_at,
                            summary="; ".join(meta_parts),
                            accession_number=filing.accession_number,
                            source_url=filing.source_url,
                        )
                    )

        sources = [
            source.model_copy(update={"source_id": f"SRC-{idx}"})
            for idx, source in enumerate(draft_sources, start=1)
        ]
        evidence_hash = compute_evidence_hash(sources)
        return EvidencePack(
            symbol=norm_symbol,
            sources=sources,
            evidence_hash=evidence_hash,
        )
