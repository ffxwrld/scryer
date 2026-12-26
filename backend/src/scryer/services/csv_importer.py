import asyncio
import csv
import io
import re
from bisect import bisect_right
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Literal
from uuid import UUID

from fastapi import UploadFile

from scryer.config import Settings
from scryer.domain.money import fx_pair_for, q8
from scryer.schemas.risk import (
    CsvBroker,
    CsvImportResponse,
    CsvPreviewTxDTO,
    CsvRowErrorDTO,
)
from scryer.services.portfolio_repo import (
    ImportedTxRow,
    InstrumentUpsertRow,
    PortfolioRepo,
)

_UPLOAD_CHUNK_BYTES = 65_536
_PREVIEW_LIMIT = 100
_BASE_CURRENCY = "PLN"

FORMULA_PREFIXES: tuple[str, ...] = ("=", "+", "-", "@", "\t", "\r")
NUMERIC_LITERAL_RE = re.compile(r"^[+-]?\d+(?:\.\d+)?$")
SYMBOL_RE = re.compile(r"^[A-Z0-9][A-Z0-9.\-]{0,19}$")

_BROKER_SUFFIXES: tuple[str, ...] = (".US", ".PL", ".UK", ".DE")

_XTB_ALIASES: dict[str, set[str]] = {
    "symbol": {"symbol", "instrument", "ticker"},
    "side": {"type", "typ", "side", "kierunek", "operacja"},
    "quantity": {"volume", "wolumen", "quantity", "ilosc", "ilość", "qty", "shares"},
    "price": {"open price", "cena otwarcia", "price", "cena", "open", "close price"},
    "executed_at": {
        "open time",
        "czas otwarcia",
        "time",
        "czas",
        "date",
        "data",
        "executed_at",
        "data zawarcia",
    },
    "currency": {"currency", "waluta"},
    "fee": {"commission", "prowizja", "fee", "opłata", "oplata"},
    "fx_rate": {"fx_rate", "fx_rate_to_base", "kurs fx", "kurs"},
}

_IBKR_ALIASES: dict[str, set[str]] = {
    "symbol": {"symbol", "ticker", "underlying symbol", "underlyingsymbol"},
    "side": {"buy/sell", "side", "action", "type"},
    "quantity": {"quantity", "qty", "shares"},
    "price": {"t. price", "tradeprice", "price", "t.price"},
    "currency": {"currency", "currencyprimary", "currency primary"},
    "executed_at": {
        "date/time",
        "datetime",
        "tradedate",
        "trade date",
        "executed_at",
        "date",
    },
    "fee": {"comm/fee", "ibcommission", "commission", "fee"},
    "fx_rate": {"fxratetobase", "fx_rate_to_base", "fx_rate", "fx rate"},
}

_XTB_BUY_SIDE = {
    "buy",
    "kupno",
    "kup",
    "purchase",
    "open buy",
    "buy limit",
    "stock purchase",
}
_XTB_SELL_SIDE = {
    "sell",
    "sprzedaż",
    "sprzedaz",
    "sprzedaj",
    "sale",
    "close sell",
    "sell limit",
    "stock sale",
}
_IBKR_BUY_SIDE = {"buy", "bot"}
_IBKR_SELL_SIDE = {"sell", "sld"}

_DATE_FORMATS: tuple[str, ...] = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d, %H:%M:%S",
    "%Y%m%d;%H%M%S",
    "%d.%m.%Y %H:%M:%S",
    "%d.%m.%Y",
    "%Y-%m-%d",
)


class CsvImportError(Exception):
    """Domain error raised during CSV validation or import."""

    def __init__(
        self,
        status_code: int,
        error_code: str,
        meta: dict[str, Any] | None = None,
    ) -> None:
        self.status_code = status_code
        self.error_code = error_code
        self.meta: dict[str, Any] = meta if meta is not None else {}
        super().__init__(error_code)


@dataclass(frozen=True, slots=True)
class ParsedCsvRow:
    line_number: int
    symbol: str
    side: Literal["BUY", "SELL"]
    quantity: Decimal
    price: Decimal
    currency: str
    csv_fx_rate: Decimal | None
    fee: Decimal
    executed_at: datetime


@dataclass(frozen=True, slots=True)
class ParsedCsvResult:
    total_rows: int
    valid_rows: list[ParsedCsvRow]
    errors: list[CsvRowErrorDTO]


def has_text_formula_injection(raw: str) -> bool:
    if raw.startswith(("\t", "\r")):
        return True
    stripped = raw.lstrip()
    return bool(stripped) and stripped[0] in FORMULA_PREFIXES


def validate_portfolio_name(portfolio_name: str) -> str:
    if has_text_formula_injection(portfolio_name):
        raise CsvImportError(
            status_code=422,
            error_code="ERR_CSV_FORMULA_INJECTION",
            meta={"field": "portfolio_name"},
        )
    cleaned = portfolio_name.strip()
    if not cleaned or len(cleaned) > 80:
        raise CsvImportError(
            status_code=422,
            error_code="ERR_CSV_VALIDATION_FAILED",
            meta={"field": "portfolio_name"},
        )
    return cleaned


async def read_upload_bounded(file: UploadFile, max_bytes: int) -> bytes:
    chunks: list[bytes] = []
    total_bytes = 0
    while True:
        chunk = await file.read(_UPLOAD_CHUNK_BYTES)
        if not chunk:
            break
        total_bytes += len(chunk)
        if total_bytes > max_bytes:
            raise CsvImportError(
                status_code=413,
                error_code="ERR_CSV_FILE_TOO_LARGE",
                meta={"max_bytes": max_bytes},
            )
        chunks.append(chunk)
    return b"".join(chunks)


def _detect_delimiter(text: str) -> str:
    for line in text.splitlines():
        if line.strip():
            semi_count = line.count(";")
            comma_count = line.count(",")
            return ";" if semi_count > comma_count else ","
    return ","


def _map_headers(headers: Sequence[str], broker: CsvBroker) -> dict[str, int]:
    aliases = _XTB_ALIASES if broker == "xtb" else _IBKR_ALIASES
    mapping: dict[str, int] = {}
    for idx, raw_header in enumerate(headers):
        norm = raw_header.strip().lower()
        for canonical, candidates in aliases.items():
            if norm in candidates and canonical not in mapping:
                mapping[canonical] = idx
    return mapping


def _infer_xtb_currency(raw_symbol: str) -> str:
    upper = raw_symbol.strip().upper()
    if upper.endswith(".PL"):
        return "PLN"
    if upper.endswith((".DE", ".FR", ".NL", ".EU")):
        return "EUR"
    if upper.endswith((".UK", ".GB")):
        return "GBP"
    return "USD"


def _normalize_symbol(raw_symbol: str) -> str | None:
    upper = raw_symbol.strip().upper()
    for suffix in _BROKER_SUFFIXES:
        if upper.endswith(suffix):
            upper = upper[: -len(suffix)]
            break
    if not upper or not SYMBOL_RE.fullmatch(upper):
        return None
    return upper


def _parse_side(raw_side: str, broker: CsvBroker) -> Literal["BUY", "SELL"] | None:
    norm = " ".join(raw_side.strip().lower().split())
    if broker == "xtb":
        if norm in _XTB_BUY_SIDE:
            return "BUY"
        if norm in _XTB_SELL_SIDE:
            return "SELL"
        return None
    if norm in _IBKR_BUY_SIDE:
        return "BUY"
    if norm in _IBKR_SELL_SIDE:
        return "SELL"
    return None


def _parse_currency(raw_currency: str) -> str | None:
    norm = raw_currency.strip().upper()
    if not (3 <= len(norm) <= 4) or not norm.isascii() or not norm.isalpha():
        return None
    return norm


def _parse_timestamp_utc(raw_dt: str) -> datetime | None:
    cleaned = raw_dt.strip()
    if not cleaned:
        return None

    iso_candidate = cleaned[:-1] + "+00:00" if cleaned.endswith("Z") else cleaned
    try:
        dt = datetime.fromisoformat(iso_candidate)
        if dt.tzinfo is None:
            return dt.replace(tzinfo=UTC)
        return dt.astimezone(UTC)
    except ValueError:
        pass

    for fmt in _DATE_FORMATS:
        try:
            dt = datetime.strptime(cleaned, fmt)
            return dt.replace(tzinfo=UTC)
        except ValueError:
            continue
    return None


def _parse_numeric_cell(
    raw: str,
    *,
    broker: CsvBroker,
) -> tuple[Decimal | None, Literal["ok", "injection", "invalid", "empty"]]:
    if raw.startswith(("\t", "\r")):
        return (None, "injection")
    if raw.lstrip().startswith(("=", "@", "\t", "\r")):
        return (None, "injection")

    norm = raw.replace("\u00a0", "").replace(" ", "").strip()
    if broker == "xtb":
        norm = norm.replace(",", ".")

    if not norm:
        return (None, "empty")

    if (
        norm.startswith(("+", "-", "=", "@"))
        or any(ch in norm for ch in ("=", "@", "(", ")", "+", "-", "|", "!"))
    ) and not NUMERIC_LITERAL_RE.fullmatch(norm):
        return (None, "injection")

    try:
        val = Decimal(norm)
    except InvalidOperation:
        return (None, "invalid")

    if not val.is_finite():
        return (None, "invalid")
    return (val, "ok")


def _extract_ibkr_activity_rows(
    all_rows: Sequence[tuple[int, list[str]]],
) -> tuple[list[dict[str, int]], list[tuple[int, list[str], dict[str, int]]]] | None:
    has_trades_section = any(
        len(row) >= 2 and row[0].strip() == "Trades" and row[1].strip() in ("Header", "Data")
        for _, row in all_rows
    )
    if not has_trades_section:
        return None

    header_col_maps: list[dict[str, int]] = []
    current_col_map: dict[str, int] | None = None
    discriminator_idx: int | None = None
    data_rows: list[tuple[int, list[str], dict[str, int]]] = []

    for line_no, row in all_rows:
        if len(row) < 2 or row[0].strip() != "Trades":
            continue
        section_type = row[1].strip()
        if section_type == "Header":
            current_col_map = _map_headers(row, "ibkr")
            header_col_maps.append(current_col_map)
            discriminator_idx = None
            for idx, col_name in enumerate(row):
                if col_name.strip().lower() == "datadiscriminator":
                    discriminator_idx = idx
                    break
        elif section_type == "Data" and current_col_map is not None:
            if discriminator_idx is not None:
                disc = row[discriminator_idx].strip() if discriminator_idx < len(row) else ""
                if disc != "Order":
                    continue
            data_rows.append((line_no, row, current_col_map))

    if not header_col_maps:
        return None
    return (header_col_maps, data_rows)


def _cell(row: Sequence[str], idx: int | None) -> str:
    if idx is None or idx >= len(row):
        return ""
    return row[idx]


def parse_csv_bytes(
    raw_bytes: bytes,
    *,
    broker: CsvBroker,
) -> ParsedCsvResult:
    try:
        decoded = raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise CsvImportError(
            status_code=422,
            error_code="ERR_CSV_INVALID_ENCODING",
        ) from exc

    if not decoded.strip():
        raise CsvImportError(status_code=422, error_code="ERR_CSV_EMPTY_FILE")

    delimiter = _detect_delimiter(decoded)
    reader = csv.reader(io.StringIO(decoded), delimiter=delimiter)
    indexed_rows: list[tuple[int, list[str]]] = []
    for line_no, row in enumerate(reader, start=1):
        if any(cell.strip() for cell in row):
            indexed_rows.append((line_no, row))

    if not indexed_rows:
        raise CsvImportError(status_code=422, error_code="ERR_CSV_EMPTY_FILE")

    required_fields = {"symbol", "quantity", "price", "executed_at"}
    if broker == "xtb":
        required_fields.add("side")
    if broker == "ibkr":
        required_fields.add("currency")

    data_rows_with_map: list[tuple[int, list[str], dict[str, int]]]
    if broker == "ibkr":
        activity = _extract_ibkr_activity_rows(indexed_rows)
        if activity is not None:
            header_col_maps, data_rows_with_map = activity
            if data_rows_with_map:
                seen_map_ids: set[int] = set()
                maps_to_validate: list[dict[str, int]] = []
                for _, _, row_map in data_rows_with_map:
                    map_id = id(row_map)
                    if map_id not in seen_map_ids:
                        seen_map_ids.add(map_id)
                        maps_to_validate.append(row_map)
            else:
                maps_to_validate = header_col_maps
            for check_map in maps_to_validate:
                missing_cols = sorted(field for field in required_fields if field not in check_map)
                if missing_cols:
                    raise CsvImportError(
                        status_code=422,
                        error_code="ERR_CSV_MISSING_COLUMNS",
                        meta={"missing": missing_cols},
                    )
        else:
            _, header_row = indexed_rows[0]
            flat_map = _map_headers(header_row, "ibkr")
            missing_cols = sorted(field for field in required_fields if field not in flat_map)
            if missing_cols:
                raise CsvImportError(
                    status_code=422,
                    error_code="ERR_CSV_MISSING_COLUMNS",
                    meta={"missing": missing_cols},
                )
            data_rows_with_map = [(line_no, row, flat_map) for line_no, row in indexed_rows[1:]]
    else:
        _, header_row = indexed_rows[0]
        xtb_map = _map_headers(header_row, "xtb")
        missing_cols = sorted(field for field in required_fields if field not in xtb_map)
        if missing_cols:
            raise CsvImportError(
                status_code=422,
                error_code="ERR_CSV_MISSING_COLUMNS",
                meta={"missing": missing_cols},
            )
        data_rows_with_map = [(line_no, row, xtb_map) for line_no, row in indexed_rows[1:]]

    if not data_rows_with_map:
        raise CsvImportError(status_code=422, error_code="ERR_CSV_EMPTY_FILE")

    valid_rows: list[ParsedCsvRow] = []
    errors: list[CsvRowErrorDTO] = []

    for line_no, row, col_map in data_rows_with_map:
        row_errors: list[CsvRowErrorDTO] = []

        raw_symbol = _cell(row, col_map.get("symbol"))
        symbol: str | None = None
        if has_text_formula_injection(raw_symbol):
            row_errors.append(
                CsvRowErrorDTO(
                    line_number=line_no,
                    field="symbol",
                    error_code="ERR_CSV_FORMULA_INJECTION",
                )
            )
        else:
            symbol = _normalize_symbol(raw_symbol)
            if symbol is None:
                row_errors.append(
                    CsvRowErrorDTO(
                        line_number=line_no,
                        field="symbol",
                        error_code="ERR_CSV_INVALID_SYMBOL",
                    )
                )

        has_side_col = "side" in col_map
        raw_side = _cell(row, col_map.get("side")) if has_side_col else ""
        side: Literal["BUY", "SELL"] | None = None
        if has_side_col:
            if has_text_formula_injection(raw_side):
                row_errors.append(
                    CsvRowErrorDTO(
                        line_number=line_no,
                        field="side",
                        error_code="ERR_CSV_FORMULA_INJECTION",
                    )
                )
            else:
                side = _parse_side(raw_side, broker)
                if side is None:
                    row_errors.append(
                        CsvRowErrorDTO(
                            line_number=line_no,
                            field="side",
                            error_code="ERR_CSV_INVALID_SIDE",
                        )
                    )

        raw_qty = _cell(row, col_map.get("quantity"))
        qty_dec, qty_status = _parse_numeric_cell(raw_qty, broker=broker)
        quantity: Decimal | None = None
        if qty_status == "injection":
            row_errors.append(
                CsvRowErrorDTO(
                    line_number=line_no,
                    field="quantity",
                    error_code="ERR_CSV_FORMULA_INJECTION",
                )
            )
        elif qty_status != "ok" or qty_dec is None or qty_dec == Decimal("0"):
            row_errors.append(
                CsvRowErrorDTO(
                    line_number=line_no,
                    field="quantity",
                    error_code="ERR_CSV_INVALID_QUANTITY",
                )
            )
        elif broker == "ibkr":
            if not has_side_col:
                side = "SELL" if qty_dec < Decimal("0") else "BUY"
                quantity = abs(qty_dec)
            elif qty_dec < Decimal("0"):
                if side == "SELL":
                    quantity = abs(qty_dec)
                elif side == "BUY":
                    row_errors.append(
                        CsvRowErrorDTO(
                            line_number=line_no,
                            field="quantity",
                            error_code="ERR_CSV_INVALID_QUANTITY",
                        )
                    )
            else:
                quantity = qty_dec
        else:
            if qty_dec <= Decimal("0"):
                row_errors.append(
                    CsvRowErrorDTO(
                        line_number=line_no,
                        field="quantity",
                        error_code="ERR_CSV_INVALID_QUANTITY",
                    )
                )
            else:
                quantity = qty_dec

        raw_price = _cell(row, col_map.get("price"))
        price_dec, price_status = _parse_numeric_cell(raw_price, broker=broker)
        price: Decimal | None = None
        if price_status == "injection":
            row_errors.append(
                CsvRowErrorDTO(
                    line_number=line_no,
                    field="price",
                    error_code="ERR_CSV_FORMULA_INJECTION",
                )
            )
        elif price_status != "ok" or price_dec is None or price_dec <= Decimal("0"):
            row_errors.append(
                CsvRowErrorDTO(
                    line_number=line_no,
                    field="price",
                    error_code="ERR_CSV_INVALID_PRICE",
                )
            )
        else:
            price = price_dec

        currency: str | None = None
        if "currency" in col_map:
            raw_ccy = _cell(row, col_map.get("currency"))
            if has_text_formula_injection(raw_ccy):
                row_errors.append(
                    CsvRowErrorDTO(
                        line_number=line_no,
                        field="currency",
                        error_code="ERR_CSV_FORMULA_INJECTION",
                    )
                )
            else:
                currency = _parse_currency(raw_ccy)
                if currency is None:
                    row_errors.append(
                        CsvRowErrorDTO(
                            line_number=line_no,
                            field="currency",
                            error_code="ERR_CSV_INVALID_CURRENCY",
                        )
                    )
        else:
            currency = _infer_xtb_currency(raw_symbol)

        fee: Decimal = Decimal("0")
        if "fee" in col_map:
            raw_fee = _cell(row, col_map.get("fee"))
            fee_dec, fee_status = _parse_numeric_cell(raw_fee, broker=broker)
            if fee_status == "empty":
                fee = Decimal("0")
            elif fee_status == "injection":
                row_errors.append(
                    CsvRowErrorDTO(
                        line_number=line_no,
                        field="fee",
                        error_code="ERR_CSV_FORMULA_INJECTION",
                    )
                )
            elif fee_status != "ok" or fee_dec is None:
                row_errors.append(
                    CsvRowErrorDTO(
                        line_number=line_no,
                        field="fee",
                        error_code="ERR_CSV_INVALID_FEE",
                    )
                )
            elif broker == "ibkr":
                fee = abs(fee_dec)
            elif fee_dec < Decimal("0"):
                row_errors.append(
                    CsvRowErrorDTO(
                        line_number=line_no,
                        field="fee",
                        error_code="ERR_CSV_INVALID_FEE",
                    )
                )
            else:
                fee = fee_dec

        csv_fx_rate: Decimal | None = None
        if "fx_rate" in col_map:
            raw_fx = _cell(row, col_map.get("fx_rate"))
            fx_dec, fx_status = _parse_numeric_cell(raw_fx, broker=broker)
            if fx_status == "empty":
                csv_fx_rate = None
            elif fx_status == "injection":
                row_errors.append(
                    CsvRowErrorDTO(
                        line_number=line_no,
                        field="fx_rate",
                        error_code="ERR_CSV_FORMULA_INJECTION",
                    )
                )
            elif fx_status != "ok" or fx_dec is None or fx_dec <= Decimal("0"):
                row_errors.append(
                    CsvRowErrorDTO(
                        line_number=line_no,
                        field="fx_rate",
                        error_code="ERR_CSV_INVALID_FX_RATE",
                    )
                )
            else:
                csv_fx_rate = fx_dec

        raw_dt = _cell(row, col_map.get("executed_at"))
        executed_at: datetime | None = None
        if has_text_formula_injection(raw_dt):
            row_errors.append(
                CsvRowErrorDTO(
                    line_number=line_no,
                    field="executed_at",
                    error_code="ERR_CSV_FORMULA_INJECTION",
                )
            )
        else:
            executed_at = _parse_timestamp_utc(raw_dt)
            if executed_at is None:
                row_errors.append(
                    CsvRowErrorDTO(
                        line_number=line_no,
                        field="executed_at",
                        error_code="ERR_CSV_INVALID_DATE",
                    )
                )

        if row_errors:
            errors.extend(row_errors)
            continue

        assert symbol is not None
        assert side is not None
        assert quantity is not None
        assert price is not None
        assert currency is not None
        assert executed_at is not None

        valid_rows.append(
            ParsedCsvRow(
                line_number=line_no,
                symbol=symbol,
                side=side,
                quantity=quantity,
                price=price,
                currency=currency,
                csv_fx_rate=csv_fx_rate,
                fee=fee,
                executed_at=executed_at,
            )
        )

    return ParsedCsvResult(
        total_rows=len(data_rows_with_map),
        valid_rows=valid_rows,
        errors=errors,
    )


def _lookup_fx_rate(
    series: Sequence[tuple[date, Decimal]],
    target_date: date,
) -> tuple[Decimal | None, bool]:
    if not series:
        return (None, False)
    dates = [item[0] for item in series]
    idx = bisect_right(dates, target_date) - 1
    if idx >= 0:
        return (series[idx][1], False)
    return (series[-1][1], True)


def resolve_fx_and_oversell(
    parsed: ParsedCsvResult,
    *,
    fx_rates_by_pair: Mapping[str, Sequence[tuple[date, Decimal]]],
    base_currency: str = _BASE_CURRENCY,
) -> tuple[list[tuple[ParsedCsvRow, Decimal]], list[CsvRowErrorDTO], list[str]]:
    errors = list(parsed.errors)
    warnings: list[str] = []
    fx_resolved: list[tuple[ParsedCsvRow, Decimal]] = []

    for row in parsed.valid_rows:
        pair = fx_pair_for(row.currency, base_currency)
        if pair is None:
            fx_resolved.append((row, Decimal("1.00000000")))
        elif row.csv_fx_rate is not None:
            fx_resolved.append((row, q8(row.csv_fx_rate)))
        else:
            rate, is_fallback = _lookup_fx_rate(
                fx_rates_by_pair.get(pair, ()),
                row.executed_at.date(),
            )
            if rate is None:
                errors.append(
                    CsvRowErrorDTO(
                        line_number=row.line_number,
                        field="fx_rate",
                        error_code="ERR_CSV_INVALID_FX_RATE",
                    )
                )
            else:
                if is_fallback and "WARN_FX_FALLBACK_LATEST" not in warnings:
                    warnings.append("WARN_FX_FALLBACK_LATEST")
                fx_resolved.append((row, q8(rate)))

    # Chronological oversell validation per symbol
    fx_resolved.sort(key=lambda item: (item[0].executed_at, item[0].line_number))
    open_qty: dict[str, Decimal] = {}
    surviving: list[tuple[ParsedCsvRow, Decimal]] = []

    for row, fx_rate in fx_resolved:
        curr_qty = open_qty.get(row.symbol, Decimal("0"))
        if row.side == "BUY":
            open_qty[row.symbol] = curr_qty + row.quantity
            surviving.append((row, fx_rate))
        else:
            if row.quantity > curr_qty:
                errors.append(
                    CsvRowErrorDTO(
                        line_number=row.line_number,
                        field="quantity",
                        error_code="ERR_CSV_INVALID_QUANTITY",
                    )
                )
            else:
                open_qty[row.symbol] = curr_qty - row.quantity
                surviving.append((row, fx_rate))

    surviving.sort(key=lambda item: item[0].line_number)
    errors.sort(key=lambda err: (err.line_number, err.field))
    return (surviving, errors, warnings)


class CsvImporter:
    def __init__(self, portfolio_repo: PortfolioRepo, settings: Settings) -> None:
        self._portfolio_repo = portfolio_repo
        self._settings = settings

    async def import_csv(
        self,
        *,
        file: UploadFile,
        broker: CsvBroker,
        portfolio_name: str,
        dry_run: bool = True,
        owner_id: UUID | None = None,
    ) -> CsvImportResponse:
        clean_name = validate_portfolio_name(portfolio_name)
        raw_bytes = await read_upload_bounded(file, self._settings.csv_max_upload_bytes)
        parsed = await asyncio.to_thread(parse_csv_bytes, raw_bytes, broker=broker)

        needed_pairs = sorted(
            {
                pair
                for row in parsed.valid_rows
                if row.csv_fx_rate is None
                and (pair := fx_pair_for(row.currency, _BASE_CURRENCY)) is not None
            }
        )
        fx_rates_by_pair = (
            await self._portfolio_repo.get_all_fx_rates(needed_pairs) if needed_pairs else {}
        )

        surviving, errors, warnings = resolve_fx_and_oversell(
            parsed,
            fx_rates_by_pair=fx_rates_by_pair,
            base_currency=_BASE_CURRENCY,
        )

        error_line_numbers = {err.line_number for err in errors}
        error_rows_count = len(error_line_numbers)
        valid_rows_count = len(surviving)

        detected_symbols = sorted({row.symbol for row, _ in surviving})
        existing_symbols = await self._portfolio_repo.list_existing_instrument_symbols(
            detected_symbols
        )
        new_instruments = [sym for sym in detected_symbols if sym not in existing_symbols]

        if not dry_run and error_rows_count > 0:
            raise CsvImportError(
                status_code=422,
                error_code="ERR_CSV_VALIDATION_FAILED",
                meta={
                    "error_rows": error_rows_count,
                    "errors": [err.model_dump(mode="json") for err in errors[:20]],
                },
            )

        created_portfolio_id: str | None = None
        if not dry_run:
            first_currency_by_sym: dict[str, str] = {}
            for row, _ in surviving:
                first_currency_by_sym.setdefault(row.symbol, row.currency)

            inst_rows = [
                InstrumentUpsertRow(
                    symbol=sym,
                    asset_class="equity",
                    base_currency=sym,
                    quote_currency=first_currency_by_sym[sym],
                    source="yahoo",
                    is_active=True,
                )
                for sym in new_instruments
            ]
            chronological_surviving = sorted(
                surviving,
                key=lambda item: (item[0].executed_at, item[0].line_number),
            )
            tx_rows = [
                ImportedTxRow(
                    symbol=row.symbol,
                    side=row.side,
                    quantity=q8(row.quantity),
                    price=q8(row.price),
                    currency=row.currency,
                    fx_rate_to_base=q8(fx_rate),
                    fee=q8(row.fee),
                    executed_at=row.executed_at,
                )
                for row, fx_rate in chronological_surviving
            ]
            if owner_id is None:
                created = await self._portfolio_repo.create_imported_portfolio(
                    name=clean_name,
                    base_currency=_BASE_CURRENCY,
                    source_broker=broker,
                    new_instruments=inst_rows,
                    transactions=tx_rows,
                )
            else:
                created = await self._portfolio_repo.create_imported_portfolio(
                    name=clean_name,
                    base_currency=_BASE_CURRENCY,
                    source_broker=broker,
                    new_instruments=inst_rows,
                    transactions=tx_rows,
                    owner_id=owner_id,
                )
            created_portfolio_id = str(created.id)

        preview = [
            CsvPreviewTxDTO(
                line_number=row.line_number,
                symbol=row.symbol,
                side=row.side,
                quantity=q8(row.quantity),
                price=q8(row.price),
                currency=row.currency,
                fx_rate_to_base=q8(fx_rate),
                fee=q8(row.fee),
                executed_at=int(row.executed_at.timestamp()),
            )
            for row, fx_rate in surviving[:_PREVIEW_LIMIT]
        ]

        return CsvImportResponse(
            dry_run=dry_run,
            broker=broker,
            portfolio_id=created_portfolio_id,
            portfolio_name=clean_name,
            total_rows=parsed.total_rows,
            valid_rows=valid_rows_count,
            error_rows=error_rows_count,
            detected_symbols=detected_symbols,
            new_instruments=new_instruments,
            warnings=warnings,
            errors=errors,
            preview=preview,
        )
