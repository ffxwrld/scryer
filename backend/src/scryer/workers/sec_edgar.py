import asyncio
import random
import re
import time
from dataclasses import dataclass
from typing import Any
from xml.etree.ElementTree import ParseError

import httpx
import structlog
from defusedxml import DefusedXmlException

from scryer.config import Settings
from scryer.services.market_repo import MarketRepo
from scryer.services.sec_form4_parser import (
    ParsedForm4Transaction,
    normalize_cik,
    normalize_sec_acceptance_datetime,
    parse_form4_xml,
)
from scryer.services.sec_rate_limiter import SecRateLimiter
from scryer.services.sec_repo import SecRepo
from scryer.services.worker_health import WorkerHealthRegistry

logger = structlog.get_logger(__name__)

_MAX_HTTP_RETRIES = 3
_PERIODIC_FORMS = frozenset({"10-K", "10-Q", "10-K/A", "10-Q/A"})
_ISO_DATE_PREFIX_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})")
_COMPACT_DATE_PREFIX_RE = re.compile(r"^(\d{4})(\d{2})(\d{2})")


@dataclass(frozen=True, slots=True)
class PeriodicFilingMeta:
    form: str
    accession_number: str
    filing_date: str | None
    report_date: str | None
    accepted_at: int | None
    primary_document: str
    description: str | None
    source_url: str


def _optional_str_at(values: object, idx: int) -> str | None:
    if isinstance(values, list) and idx < len(values):
        raw = values[idx]
        if isinstance(raw, str):
            cleaned = raw.strip()
            return cleaned or None
    return None


def _derive_filing_date(
    filing_date: str | None,
    acceptance_raw: str | None,
) -> str | None:
    if filing_date is not None:
        return filing_date
    if acceptance_raw is None:
        return None
    iso_match = _ISO_DATE_PREFIX_RE.match(acceptance_raw)
    if iso_match is not None:
        return iso_match.group(1)
    compact_match = _COMPACT_DATE_PREFIX_RE.match(acceptance_raw)
    if compact_match is not None:
        return f"{compact_match.group(1)}-{compact_match.group(2)}-{compact_match.group(3)}"
    return None


class SecConfigError(Exception):
    """Raised when SEC EDGAR configuration violates Fair Access rules."""


def validate_sec_user_agent(user_agent: str) -> str:
    if any(ch in user_agent for ch in ("\r", "\n", "\x00")):
        raise SecConfigError("ERR_SEC_USER_AGENT_INVALID")

    cleaned = user_agent.strip()
    tokens = cleaned.split()
    if len(tokens) < 2:
        raise SecConfigError("ERR_SEC_USER_AGENT_INVALID")

    has_contact = any(
        "@" in tok and not tok.startswith("@") and not tok.endswith("@") for tok in tokens[1:]
    )
    if not has_contact:
        raise SecConfigError("ERR_SEC_USER_AGENT_INVALID")
    return cleaned


def build_source_url(cik10: str, accession_number: str) -> str:
    accession_nodash = accession_number.replace("-", "")
    return (
        f"https://www.sec.gov/Archives/edgar/data/"
        f"{int(cik10)}/{accession_nodash}/{accession_number}-index.htm"
    )


def _parse_retry_after(raw_header: str | None) -> float | None:
    if raw_header is None:
        return None
    cleaned = raw_header.strip()
    if not cleaned:
        return None
    try:
        seconds = float(cleaned)
    except ValueError:
        return None
    if seconds <= 0:
        return 1.0
    return min(max(seconds, 1.0), 60.0)


async def _interruptible_sleep(seconds: float, stop_event: asyncio.Event | None) -> None:
    if stop_event is None:
        await asyncio.sleep(seconds)
        return
    if stop_event.is_set():
        raise asyncio.CancelledError
    try:
        await asyncio.wait_for(stop_event.wait(), timeout=seconds)
    except TimeoutError:
        return
    raise asyncio.CancelledError


class SecEdgarClient:
    def __init__(
        self,
        http_client: httpx.AsyncClient,
        settings: Settings,
        rate_limiter: SecRateLimiter,
    ) -> None:
        self._http = http_client
        self._settings = settings
        self._rate_limiter = rate_limiter
        self._user_agent = validate_sec_user_agent(settings.sec_user_agent)

    def _headers(self) -> dict[str, str]:
        return {
            "User-Agent": self._user_agent,
            "Accept-Encoding": "gzip, deflate",
        }

    async def _get_with_retry(
        self,
        url: str,
        stop_event: asyncio.Event | None = None,
    ) -> httpx.Response:
        for attempt in range(_MAX_HTTP_RETRIES + 1):
            await self._rate_limiter.acquire(stop_event)
            response = await self._http.get(url, headers=self._headers())
            if response.status_code in (429, 503) and attempt < _MAX_HTTP_RETRIES:
                retry_after = _parse_retry_after(response.headers.get("Retry-After"))
                if retry_after is not None:
                    delay = retry_after
                else:
                    delay = min((2**attempt) * random.uniform(0.8, 1.2), 60.0)
                logger.warning(
                    "sec_http_throttled_retrying",
                    url=url,
                    status_code=response.status_code,
                    attempt=attempt + 1,
                    retry_after_seconds=round(delay, 2),
                )
                await _interruptible_sleep(delay, stop_event)
                continue

            response.raise_for_status()
            return response

        raise httpx.HTTPError(f"Exhausted SEC retries for {url}")

    async def fetch_company_tickers(
        self,
        stop_event: asyncio.Event | None = None,
    ) -> dict[str, tuple[str, str | None]]:
        base = self._settings.sec_archives_base_url.rstrip("/")
        url = f"{base}/files/company_tickers.json"
        response = await self._get_with_retry(url, stop_event=stop_event)
        payload = response.json()
        if not isinstance(payload, dict):
            raise ValueError("Unexpected company_tickers.json payload")

        mapping: dict[str, tuple[str, str | None]] = {}
        for entry in payload.values():
            if not isinstance(entry, dict):
                continue
            raw_ticker = entry.get("ticker")
            raw_cik = entry.get("cik_str")
            if raw_ticker is None or raw_cik is None:
                continue
            ticker = str(raw_ticker).strip().upper()
            if not ticker:
                continue
            try:
                cik10 = normalize_cik(str(raw_cik))
            except ValueError:
                continue
            raw_title = entry.get("title")
            title = str(raw_title).strip() if raw_title is not None else None
            mapping[ticker] = (cik10, title or None)

        return mapping

    async def fetch_submissions(
        self,
        cik10: str,
        stop_event: asyncio.Event | None = None,
    ) -> dict[str, Any]:
        base = self._settings.sec_submissions_base_url.rstrip("/")
        url = f"{base}/submissions/CIK{cik10}.json"
        response = await self._get_with_retry(url, stop_event=stop_event)
        payload = response.json()
        if not isinstance(payload, dict):
            raise ValueError(f"Unexpected submissions JSON payload for CIK {cik10}")
        return payload

    async def fetch_form4_xml(
        self,
        cik10: str,
        accession_number: str,
        primary_document: str,
        stop_event: asyncio.Event | None = None,
    ) -> bytes:
        filename = primary_document.strip().rsplit("/", 1)[-1].strip()
        if not filename or filename in (".", ".."):
            raise ValueError(f"Empty primaryDocument for accession {accession_number}")
        accession_nodash = accession_number.replace("-", "")
        base = self._settings.sec_archives_base_url.rstrip("/")
        url = f"{base}/Archives/edgar/data/{int(cik10)}/{accession_nodash}/{filename}"
        response = await self._get_with_retry(url, stop_event=stop_event)
        return response.content

    async def fetch_recent_form4_transactions(
        self,
        symbol: str,
        cik10: str,
        *,
        max_filings: int = 10,
        stop_event: asyncio.Event | None = None,
    ) -> list[ParsedForm4Transaction]:
        submissions = await self.fetch_submissions(cik10, stop_event=stop_event)
        filings = submissions.get("filings")
        if not isinstance(filings, dict):
            return []
        recent = filings.get("recent")
        if not isinstance(recent, dict):
            return []

        forms = recent.get("form")
        accessions = recent.get("accessionNumber")
        primary_docs = recent.get("primaryDocument")
        accepted_dates = recent.get("acceptanceDateTime")
        filing_dates = recent.get("filingDate")

        if not (
            isinstance(forms, list)
            and isinstance(accessions, list)
            and isinstance(primary_docs, list)
        ):
            return []

        count = min(len(forms), len(accessions), len(primary_docs))
        transactions: list[ParsedForm4Transaction] = []
        filings_processed = 0

        for idx in range(count):
            if filings_processed >= max_filings:
                break
            if stop_event is not None and stop_event.is_set():
                raise asyncio.CancelledError

            raw_form = forms[idx]
            if not isinstance(raw_form, str):
                continue
            form_type = raw_form.strip().upper()
            if form_type not in ("4", "4/A"):
                continue

            raw_accession = accessions[idx]
            raw_primary_doc = primary_docs[idx]
            if not isinstance(raw_accession, str) or not isinstance(raw_primary_doc, str):
                continue
            accession_number = raw_accession.strip()
            primary_doc = raw_primary_doc.strip()
            if not accession_number or not primary_doc:
                continue

            accepted_raw: str | None = None
            if isinstance(accepted_dates, list) and idx < len(accepted_dates):
                cand = accepted_dates[idx]
                if isinstance(cand, str) and cand.strip():
                    accepted_raw = cand.strip()
            if (
                accepted_raw is None
                and isinstance(filing_dates, list)
                and idx < len(filing_dates)
                and isinstance(filing_dates[idx], str)
                and filing_dates[idx].strip()
            ):
                accepted_raw = f"{filing_dates[idx].strip()}T16:00:00"

            if accepted_raw is None:
                logger.warning(
                    "sec_form4_missing_acceptance_datetime_skipped",
                    symbol=symbol,
                    accession_number=accession_number,
                )
                continue

            filename = primary_doc.rsplit("/", 1)[-1].strip()
            if not filename or filename in (".", ".."):
                logger.warning(
                    "sec_form4_empty_primary_document_skipped",
                    symbol=symbol,
                    cik=cik10,
                    accession_number=accession_number,
                    primary_document=primary_doc,
                )
                continue

            filings_processed += 1
            source_url = build_source_url(cik10, accession_number)
            try:
                xml_bytes = await self.fetch_form4_xml(
                    cik10,
                    accession_number,
                    primary_doc,
                    stop_event=stop_event,
                )
                parsed = await asyncio.to_thread(
                    parse_form4_xml,
                    xml_bytes,
                    accession_number=accession_number,
                    filing_accepted_at=accepted_raw,
                    source_url=source_url,
                    fallback_symbol=symbol,
                    fallback_cik=cik10,
                )
            except (DefusedXmlException, ValueError, ParseError) as exc:
                logger.warning(
                    "sec_form4_xml_parse_skipped",
                    symbol=symbol,
                    cik=cik10,
                    accession_number=accession_number,
                    error=str(exc),
                )
                continue

            transactions.extend(parsed)

        return transactions

    async def fetch_recent_periodic_filings(
        self,
        cik10: str,
        *,
        limit: int = 3,
        stop_event: asyncio.Event | None = None,
    ) -> list[PeriodicFilingMeta]:
        if limit <= 0:
            return []

        normalized_cik10 = normalize_cik(cik10)
        submissions = await self.fetch_submissions(normalized_cik10, stop_event=stop_event)
        filings = submissions.get("filings")
        if not isinstance(filings, dict):
            return []
        recent = filings.get("recent")
        if not isinstance(recent, dict):
            return []

        forms = recent.get("form")
        accessions = recent.get("accessionNumber")
        if not (isinstance(forms, list) and isinstance(accessions, list)):
            return []

        primary_docs = recent.get("primaryDocument")
        filing_dates = recent.get("filingDate")
        report_dates = recent.get("reportDate")
        accepted_dates = recent.get("acceptanceDateTime")
        descriptions = recent.get("primaryDocDescription")

        count = min(len(forms), len(accessions))
        results: list[PeriodicFilingMeta] = []

        for idx in range(count):
            if len(results) >= limit:
                break
            if stop_event is not None and stop_event.is_set():
                raise asyncio.CancelledError

            raw_form = forms[idx]
            if not isinstance(raw_form, str):
                continue
            form_type = raw_form.strip().upper()
            if form_type not in _PERIODIC_FORMS:
                continue

            raw_accession = accessions[idx]
            if not isinstance(raw_accession, str):
                continue
            accession_number = raw_accession.strip()
            if not accession_number:
                continue

            raw_filing_date = _optional_str_at(filing_dates, idx)
            acceptance_raw = _optional_str_at(accepted_dates, idx)
            filing_date = _derive_filing_date(raw_filing_date, acceptance_raw)
            report_date = _optional_str_at(report_dates, idx)
            primary_doc = _optional_str_at(primary_docs, idx) or ""
            description = _optional_str_at(descriptions, idx)

            accepted_at: int | None = None
            accepted_candidate = acceptance_raw
            if accepted_candidate is None and filing_date is not None:
                accepted_candidate = f"{filing_date}T16:00:00"
            if accepted_candidate is not None:
                try:
                    accepted_dt = normalize_sec_acceptance_datetime(accepted_candidate)
                    accepted_at = int(accepted_dt.timestamp())
                except ValueError:
                    accepted_at = None

            results.append(
                PeriodicFilingMeta(
                    form=form_type,
                    accession_number=accession_number,
                    filing_date=filing_date,
                    report_date=report_date,
                    accepted_at=accepted_at,
                    primary_document=primary_doc,
                    description=description,
                    source_url=build_source_url(normalized_cik10, accession_number),
                )
            )

        return results


class SecEdgarWorker:
    def __init__(
        self,
        settings: Settings,
        sec_repo: SecRepo,
        market_repo: MarketRepo,
        rate_limiter: SecRateLimiter,
        worker_health: WorkerHealthRegistry | None = None,
        client: SecEdgarClient | None = None,
    ) -> None:
        self._settings = settings
        self._sec_repo = sec_repo
        self._market_repo = market_repo
        self._rate_limiter = rate_limiter
        self._worker_health = worker_health
        self._client = client
        self._checked_missing_symbols: set[str] = set()

    async def _load_tracked_equity_symbols(self) -> list[str]:
        symbols = list(self._settings.tracked_equity_symbol_list())
        instruments = await self._market_repo.list_instruments(active_only=True)
        for inst in instruments:
            if inst.asset_class == "equity":
                sym = inst.symbol.strip().upper()
                if sym:
                    symbols.append(sym)
        return list(dict.fromkeys(symbols))

    async def _resolve_missing_ciks(
        self,
        client: SecEdgarClient,
        tracked_symbols: list[str],
        cik_map: dict[str, str],
        stop_event: asyncio.Event | None,
    ) -> dict[str, str]:
        missing = [
            sym
            for sym in tracked_symbols
            if sym not in cik_map and sym not in self._checked_missing_symbols
        ]
        if not missing:
            return cik_map

        try:
            company_tickers = await client.fetch_company_tickers(stop_event=stop_event)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning(
                "sec_company_tickers_fetch_failed",
                missing_symbols=missing,
                error=str(exc),
            )
            return cik_map

        self._checked_missing_symbols.update(missing)
        new_entries: list[tuple[str, str, str | None]] = []
        updated_map = dict(cik_map)
        for sym in missing:
            match = company_tickers.get(sym)
            if match is None:
                continue
            cik10, title = match
            new_entries.append((sym, cik10, title))
            updated_map[sym] = cik10

        if new_entries:
            await self._sec_repo.upsert_cik_entries(new_entries)
            logger.info(
                "sec_cik_map_updated",
                added_symbols=[item[0] for item in new_entries],
            )
        return updated_map

    async def run_once(self, stop_event: asyncio.Event | None = None) -> int:
        tracked_symbols = await self._load_tracked_equity_symbols()
        cik_map = await self._sec_repo.get_cik_map()

        if self._client is not None:
            return await self._run_with_client(
                self._client,
                tracked_symbols,
                cik_map,
                stop_event,
            )

        async with httpx.AsyncClient(timeout=20.0) as http_client:
            client = SecEdgarClient(
                http_client=http_client,
                settings=self._settings,
                rate_limiter=self._rate_limiter,
            )
            return await self._run_with_client(
                client,
                tracked_symbols,
                cik_map,
                stop_event,
            )

    async def _run_with_client(
        self,
        client: SecEdgarClient,
        tracked_symbols: list[str],
        cik_map: dict[str, str],
        stop_event: asyncio.Event | None,
    ) -> int:
        cik_map = await self._resolve_missing_ciks(
            client,
            tracked_symbols,
            cik_map,
            stop_event,
        )
        targets = [(sym, cik_map[sym]) for sym in tracked_symbols if sym in cik_map]
        if not targets:
            if self._worker_health is not None:
                self._worker_health.record_success("sec_edgar")
            return 0

        total_upserted = 0
        success_count = 0
        for sym, cik10 in targets:
            if stop_event is not None and stop_event.is_set():
                break
            try:
                txs = await client.fetch_recent_form4_transactions(
                    sym,
                    cik10,
                    max_filings=self._settings.sec_max_filings_per_cik,
                    stop_event=stop_event,
                )
                if txs:
                    total_upserted += await self._sec_repo.upsert_form4_transactions(txs)
                success_count += 1
            except asyncio.CancelledError:
                raise
            except (httpx.HTTPError, ValueError) as exc:
                logger.warning(
                    "sec_cik_poll_failed",
                    symbol=sym,
                    cik=cik10,
                    error=str(exc),
                )

        if self._worker_health is not None and (stop_event is None or not stop_event.is_set()):
            if success_count > 0:
                self._worker_health.record_success("sec_edgar")
            else:
                self._worker_health.record_error("sec_edgar", "ERR_SEC_FETCH_FAILED")

        return total_upserted

    async def run_session(self, stop_event: asyncio.Event) -> None:
        while not stop_event.is_set():
            await self.run_once(stop_event=stop_event)
            try:
                await asyncio.wait_for(
                    stop_event.wait(),
                    timeout=self._settings.sec_poll_interval_seconds,
                )
                break
            except TimeoutError:
                pass


async def supervise_sec_edgar_worker(
    settings: Settings,
    sec_repo: SecRepo,
    market_repo: MarketRepo,
    rate_limiter: SecRateLimiter,
    stop_event: asyncio.Event,
    worker_health: WorkerHealthRegistry | None = None,
) -> None:
    worker = SecEdgarWorker(
        settings=settings,
        sec_repo=sec_repo,
        market_repo=market_repo,
        rate_limiter=rate_limiter,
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
        except SecConfigError as exc:
            if worker_health is not None:
                worker_health.record_error("sec_edgar", str(exc) or "ERR_SEC_USER_AGENT_INVALID")
            logger.error("sec_edgar_config_invalid", error=str(exc))
            try:
                await asyncio.wait_for(
                    stop_event.wait(),
                    timeout=settings.sec_poll_interval_seconds,
                )
                break
            except TimeoutError:
                pass
        except Exception as exc:
            if worker_health is not None:
                worker_health.record_error("sec_edgar", "ERR_SEC_WORKER_FAILED")
            if (time.monotonic() - session_started) >= 30.0:
                backoff = 1.0
            logger.warning(
                "sec_edgar_worker_retrying",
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
