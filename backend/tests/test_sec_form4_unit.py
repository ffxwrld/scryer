from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from defusedxml.common import DefusedXmlException, DTDForbidden, EntitiesForbidden

from scryer.schemas.sec import SecForm4TransactionDTO
from scryer.services.sec_cluster_detector import (
    detect_insider_clusters,
    normalize_insider_identity,
)
from scryer.services.sec_form4_parser import (
    ParsedForm4Transaction,
    normalize_cik,
    normalize_sec_acceptance_datetime,
    parse_form4_xml,
)

_SAMPLE_SOURCE_URL = (
    "https://www.sec.gov/Archives/edgar/data/320193/000032019326000010/"
    "0000320193-26-000010-index.htm"
)


def _make_tx_dto(
    *,
    tx_id: str = "tx-1",
    accession_number: str = "0001045810-26-000001",
    transaction_index: int = 0,
    symbol: str = "NVDA",
    cik: str = "0001045810",
    insider_name: str = "HUANG JEN HSUN",
    insider_title: str | None = "President & CEO",
    is_derivative: bool = False,
    transaction_code: str = "P",
    transaction_date: date = date(2026, 12, 10),
    filing_accepted_at: int = 1797190245,
    shares: str = "1000.00000000",
    price_per_share: str | None = "100.00000000",
    total_value_usd: str | None = "100000.00000000",
) -> SecForm4TransactionDTO:
    return SecForm4TransactionDTO(
        id=tx_id,
        accession_number=accession_number,
        transaction_index=transaction_index,
        symbol=symbol,
        cik=cik,
        insider_name=insider_name,
        insider_title=insider_title,
        is_director=True,
        is_officer=True,
        is_amendment=False,
        is_derivative=is_derivative,
        transaction_code=transaction_code,
        transaction_date=transaction_date,
        filing_accepted_at=filing_accepted_at,
        shares=Decimal(shares),
        price_per_share=Decimal(price_per_share) if price_per_share is not None else None,
        total_value_usd=Decimal(total_value_usd) if total_value_usd is not None else None,
        footnote_text=None,
        source_url=_SAMPLE_SOURCE_URL,
    )


def test_parse_form4_xml_non_derivative_derivative_and_amendment() -> None:
    xml_payload = b"""<?xml version="1.0"?>
<ownershipDocument>
  <documentType>4/A</documentType>
  <issuer>
    <issuerCik>320193</issuerCik>
    <issuerTradingSymbol> aapl </issuerTradingSymbol>
  </issuer>
  <reportingOwner>
    <reportingOwnerId>
      <rptOwnerName>COOK TIMOTHY D</rptOwnerName>
    </reportingOwnerId>
    <reportingOwnerRelationship>
      <isDirector>1</isDirector>
      <isOfficer>true</isOfficer>
      <officerTitle>Chief Executive Officer</officerTitle>
    </reportingOwnerRelationship>
  </reportingOwner>
  <nonDerivativeTable>
    <nonDerivativeTransaction>
      <transactionDate><value>2026-12-10</value></transactionDate>
      <transactionCoding><transactionCode> p </transactionCode></transactionCoding>
      <transactionAmounts>
        <transactionShares><value>1250.50</value></transactionShares>
        <transactionPricePerShare><value>185.25</value></transactionPricePerShare>
      </transactionAmounts>
    </nonDerivativeTransaction>
  </nonDerivativeTable>
  <derivativeTable>
    <derivativeTransaction>
      <transactionDate><value>2026-12-11</value></transactionDate>
      <transactionCoding><transactionCode>M</transactionCode></transactionCoding>
      <transactionAmounts>
        <transactionShares><value>500</value></transactionShares>
        <transactionPricePerShare><value>0</value></transactionPricePerShare>
      </transactionAmounts>
    </derivativeTransaction>
  </derivativeTable>
</ownershipDocument>
"""
    rows = parse_form4_xml(
        xml_payload,
        accession_number="0000320193-26-000010",
        filing_accepted_at="20261211163015",
        source_url=_SAMPLE_SOURCE_URL,
    )

    assert len(rows) == 2

    non_deriv, deriv = rows
    assert isinstance(non_deriv, ParsedForm4Transaction)
    assert non_deriv.accession_number == "0000320193-26-000010"
    assert non_deriv.transaction_index == 0
    assert non_deriv.symbol == "AAPL"
    assert non_deriv.cik == "0000320193"
    assert non_deriv.insider_name == "COOK TIMOTHY D"
    assert non_deriv.insider_title == "Chief Executive Officer"
    assert non_deriv.is_director is True
    assert non_deriv.is_officer is True
    assert non_deriv.is_amendment is True
    assert non_deriv.is_derivative is False
    assert non_deriv.transaction_code == "P"
    assert non_deriv.transaction_date == date(2026, 12, 10)
    assert non_deriv.filing_accepted_at == datetime(2026, 12, 11, 21, 30, 15, tzinfo=UTC)
    assert non_deriv.shares == Decimal("1250.50")
    assert non_deriv.price_per_share == Decimal("185.25")
    assert non_deriv.total_value_usd == Decimal("231655.12500000")
    assert non_deriv.source_url == _SAMPLE_SOURCE_URL

    assert deriv.transaction_index == 1
    assert deriv.is_amendment is True
    assert deriv.is_derivative is True
    assert deriv.transaction_code == "M"
    assert deriv.transaction_date == date(2026, 12, 11)
    assert deriv.shares == Decimal("500")
    assert deriv.price_per_share == Decimal("0")
    assert deriv.total_value_usd == Decimal("0.00000000")


def test_parse_form4_xml_footnote_only_price_and_non_positive_shares_guard() -> None:
    xml_payload = """<?xml version="1.0"?>
<ownershipDocument>
  <documentType>4</documentType>
  <issuer>
    <issuerCik>0000789019</issuerCik>
    <issuerTradingSymbol>MSFT</issuerTradingSymbol>
  </issuer>
  <reportingOwner>
    <reportingOwnerId>
      <rptOwnerName>NADELLA SATYA</rptOwnerName>
    </reportingOwnerId>
    <reportingOwnerRelationship>
      <isDirector>0</isDirector>
      <isOfficer>1</isOfficer>
      <officerTitle>Chairman and CEO</officerTitle>
    </reportingOwnerRelationship>
  </reportingOwner>
  <nonDerivativeTable>
    <nonDerivativeTransaction>
      <transactionDate><value>2026-12-09</value></transactionDate>
      <transactionCoding><transactionCode>A</transactionCode></transactionCoding>
      <transactionAmounts>
        <transactionShares><value>0</value></transactionShares>
        <transactionPricePerShare><value>400.00</value></transactionPricePerShare>
      </transactionAmounts>
    </nonDerivativeTransaction>
    <nonDerivativeTransaction>
      <transactionDate><value>2026-12-09</value></transactionDate>
      <transactionCoding><transactionCode>P</transactionCode></transactionCoding>
      <transactionAmounts>
        <transactionShares>
          <value>350.0000</value>
          <footnoteId id="F2"/>
        </transactionShares>
        <transactionPricePerShare>
          <footnoteId id="F1"/>
        </transactionPricePerShare>
      </transactionAmounts>
    </nonDerivativeTransaction>
  </nonDerivativeTable>
  <footnotes>
    <footnote id="F1">Weighted average purchase price in multiple lots.</footnote>
    <footnote id="F2">Shares held indirectly through family trust.</footnote>
  </footnotes>
</ownershipDocument>
"""
    rows = parse_form4_xml(
        xml_payload,
        accession_number="0000789019-26-000002",
        filing_accepted_at="2026-12-09T17:00:00",
        source_url=_SAMPLE_SOURCE_URL,
    )

    # 0-share row must be skipped without crashing; valid row keeps sequential index 0
    assert len(rows) == 1
    tx = rows[0]
    assert tx.transaction_index == 0
    assert tx.is_amendment is False
    assert tx.is_director is False
    assert tx.is_officer is True
    assert tx.shares == Decimal("350.0000")
    assert tx.price_per_share is None
    assert tx.total_value_usd is None
    assert tx.footnote_text == (
        "Shares held indirectly through family trust.; "
        "Weighted average purchase price in multiple lots."
    )


def test_parse_form4_xml_rejects_xxe_and_dtd_payloads() -> None:
    xxe_payload = b"""<?xml version="1.0"?>
<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>
<ownershipDocument>
  <documentType>4</documentType>
  <issuer>
    <issuerCik>0000320193</issuerCik>
    <issuerTradingSymbol>&xxe;</issuerTradingSymbol>
  </issuer>
</ownershipDocument>
"""
    with pytest.raises((DefusedXmlException, DTDForbidden, EntitiesForbidden)):
        parse_form4_xml(
            xxe_payload,
            accession_number="0000320193-26-000999",
            filing_accepted_at="20261213120000",
            source_url=_SAMPLE_SOURCE_URL,
        )

    external_dtd_payload = b"""<?xml version="1.0"?>
<!DOCTYPE ownershipDocument SYSTEM "https://evil.example.com/xxe.dtd">
<ownershipDocument/>
"""
    with pytest.raises((DefusedXmlException, DTDForbidden)):
        parse_form4_xml(
            external_dtd_payload,
            accession_number="0000320193-26-000998",
            filing_accepted_at="20261213120000",
            source_url=_SAMPLE_SOURCE_URL,
        )


def test_cik_zero_padding_and_ny_to_utc_timezone_normalization() -> None:
    assert normalize_cik("320193") == "0000320193"
    assert normalize_cik(" 0001045810 ") == "0001045810"
    with pytest.raises(ValueError):
        normalize_cik("abc")
    with pytest.raises(ValueError):
        normalize_cik("")

    # EST (winter, UTC-5): 2026-12-13 16:30:15 NY -> 21:30:15 UTC
    est_utc = normalize_sec_acceptance_datetime("20261213163015")
    assert est_utc == datetime(2026, 12, 13, 21, 30, 15, tzinfo=UTC)

    # EDT (summer, UTC-4): 2026-07-15 16:30:15 NY -> 20:30:15 UTC
    edt_utc = normalize_sec_acceptance_datetime("20260715163015")
    assert edt_utc == datetime(2026, 7, 15, 20, 30, 15, tzinfo=UTC)

    # Naive ISO interpreted in America/New_York; aware ISO converted to UTC
    assert normalize_sec_acceptance_datetime("2026-12-13T16:30:15") == est_utc
    assert normalize_sec_acceptance_datetime("2026-12-13T16:30:15-05:00") == est_utc
    assert normalize_sec_acceptance_datetime("2026-12-13T21:30:15Z") == est_utc


def test_detect_insider_clusters_decimal_rules_window_and_identity_normalization() -> None:
    # 1. Single insider with 3 open-market buys >= $50k -> NO cluster
    single_insider_txs = [
        _make_tx_dto(
            tx_id=f"s-{i}",
            accession_number=f"0001045810-26-00000{i}",
            insider_name="HUANG JEN HSUN",
            transaction_date=date(2026, 12, 1 + i),
            total_value_usd="100000.00000000",
        )
        for i in range(3)
    ]
    assert detect_insider_clusters(single_insider_txs) == []

    # 2. Identity normalization deduplicates punctuation/case differences
    assert normalize_insider_identity("Huang, Jen-Hsun") == "HUANG JEN HSUN"
    same_person_diff_spelling = [
        _make_tx_dto(
            tx_id="dup-1",
            accession_number="0001045810-26-000010",
            insider_name="HUANG JEN HSUN",
            transaction_date=date(2026, 12, 2),
            total_value_usd="40000.00000000",
        ),
        _make_tx_dto(
            tx_id="dup-2",
            accession_number="0001045810-26-000011",
            insider_name="Huang, Jen-Hsun",
            transaction_date=date(2026, 12, 3),
            total_value_usd="40000.00000000",
        ),
    ]
    assert detect_insider_clusters(same_person_diff_spelling) == []

    # 3. >= 2 insiders within 14 days below $50,000 ($49,999.99) -> NO cluster
    below_threshold = [
        _make_tx_dto(
            tx_id="low-1",
            accession_number="0001045810-26-000020",
            insider_name="INSIDER ALPHA",
            transaction_date=date(2026, 12, 1),
            total_value_usd="25000.00000000",
        ),
        _make_tx_dto(
            tx_id="low-2",
            accession_number="0001045810-26-000021",
            insider_name="INSIDER BETA",
            transaction_date=date(2026, 12, 10),
            total_value_usd="24999.99000000",
        ),
    ]
    assert detect_insider_clusters(below_threshold) == []

    # 4. >= 2 insiders 15 days apart -> outside 14-day window -> NO cluster
    outside_window = [
        _make_tx_dto(
            tx_id="out-1",
            accession_number="0001045810-26-000030",
            insider_name="INSIDER ALPHA",
            transaction_date=date(2026, 12, 1),
            total_value_usd="60000.00000000",
        ),
        _make_tx_dto(
            tx_id="out-2",
            accession_number="0001045810-26-000031",
            insider_name="INSIDER BETA",
            transaction_date=date(2026, 12, 16),
            total_value_usd="60000.00000000",
        ),
    ]
    assert detect_insider_clusters(outside_window) == []

    # 5. Non-P codes, derivatives, and None total_value_usd are ignored
    ineligible_with_one_valid = [
        _make_tx_dto(
            tx_id="elig-1",
            accession_number="0001045810-26-000040",
            insider_name="INSIDER ALPHA",
            transaction_code="P",
            is_derivative=False,
            transaction_date=date(2026, 12, 5),
            total_value_usd="100000.00000000",
        ),
        _make_tx_dto(
            tx_id="inelig-sale",
            accession_number="0001045810-26-000041",
            insider_name="INSIDER BETA",
            transaction_code="S",
            is_derivative=False,
            transaction_date=date(2026, 12, 6),
            total_value_usd="200000.00000000",
        ),
        _make_tx_dto(
            tx_id="inelig-award",
            accession_number="0001045810-26-000042",
            insider_name="INSIDER GAMMA",
            transaction_code="A",
            is_derivative=False,
            transaction_date=date(2026, 12, 6),
            total_value_usd="200000.00000000",
        ),
        _make_tx_dto(
            tx_id="inelig-deriv",
            accession_number="0001045810-26-000043",
            insider_name="INSIDER DELTA",
            transaction_code="P",
            is_derivative=True,
            transaction_date=date(2026, 12, 6),
            total_value_usd="200000.00000000",
        ),
        _make_tx_dto(
            tx_id="inelig-null",
            accession_number="0001045810-26-000044",
            insider_name="INSIDER EPSILON",
            transaction_code="P",
            is_derivative=False,
            transaction_date=date(2026, 12, 6),
            price_per_share=None,
            total_value_usd=None,
        ),
    ]
    assert detect_insider_clusters(ineligible_with_one_valid) == []

    # 6. Qualifying cluster on exact 14-day boundary with exact Decimal addition
    qualifying = [
        _make_tx_dto(
            tx_id="q-1",
            accession_number="0001045810-26-000050",
            symbol="NVDA",
            insider_name="HUANG JEN HSUN",
            insider_title="CEO",
            transaction_date=date(2026, 12, 1),
            filing_accepted_at=1796160000,
            shares="250.00000000",
            total_value_usd="25000.12340000",
        ),
        _make_tx_dto(
            tx_id="q-2",
            accession_number="0001045810-26-000051",
            symbol="NVDA",
            insider_name="Huang, Jen-Hsun",
            insider_title="President & CEO",
            transaction_date=date(2026, 12, 5),
            filing_accepted_at=1796505600,
            shares="100.00000000",
            total_value_usd="10000.00000000",
        ),
        _make_tx_dto(
            tx_id="q-3",
            accession_number="0001045810-26-000052",
            symbol="NVDA",
            insider_name="KRESS COLETTE M",
            insider_title="EVP & CFO",
            transaction_date=date(2026, 12, 15),
            filing_accepted_at=1797369600,
            shares="150.00000000",
            total_value_usd="14999.87660000",
        ),
    ]
    clusters = detect_insider_clusters(
        qualifying,
        as_of_date=date(2026, 12, 20),
        lookback_days=30,
    )
    assert len(clusters) == 1
    cluster = clusters[0]
    assert cluster.symbol == "NVDA"
    assert cluster.cik == "0001045810"
    assert cluster.window_start == date(2026, 12, 1)
    assert cluster.window_end == date(2026, 12, 15)
    assert cluster.unique_insiders_count == 2
    assert cluster.transaction_count == 3
    assert cluster.total_value_usd == Decimal("50000.00000000")
    assert cluster.latest_filing_accepted_at == 1797369600
    assert [p.insider_name for p in cluster.participants] == [
        "Huang, Jen-Hsun",
        "KRESS COLETTE M",
    ]
    assert cluster.participants[0].total_shares == Decimal("350.00000000")
    assert cluster.participants[0].total_value_usd == Decimal("35000.12340000")
    assert cluster.participants[1].total_value_usd == Decimal("14999.87660000")

    # Outside lookback window -> filtered out
    assert (
        detect_insider_clusters(
            qualifying,
            as_of_date=date(2027, 2, 1),
            lookback_days=30,
        )
        == []
    )
