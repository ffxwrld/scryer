from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any, cast
from uuid import uuid4

import pytest
from fastapi import UploadFile

from scryer.config import Settings
from scryer.services.csv_importer import (
    CsvImporter,
    CsvImportError,
    parse_csv_bytes,
    read_upload_bounded,
    resolve_fx_and_oversell,
    validate_portfolio_name,
)
from scryer.services.portfolio_repo import ImportedTxRow, InstrumentUpsertRow, PortfolioRecord


class _FakeChunkedUpload:
    def __init__(self, chunks: list[bytes]) -> None:
        self._chunks = list(chunks)
        self.read_calls: list[int] = []
        self.chunks_served = 0

    async def read(self, size: int = -1) -> bytes:
        self.read_calls.append(size)
        if size <= 0:
            raise AssertionError(f"Unbounded UploadFile.read({size}) is forbidden")
        if self.chunks_served >= len(self._chunks):
            return b""
        chunk = self._chunks[self.chunks_served]
        self.chunks_served += 1
        return chunk


@pytest.mark.asyncio
async def test_read_upload_bounded_stops_immediately_without_unbounded_read() -> None:
    max_bytes = 2_097_152
    # 33 chunks of 65,536 bytes = 2,162,688 bytes; 32 chunks == 2,097,152, 33rd exceeds limit
    chunks = [b"x" * 65_536 for _ in range(40)]
    fake_file = _FakeChunkedUpload(chunks)

    with pytest.raises(CsvImportError) as exc_info:
        await read_upload_bounded(cast(UploadFile, fake_file), max_bytes)

    assert exc_info.value.status_code == 413
    assert exc_info.value.error_code == "ERR_CSV_FILE_TOO_LARGE"
    assert exc_info.value.meta == {"max_bytes": max_bytes}
    assert all(call == 65_536 for call in fake_file.read_calls)
    # Must stop on the 33rd chunk (never reading chunks 34..40)
    assert fake_file.chunks_served == 33

    # Exact limit passes cleanly
    exact_chunks = [b"a" * 65_536 for _ in range(32)]
    exact_file = _FakeChunkedUpload(exact_chunks)
    data = await read_upload_bounded(cast(UploadFile, exact_file), max_bytes)
    assert len(data) == max_bytes


def test_xtb_pl_and_xtb_en_parsing() -> None:
    # XTB PL: UTF-8 BOM, ';' separator, ',' decimal, NBSP, Kupno/Sprzedaż, suffix normalization
    xtb_pl = (
        "\ufeffSymbol;Typ;Wolumen;Cena otwarcia;Czas otwarcia;Prowizja\n"
        "NVDA.US;Kupno;10;1\u00a0250,50;15.12.2026 14:30:00;12,50\n"
        "NVDA.US;Sprzedaż;4;1300,25;16.12.2026 15:00:00;5,00\n"
        "CDR.PL;Kupno;20;180,00;2026-12-17 09:15:00;0,00\n"
        "SAP.DE;Kupno;5;210,00;2026-12-17 10:00:00;\n"
    ).encode()
    res_pl = parse_csv_bytes(xtb_pl, broker="xtb")
    assert res_pl.total_rows == 4
    assert res_pl.errors == []
    assert len(res_pl.valid_rows) == 4

    r0, r1, r2, r3 = res_pl.valid_rows
    assert r0.symbol == "NVDA"
    assert r0.side == "BUY"
    assert r0.quantity == Decimal("10")
    assert r0.price == Decimal("1250.50")
    assert r0.currency == "USD"
    assert r0.fee == Decimal("12.50")
    assert r0.executed_at == datetime(2026, 12, 15, 14, 30, 0, tzinfo=UTC)

    assert r1.symbol == "NVDA"
    assert r1.side == "SELL"
    assert r1.quantity == Decimal("4")

    assert r2.symbol == "CDR"
    assert r2.currency == "PLN"

    assert r3.symbol == "SAP"
    assert r3.currency == "EUR"
    assert r3.fee == Decimal("0")

    # XTB EN: ',' separator, '.' decimal, Buy/Sell, explicit Currency
    xtb_en = (
        b"Symbol,Type,Volume,Open price,Open time,Currency,Commission,FX_Rate\n"
        b"AAPL.US,Buy,5,228.40,2026-12-10T15:30:00Z,USD,4.50,4.0200\n"
        b"AAPL.US,Sell,2,235.10,2026-12-12 16:00:00,USD,4.50,4.0500\n"
    )
    res_en = parse_csv_bytes(xtb_en, broker="xtb")
    assert res_en.errors == []
    assert len(res_en.valid_rows) == 2
    assert res_en.valid_rows[0].symbol == "AAPL"
    assert res_en.valid_rows[0].csv_fx_rate == Decimal("4.0200")
    assert res_en.valid_rows[1].side == "SELL"


def test_ibkr_flat_and_activity_statement_with_signed_numbers() -> None:
    # 1. Flat Trades CSV with signed SELL quantity (-10) and signed negative fee (-1.05)
    ibkr_flat = (
        b"Symbol,Buy/Sell,Quantity,T. Price,Currency,Date/Time,Comm/Fee,FXRateToBase\n"
        b"SPY,BUY,20,580.00,USD,2026-12-01 14:30:00,-1.05,4.0100\n"
        b"SPY,SELL,-10,590.00,USD,2026-12-05 15:00:00,-1.25,4.0300\n"
    )
    res_flat = parse_csv_bytes(ibkr_flat, broker="ibkr")
    assert res_flat.errors == []
    assert len(res_flat.valid_rows) == 2
    assert res_flat.valid_rows[0].side == "BUY"
    assert res_flat.valid_rows[0].quantity == Decimal("20")
    assert res_flat.valid_rows[0].fee == Decimal("1.05")
    assert res_flat.valid_rows[1].side == "SELL"
    assert res_flat.valid_rows[1].quantity == Decimal("10")
    assert res_flat.valid_rows[1].fee == Decimal("1.25")

    # 2. Flat Trades CSV without Buy/Sell column -> negative quantity implies SELL
    ibkr_no_side = (
        b"Symbol,Quantity,TradePrice,CurrencyPrimary,DateTime,IBCommission\n"
        b"MSFT,5,430.00,USD,20261201;143000,-2.00\n"
        b"MSFT,-2,440.00,USD,20261203;150000,-1.50\n"
    )
    res_no_side = parse_csv_bytes(ibkr_no_side, broker="ibkr")
    assert res_no_side.errors == []
    assert res_no_side.valid_rows[0].side == "BUY"
    assert res_no_side.valid_rows[1].side == "SELL"
    assert res_no_side.valid_rows[1].quantity == Decimal("2")
    assert res_no_side.valid_rows[1].fee == Decimal("1.50")

    # 3. IBKR Activity Statement multi-section CSV (skipping SubTotal / Total / non-Trades)
    ibkr_activity = (
        b"Statement,Header,Field Name,Field Value\n"
        b"Statement,Data,BrokerName,Interactive Brokers\n"
        b"Trades,Header,DataDiscriminator,Asset Category,Currency,Symbol,"
        b"Date/Time,Quantity,T. Price,Proceeds,Comm/Fee,Code\n"
        b'Trades,Data,Order,Stocks,USD,NVDA,"2026-12-10, 15:30:00",10,138.00,-1380.00,-1.05,O\n'
        b'Trades,Data,Order,Stocks,USD,NVDA,"2026-12-12, 16:00:00",-4,142.00,568.00,-1.05,C\n'
        b"Trades,Data,SubTotal,,USD,NVDA,,6,,, -2.10,\n"
        b"Trades,Data,Total,,USD,,,6,,, -2.10,\n"
        b"Open Positions,Header,Symbol,Quantity\n"
        b"Open Positions,Data,NVDA,6\n"
    )
    res_act = parse_csv_bytes(ibkr_activity, broker="ibkr")
    assert res_act.total_rows == 2
    assert res_act.errors == []
    assert len(res_act.valid_rows) == 2
    assert res_act.valid_rows[0].symbol == "NVDA"
    assert res_act.valid_rows[0].side == "BUY"
    assert res_act.valid_rows[0].quantity == Decimal("10")
    assert res_act.valid_rows[0].fee == Decimal("1.05")
    assert res_act.valid_rows[1].side == "SELL"
    assert res_act.valid_rows[1].quantity == Decimal("4")

    # 4. IBKR Activity Statement with multiple Trades,Header blocks (swapped & trailing SubTotal)
    ibkr_multi_header = (
        b"Trades,Header,DataDiscriminator,Asset Category,Currency,Symbol,"
        b"Date/Time,Quantity,T. Price,Comm/Fee\n"
        b'Trades,Data,Order,Stocks,USD,AAPL,"2026-12-10, 15:30:00",5,220.00,-1.00\n'
        b"Trades,Header,DataDiscriminator,Asset Category,Symbol,Currency,"
        b"Date/Time,Quantity,T. Price,Comm/Fee\n"
        b'Trades,Data,Order,Stocks,MSFT,USD,"2026-12-11, 15:30:00",3,430.00,-1.00\n'
    )
    res_multi = parse_csv_bytes(ibkr_multi_header, broker="ibkr")
    assert res_multi.errors == []
    assert len(res_multi.valid_rows) == 2
    assert res_multi.valid_rows[0].symbol == "AAPL"
    assert res_multi.valid_rows[0].currency == "USD"
    assert res_multi.valid_rows[1].symbol == "MSFT"
    assert res_multi.valid_rows[1].currency == "USD"

    ibkr_trailing_subtotal_header = (
        b"Trades,Header,DataDiscriminator,Asset Category,Currency,Symbol,"
        b"Date/Time,Quantity,T. Price,Comm/Fee\n"
        b'Trades,Data,Order,Stocks,USD,AAPL,"2026-12-10, 15:30:00",5,220.00,-1.00\n'
        b"Trades,Header,DataDiscriminator,Currency,Symbol,Quantity,Proceeds\n"
        b"Trades,Data,SubTotal,USD,AAPL,5,-1100.00\n"
    )
    res_sub = parse_csv_bytes(ibkr_trailing_subtotal_header, broker="ibkr")
    assert res_sub.errors == []
    assert len(res_sub.valid_rows) == 1
    assert res_sub.valid_rows[0].symbol == "AAPL"
    assert res_sub.valid_rows[0].currency == "USD"


def test_formula_injection_guard_vs_ibkr_signed_numbers() -> None:
    # Portfolio name formula injection
    bad_names = (
        "=CMD|' /C calc'!A0",
        "+1+1",
        "-1+1",
        "-Portfolio",
        "+Portfolio",
        "@SUM(A1)",
        "\tName",
        "\rName",
        "\n=1+1",
        "\x0b=1+1",
        "\u00a0=1+1",
        "\x0c+1",
    )
    for bad_name in bad_names:
        with pytest.raises(CsvImportError) as exc_info:
            validate_portfolio_name(bad_name)
        assert exc_info.value.status_code == 422
        assert exc_info.value.error_code == "ERR_CSV_FORMULA_INJECTION"

    assert validate_portfolio_name("  XTB IKE 2026  ") == "XTB IKE 2026"

    # IBKR signed numeric literals (-10, +5, -1.05) PASS, while formulas & text prefixes FAIL
    ibkr_mixed = (
        b"Symbol,Buy/Sell,Quantity,T. Price,Currency,Date/Time,Comm/Fee\n"
        b"SPY,BUY,+5,580.00,USD,2026-12-01 10:00:00,-1.05\n"
        b"SPY,SELL,-2,590.00,USD,2026-12-02 10:00:00, -1.50 \n"
        b"-AAPL,BUY,1,200.00,USD,2026-12-03 10:00:00,0\n"
        b"+MSFT,BUY,1,400.00,USD,2026-12-04 10:00:00,0\n"
        b"NVDA,-BUY,1,130.00,USD,2026-12-05 10:00:00,0\n"
        b"NVDA,BUY,1,130.00,-USD,2026-12-06 10:00:00,0\n"
        b"=CMD|' /C calc'!A0,BUY,1,130.00,USD,2026-12-07 10:00:00,0\n"
        b"TSLA,BUY,-1+1,250.00,USD,2026-12-08 10:00:00,0\n"
        b"TSLA,BUY,+1+1,250.00,USD,2026-12-09 10:00:00,0\n"
        b"TSLA,BUY,1,@SUM(A1),USD,2026-12-10 10:00:00,0\n"
        b"TSLA,BUY,1,250.00,USD,2026-12-11 10:00:00,\t=1\n"
        b'TSLA,BUY,1,250.00,USD,2026-12-12 10:00:00,"\r+1"\n'
        b'"\n=1+1",BUY,1,250.00,USD,2026-12-13 10:00:00,0\n'
        b'"\x0b=1+1",BUY,1,250.00,USD,2026-12-14 10:00:00,0\n'
        b'"\xc2\xa0=1+1",BUY,1,250.00,USD,2026-12-15 10:00:00,0\n'
        b'TSLA,BUY,"\n=1+1",250.00,USD,2026-12-16 10:00:00,0\n'
    )
    res = parse_csv_bytes(ibkr_mixed, broker="ibkr")
    assert len(res.valid_rows) == 2
    assert res.valid_rows[0].quantity == Decimal("5")
    assert res.valid_rows[0].fee == Decimal("1.05")
    assert res.valid_rows[1].quantity == Decimal("2")
    assert res.valid_rows[1].fee == Decimal("1.50")

    # Lines 4..17 (14 bad rows) must ALL report ERR_CSV_FORMULA_INJECTION with exact line_number
    err_by_line = {e.line_number: e for e in res.errors}
    for bad_line in range(4, 18):
        assert bad_line in err_by_line
        assert err_by_line[bad_line].error_code == "ERR_CSV_FORMULA_INJECTION"

    # In XTB, negative fee `-1.05` passes formula check -> ERR_CSV_INVALID_FEE (not injection)
    xtb_neg = (
        b"Symbol;Type;Volume;Open price;Open time;Commission\n"
        b"SPY.US;Kupno;2;500,00;2026-12-10 10:00:00;-1,05\n"
        b"SPY.US;Kupno;-2;500,00;2026-12-11 10:00:00;0,00\n"
    )
    res_xtb = parse_csv_bytes(xtb_neg, broker="xtb")
    assert len(res_xtb.valid_rows) == 0
    assert res_xtb.errors[0].line_number == 2
    assert res_xtb.errors[0].error_code == "ERR_CSV_INVALID_FEE"
    assert res_xtb.errors[1].line_number == 3
    assert res_xtb.errors[1].error_code == "ERR_CSV_INVALID_QUANTITY"


def test_csv_damaged_rows_empty_encoding_and_missing_columns() -> None:
    with pytest.raises(CsvImportError) as enc_err:
        parse_csv_bytes(b"\xff\xfe\x00\x00", broker="xtb")
    assert enc_err.value.error_code == "ERR_CSV_INVALID_ENCODING"

    with pytest.raises(CsvImportError) as empty_err:
        parse_csv_bytes(b"   \n  ", broker="xtb")
    assert empty_err.value.error_code == "ERR_CSV_EMPTY_FILE"

    with pytest.raises(CsvImportError) as header_only_err:
        parse_csv_bytes(b"Symbol;Type;Volume;Open price;Open time\n", broker="xtb")
    assert header_only_err.value.error_code == "ERR_CSV_EMPTY_FILE"

    with pytest.raises(CsvImportError) as missing_col_err:
        parse_csv_bytes(b"Symbol;Type;Volume\nSPY;Buy;1\n", broker="xtb")
    assert missing_col_err.value.error_code == "ERR_CSV_MISSING_COLUMNS"

    bad_rows = (
        b"Symbol,Buy/Sell,Quantity,T. Price,Currency,Date/Time,Comm/Fee,FXRateToBase\n"
        b"BAD!SYM,BUY,1,100,USD,2026-12-01 10:00:00,0,4.0\n"
        b"SPY,HOLD,1,100,USD,2026-12-01 10:00:00,0,4.0\n"
        b"SPY,BUY,0,100,USD,2026-12-01 10:00:00,0,4.0\n"
        b"SPY,BUY,-5,100,USD,2026-12-01 10:00:00,0,4.0\n"
        b"SPY,BUY,1,0,USD,2026-12-01 10:00:00,0,4.0\n"
        b"SPY,BUY,1,100,US1,2026-12-01 10:00:00,0,4.0\n"
        b"SPY,BUY,1,100,USD,not-a-date,0,4.0\n"
        b"SPY,BUY,1,100,USD,2026-12-01 10:00:00,abc,4.0\n"
        b"SPY,BUY,1,100,USD,2026-12-01 10:00:00,0,-1.0\n"
    )
    res = parse_csv_bytes(bad_rows, broker="ibkr")
    assert res.valid_rows == []
    expected = [
        (2, "symbol", "ERR_CSV_INVALID_SYMBOL"),
        (3, "side", "ERR_CSV_INVALID_SIDE"),
        (4, "quantity", "ERR_CSV_INVALID_QUANTITY"),
        (5, "quantity", "ERR_CSV_INVALID_QUANTITY"),
        (6, "price", "ERR_CSV_INVALID_PRICE"),
        (7, "currency", "ERR_CSV_INVALID_CURRENCY"),
        (8, "executed_at", "ERR_CSV_INVALID_DATE"),
        (9, "fee", "ERR_CSV_INVALID_FEE"),
        (10, "fx_rate", "ERR_CSV_INVALID_FX_RATE"),
    ]
    actual = [(e.line_number, e.field, e.error_code) for e in res.errors]
    assert actual == expected


def test_chronological_oversell_and_fx_resolution_fallback() -> None:
    # Out-of-order CSV: line 2 SELL 5 on Dec 10 BEFORE line 3 BUY 10 on Dec 15 -> oversell line 2!
    # Also line 4 BUY 10 on Dec 01, line 5 SELL 11 on Dec 20 -> oversell on line 5!
    csv_bytes = (
        b"Symbol,Type,Volume,Open price,Open time,Currency\n"
        b"SPY,Sell,5,580.00,2026-12-10 10:00:00,USD\n"
        b"SPY,Buy,10,590.00,2026-12-15 10:00:00,USD\n"
        b"CDR,Buy,10,180.00,2026-12-01 10:00:00,PLN\n"
        b"CDR,Sell,11,185.00,2026-12-20 10:00:00,PLN\n"
        b"SAP,Buy,2,210.00,2026-12-05 10:00:00,EUR\n"
    )
    parsed = parse_csv_bytes(csv_bytes, broker="xtb")
    assert parsed.errors == []

    # USD/PLN only has a later date (Dec 18 > Dec 15) -> triggers WARN_FX_FALLBACK_LATEST
    # EUR/PLN is completely missing -> line 6 gets ERR_CSV_INVALID_FX_RATE
    surviving, errors, warnings = resolve_fx_and_oversell(
        parsed,
        fx_rates_by_pair={
            "USD/PLN": [(date(2026, 12, 18), Decimal("4.0600"))],
        },
    )
    assert warnings == ["WARN_FX_FALLBACK_LATEST"]
    assert [(e.line_number, e.error_code) for e in errors] == [
        (2, "ERR_CSV_INVALID_QUANTITY"),
        (5, "ERR_CSV_INVALID_QUANTITY"),
        (6, "ERR_CSV_INVALID_FX_RATE"),
    ]
    # Surviving rows: line 3 (SPY BUY 10 @ 4.06) and line 4 (CDR BUY 10 @ 1.00)
    assert [(row.line_number, row.symbol, fx) for row, fx in surviving] == [
        (3, "SPY", Decimal("4.06000000")),
        (4, "CDR", Decimal("1.00000000")),
    ]


@dataclass
class _StubCsvPortfolioRepo:
    existing_symbols: set[str]
    created_calls: list[dict[str, Any]]

    async def get_all_fx_rates(self, pairs: list[str]) -> dict[str, list[tuple[date, Decimal]]]:
        return {p: [(date(2026, 12, 1), Decimal("4.0500"))] for p in pairs}

    async def list_existing_instrument_symbols(self, symbols: list[str]) -> set[str]:
        return {s for s in symbols if s in self.existing_symbols}

    async def create_imported_portfolio(
        self,
        *,
        name: str,
        base_currency: str,
        source_broker: str,
        new_instruments: list[InstrumentUpsertRow],
        transactions: list[ImportedTxRow],
    ) -> PortfolioRecord:
        self.created_calls.append(
            {
                "name": name,
                "base_currency": base_currency,
                "source_broker": source_broker,
                "new_instruments": new_instruments,
                "transactions": transactions,
            }
        )
        return PortfolioRecord(
            id=uuid4(),
            name=name,
            base_currency=base_currency,
            is_demo=False,
            created_at=datetime.now(UTC),
            source_broker="xtb",
        )


@pytest.mark.asyncio
async def test_csv_importer_preview_cap_100_and_dry_run_vs_commit() -> None:
    header = "Symbol;Type;Volume;Open price;Open time\n"
    rows = [
        f"TSLA.US;Kupno;1;400,00;2026-12-01 10:{i // 60:02d}:{i % 60:02d}\n" for i in range(120)
    ]
    payload = (header + "".join(rows)).encode()

    repo = _StubCsvPortfolioRepo(existing_symbols={"SPY"}, created_calls=[])
    importer = CsvImporter(
        portfolio_repo=cast(Any, repo),
        settings=Settings(enable_market_workers=False),
    )

    dry_file = _FakeChunkedUpload([payload])
    dry_res = await importer.import_csv(
        file=cast(UploadFile, dry_file),
        broker="xtb",
        portfolio_name="Big Import",
        dry_run=True,
    )
    assert dry_res.total_rows == 120
    assert dry_res.valid_rows == 120
    assert len(dry_res.preview) == 100
    assert dry_res.new_instruments == ["TSLA"]
    assert dry_res.portfolio_id is None
    assert repo.created_calls == []

    commit_file = _FakeChunkedUpload([payload])
    commit_res = await importer.import_csv(
        file=cast(UploadFile, commit_file),
        broker="xtb",
        portfolio_name="Big Import",
        dry_run=False,
    )
    assert commit_res.portfolio_id is not None
    assert len(repo.created_calls) == 1
    assert len(repo.created_calls[0]["transactions"]) == 120
