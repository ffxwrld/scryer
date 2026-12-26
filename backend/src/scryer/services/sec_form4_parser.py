import re
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation
from xml.etree.ElementTree import Element
from zoneinfo import ZoneInfo

import structlog
from defusedxml.ElementTree import fromstring as defused_fromstring

logger = structlog.get_logger(__name__)

_NY_TZ = ZoneInfo("America/New_York")
_CIK_PATTERN = re.compile(r"^[0-9]{10}$")
_PRICE_QUANT = Decimal("0.00000001")


@dataclass(frozen=True, slots=True)
class ParsedForm4Transaction:
    accession_number: str
    transaction_index: int
    symbol: str
    cik: str
    insider_name: str
    insider_title: str | None
    is_director: bool
    is_officer: bool
    is_amendment: bool
    is_derivative: bool
    transaction_code: str
    transaction_date: date
    filing_accepted_at: datetime
    shares: Decimal
    price_per_share: Decimal | None
    total_value_usd: Decimal | None
    footnote_text: str | None
    source_url: str


def _local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _find_child(parent: Element, local_name: str) -> Element | None:
    for child in parent:
        if _local_tag(child.tag) == local_name:
            return child
    return None


def _find_first(parent: Element, *path: str) -> Element | None:
    current: Element | None = parent
    for part in path:
        if current is None:
            return None
        current = _find_child(current, part)
    return current


def _find_text(parent: Element, *path: str) -> str | None:
    node = _find_first(parent, *path)
    if node is None:
        return None
    text = "".join(node.itertext()).strip()
    return text or None


def _parse_bool_flag(raw: str | None) -> bool:
    if raw is None:
        return False
    return raw.strip().lower() in ("1", "true", "yes", "y")


def _parse_decimal_str(raw: str | None) -> Decimal | None:
    if raw is None:
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    try:
        val = Decimal(cleaned)
    except InvalidOperation:
        return None
    if not val.is_finite():
        return None
    return val


def normalize_cik(raw_cik: str | None) -> str:
    if raw_cik is None:
        raise ValueError("Missing issuer CIK")
    cleaned = raw_cik.strip()
    if not cleaned or not cleaned.isdigit():
        raise ValueError(f"Invalid CIK: {raw_cik!r}")
    cik_int = int(cleaned)
    if cik_int < 0:
        raise ValueError(f"Invalid negative CIK: {raw_cik!r}")
    cik10 = str(cik_int).zfill(10)
    if not _CIK_PATTERN.fullmatch(cik10):
        raise ValueError(f"CIK exceeds 10 digits: {raw_cik!r}")
    return cik10


def normalize_sec_acceptance_datetime(value: datetime | str) -> datetime:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=_NY_TZ).astimezone(UTC)
        return value.astimezone(UTC)

    cleaned = value.strip()
    if not cleaned:
        raise ValueError("Empty acceptanceDateTime")

    if re.fullmatch(r"\d{14}", cleaned):
        naive = datetime.strptime(cleaned, "%Y%m%d%H%M%S")
        return naive.replace(tzinfo=_NY_TZ).astimezone(UTC)

    iso_candidate = f"{cleaned[:-1]}+00:00" if cleaned.endswith("Z") else cleaned
    parsed = datetime.fromisoformat(iso_candidate)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=_NY_TZ).astimezone(UTC)
    return parsed.astimezone(UTC)


def _extract_footnotes(root: Element) -> dict[str, str]:
    footnotes: dict[str, str] = {}
    for elem in root.iter():
        if _local_tag(elem.tag) == "footnote":
            fid = (elem.attrib.get("id") or "").strip()
            if fid:
                text = " ".join("".join(elem.itertext()).split())
                if text:
                    footnotes[fid] = text
    return footnotes


def _resolve_tx_footnotes(tx_elem: Element, footnotes: dict[str, str]) -> str | None:
    seen_ids: list[str] = []
    for elem in tx_elem.iter():
        if _local_tag(elem.tag) == "footnoteId":
            fid = (elem.attrib.get("id") or "").strip()
            if fid and fid not in seen_ids:
                seen_ids.append(fid)

    resolved = [footnotes[fid] for fid in seen_ids if fid in footnotes]
    if not resolved:
        return None
    return "; ".join(resolved)


def _extract_reporting_owner(root: Element) -> tuple[str, str | None, bool, bool]:
    owners = [elem for elem in root if _local_tag(elem.tag) == "reportingOwner"]
    if not owners:
        return "UNKNOWN", None, False, False

    insider_name: str | None = None
    insider_title: str | None = None
    is_director = False
    is_officer = False

    for owner in owners:
        name = _find_text(owner, "reportingOwnerId", "rptOwnerName")
        if insider_name is None and name is not None:
            insider_name = name

        rel = _find_child(owner, "reportingOwnerRelationship")
        if rel is not None:
            if _parse_bool_flag(_find_text(rel, "isDirector")):
                is_director = True
            if _parse_bool_flag(_find_text(rel, "isOfficer")):
                is_officer = True
            title = _find_text(rel, "officerTitle")
            if insider_title is None and title is not None:
                insider_title = title

    return insider_name or "UNKNOWN", insider_title, is_director, is_officer


def parse_form4_xml(
    xml_payload: bytes | str,
    *,
    accession_number: str,
    filing_accepted_at: datetime | str,
    source_url: str,
    fallback_symbol: str | None = None,
    fallback_cik: str | None = None,
) -> list[ParsedForm4Transaction]:
    root = defused_fromstring(
        xml_payload,
        forbid_dtd=True,
        forbid_entities=True,
        forbid_external=True,
    )

    doc_type = (_find_text(root, "documentType") or "4").strip().upper()
    is_amendment = doc_type.endswith("/A")

    raw_cik = _find_text(root, "issuer", "issuerCik") or fallback_cik
    cik = normalize_cik(raw_cik)

    raw_symbol = _find_text(root, "issuer", "issuerTradingSymbol") or fallback_symbol
    if raw_symbol is None or not raw_symbol.strip():
        raise ValueError("Missing issuerTradingSymbol in Form 4 XML")
    symbol = raw_symbol.strip().upper()

    accepted_utc = normalize_sec_acceptance_datetime(filing_accepted_at)
    insider_name, insider_title, is_director, is_officer = _extract_reporting_owner(root)
    footnotes = _extract_footnotes(root)

    parsed: list[ParsedForm4Transaction] = []
    tx_index = 0

    for elem in root.iter():
        tag = _local_tag(elem.tag)
        if tag not in ("nonDerivativeTransaction", "derivativeTransaction"):
            continue

        is_derivative = tag == "derivativeTransaction"
        tx_code_raw = _find_text(elem, "transactionCoding", "transactionCode")
        if not tx_code_raw:
            logger.warning(
                "sec_form4_missing_transaction_code_skipped",
                accession_number=accession_number,
                symbol=symbol,
            )
            continue
        tx_code = tx_code_raw.strip().upper()

        raw_tx_date = _find_text(elem, "transactionDate", "value")
        if not raw_tx_date:
            logger.warning(
                "sec_form4_missing_transaction_date_skipped",
                accession_number=accession_number,
                symbol=symbol,
            )
            continue
        try:
            tx_date = date.fromisoformat(raw_tx_date[:10])
        except ValueError:
            logger.warning(
                "sec_form4_invalid_transaction_date_skipped",
                accession_number=accession_number,
                symbol=symbol,
                raw_date=raw_tx_date,
            )
            continue

        raw_shares = _find_text(elem, "transactionAmounts", "transactionShares", "value")
        shares = _parse_decimal_str(raw_shares)
        if shares is None or shares <= Decimal("0"):
            logger.warning(
                "sec_form4_non_positive_shares_skipped",
                accession_number=accession_number,
                symbol=symbol,
                raw_shares=raw_shares,
            )
            continue

        raw_price = _find_text(elem, "transactionAmounts", "transactionPricePerShare", "value")
        parsed_price = _parse_decimal_str(raw_price)
        if parsed_price is not None and parsed_price >= Decimal("0"):
            price_per_share: Decimal | None = parsed_price
            total_value_usd: Decimal | None = (shares * parsed_price).quantize(
                _PRICE_QUANT,
                rounding=ROUND_HALF_EVEN,
            )
        else:
            price_per_share = None
            total_value_usd = None

        footnote_text = _resolve_tx_footnotes(elem, footnotes)

        parsed.append(
            ParsedForm4Transaction(
                accession_number=accession_number,
                transaction_index=tx_index,
                symbol=symbol,
                cik=cik,
                insider_name=insider_name,
                insider_title=insider_title,
                is_director=is_director,
                is_officer=is_officer,
                is_amendment=is_amendment,
                is_derivative=is_derivative,
                transaction_code=tx_code,
                transaction_date=tx_date,
                filing_accepted_at=accepted_utc,
                shares=shares,
                price_per_share=price_per_share,
                total_value_usd=total_value_usd,
                footnote_text=footnote_text,
                source_url=source_url,
            )
        )
        tx_index += 1

    return parsed
