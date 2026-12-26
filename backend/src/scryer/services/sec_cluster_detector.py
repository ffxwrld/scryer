import re
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from scryer.schemas.sec import (
    SecClusterParticipantDTO,
    SecForm4TransactionDTO,
    SecInsiderClusterDTO,
)
from scryer.services.sec_form4_parser import ParsedForm4Transaction

_INSIDER_NORM_RE = re.compile(r"[^A-Z0-9]+")


def normalize_insider_identity(insider_name: str) -> str:
    return _INSIDER_NORM_RE.sub(" ", insider_name.upper()).strip()


def _accepted_unix_seconds(value: datetime | int) -> int:
    if isinstance(value, int):
        return value
    dt = value.astimezone(UTC) if value.tzinfo is not None else value.replace(tzinfo=UTC)
    return int(dt.timestamp())


@dataclass(frozen=True, slots=True)
class _EligibleBuy:
    symbol: str
    cik: str
    norm_insider: str
    insider_name: str
    insider_title: str | None
    transaction_date: date
    filing_accepted_at: int
    accession_number: str
    transaction_index: int
    shares: Decimal
    total_value_usd: Decimal
    source_url: str


@dataclass(frozen=True, slots=True)
class _CandidateWindow:
    start_idx: int
    end_idx: int
    window_start: date
    window_end: date
    unique_insiders_count: int
    total_value_usd: Decimal
    latest_filing_accepted_at: int
    cluster_dto: SecInsiderClusterDTO


def _build_cluster_dto(symbol: str, txs: Sequence[_EligibleBuy]) -> SecInsiderClusterDTO:
    by_insider: dict[str, list[_EligibleBuy]] = defaultdict(list)
    for tx in txs:
        by_insider[tx.norm_insider].append(tx)

    participants: list[SecClusterParticipantDTO] = []
    for insider_txs in by_insider.values():
        latest_tx = max(
            insider_txs,
            key=lambda item: (
                item.transaction_date,
                item.filing_accepted_at,
                item.accession_number,
                item.transaction_index,
            ),
        )
        # Prefer latest non-None insider_title if available
        title = latest_tx.insider_title
        if title is None:
            for candidate in reversed(insider_txs):
                if candidate.insider_title is not None:
                    title = candidate.insider_title
                    break

        total_shares = sum((t.shares for t in insider_txs), Decimal("0"))
        total_value = sum((t.total_value_usd for t in insider_txs), Decimal("0"))
        participants.append(
            SecClusterParticipantDTO(
                insider_name=latest_tx.insider_name,
                insider_title=title,
                total_shares=total_shares,
                total_value_usd=total_value,
                transaction_date=latest_tx.transaction_date,
                accession_number=latest_tx.accession_number,
                source_url=latest_tx.source_url,
            )
        )

    participants.sort(key=lambda p: (-p.total_value_usd, p.insider_name))
    cluster_total = sum((t.total_value_usd for t in txs), Decimal("0"))
    latest_accepted = max(t.filing_accepted_at for t in txs)

    return SecInsiderClusterDTO(
        symbol=symbol,
        cik=txs[-1].cik,
        window_start=txs[0].transaction_date,
        window_end=txs[-1].transaction_date,
        unique_insiders_count=len(participants),
        transaction_count=len(txs),
        total_value_usd=cluster_total,
        latest_filing_accepted_at=latest_accepted,
        participants=participants,
    )


def detect_insider_clusters(
    transactions: Sequence[SecForm4TransactionDTO | ParsedForm4Transaction],
    *,
    window_days: int = 14,
    min_insiders: int = 2,
    min_value_usd: Decimal = Decimal("50000"),
    as_of_date: date | None = None,
    lookback_days: int | None = None,
) -> list[SecInsiderClusterDTO]:
    grouped: dict[str, list[_EligibleBuy]] = defaultdict(list)

    for tx in transactions:
        if tx.transaction_code.strip().upper() != "P":
            continue
        if tx.is_derivative:
            continue
        if tx.total_value_usd is None or tx.total_value_usd <= Decimal("0"):
            continue

        symbol = tx.symbol.strip().upper()
        if not symbol:
            continue
        norm_insider = normalize_insider_identity(tx.insider_name)
        if not norm_insider:
            continue

        grouped[symbol].append(
            _EligibleBuy(
                symbol=symbol,
                cik=tx.cik,
                norm_insider=norm_insider,
                insider_name=tx.insider_name.strip(),
                insider_title=tx.insider_title.strip() if tx.insider_title else None,
                transaction_date=tx.transaction_date,
                filing_accepted_at=_accepted_unix_seconds(tx.filing_accepted_at),
                accession_number=tx.accession_number,
                transaction_index=tx.transaction_index,
                shares=tx.shares,
                total_value_usd=tx.total_value_usd,
                source_url=tx.source_url,
            )
        )

    effective_as_of = as_of_date or datetime.now(UTC).date()
    cutoff_date: date | None = (
        effective_as_of - timedelta(days=lookback_days) if lookback_days is not None else None
    )

    clusters: list[SecInsiderClusterDTO] = []

    for symbol, txs in grouped.items():
        txs.sort(
            key=lambda item: (
                item.transaction_date,
                item.filing_accepted_at,
                item.accession_number,
                item.transaction_index,
            )
        )
        n = len(txs)
        candidates: list[_CandidateWindow] = []

        seen_start_dates: set[date] = set()
        end_ptr = 0
        for start_idx in range(n):
            start_date = txs[start_idx].transaction_date
            if start_date in seen_start_dates:
                continue
            seen_start_dates.add(start_date)

            if end_ptr < start_idx:
                end_ptr = start_idx
            while (
                end_ptr + 1 < n
                and (txs[end_ptr + 1].transaction_date - start_date).days <= window_days
            ):
                end_ptr += 1

            window_txs = txs[start_idx : end_ptr + 1]
            unique_insiders = {t.norm_insider for t in window_txs}
            if len(unique_insiders) < min_insiders:
                continue

            total_val = sum((t.total_value_usd for t in window_txs), Decimal("0"))
            if total_val < min_value_usd:
                continue

            window_end = window_txs[-1].transaction_date
            if cutoff_date is not None and window_end < cutoff_date:
                continue

            dto = _build_cluster_dto(symbol, window_txs)
            candidates.append(
                _CandidateWindow(
                    start_idx=start_idx,
                    end_idx=end_ptr,
                    window_start=dto.window_start,
                    window_end=dto.window_end,
                    unique_insiders_count=dto.unique_insiders_count,
                    total_value_usd=dto.total_value_usd,
                    latest_filing_accepted_at=dto.latest_filing_accepted_at,
                    cluster_dto=dto,
                )
            )

        candidates.sort(
            key=lambda cand: (
                -cand.latest_filing_accepted_at,
                -cand.total_value_usd,
                -cand.unique_insiders_count,
                cand.window_start,
            )
        )

        selected: list[_CandidateWindow] = []
        for cand in candidates:
            overlaps = any(
                not (cand.end_idx < prev.start_idx or cand.start_idx > prev.end_idx)
                and not (cand.window_end < prev.window_start or cand.window_start > prev.window_end)
                for prev in selected
            )
            if not overlaps:
                selected.append(cand)
                clusters.append(cand.cluster_dto)

    clusters.sort(
        key=lambda c: (
            -c.latest_filing_accepted_at,
            -c.total_value_usd,
            c.symbol,
        )
    )
    return clusters
