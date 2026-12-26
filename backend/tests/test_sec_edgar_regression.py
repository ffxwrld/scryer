from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import httpx

from scryer.config import Settings
from scryer.services.sec_rate_limiter import SecRateLimiter
from scryer.workers.sec_edgar import SecEdgarClient

_VALID_FORM4_XML = b"""<?xml version="1.0"?>
<ownershipDocument>
  <documentType>4</documentType>
  <issuer>
    <issuerCik>320193</issuerCik>
    <issuerTradingSymbol>AAPL</issuerTradingSymbol>
  </issuer>
  <reportingOwner>
    <reportingOwnerId>
      <rptOwnerName>COOK TIMOTHY D</rptOwnerName>
    </reportingOwnerId>
  </reportingOwner>
  <nonDerivativeTable>
    <nonDerivativeTransaction>
      <transactionDate><value>2026-12-10</value></transactionDate>
      <transactionCoding><transactionCode>P</transactionCode></transactionCoding>
      <transactionAmounts>
        <transactionShares><value>100</value></transactionShares>
        <transactionPricePerShare><value>180.00</value></transactionPricePerShare>
      </transactionAmounts>
    </nonDerivativeTransaction>
  </nonDerivativeTable>
</ownershipDocument>"""


async def test_fetch_recent_form4_skips_trailing_slash_primary_document_per_filing() -> None:
    """An XSLT-only/trailing-slash primaryDocument must not abort earlier valid filings."""

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.endswith("/submissions/CIK0000320193.json"):
            return httpx.Response(
                200,
                json={
                    "filings": {
                        "recent": {
                            "form": ["4", "4"],
                            "accessionNumber": [
                                "0000320193-26-000001",
                                "0000320193-26-000002",
                            ],
                            "primaryDocument": [
                                "xslF345X05/doc1.xml",
                                "xslF345X05/",
                            ],
                            "acceptanceDateTime": [
                                "20261210160000",
                                "20261210160500",
                            ],
                        }
                    }
                },
            )
        if url.endswith("/000032019326000001/doc1.xml"):
            return httpx.Response(200, content=_VALID_FORM4_XML)
        return httpx.Response(404)

    rate_limiter = MagicMock(spec=SecRateLimiter)
    rate_limiter.acquire = AsyncMock(return_value=None)
    settings = Settings()

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        client = SecEdgarClient(http_client, settings, rate_limiter)
        txs = await client.fetch_recent_form4_transactions("AAPL", "0000320193", max_filings=5)

    assert len(txs) == 1
    assert txs[0].accession_number == "0000320193-26-000001"
