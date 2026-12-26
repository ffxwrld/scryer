from __future__ import annotations

import asyncio
import os
import time
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, cast

import httpx
import pytest
import redis.asyncio as aioredis
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from scryer.config import Settings
from scryer.db import create_db_engine
from scryer.main import create_app
from scryer.schemas.sec import SecClusterListResponse, SecForm4ListResponse
from scryer.schemas.system_health import SystemHealthResponse
from scryer.services.market_repo import MarketRepo
from scryer.services.sec_form4_parser import ParsedForm4Transaction
from scryer.services.sec_rate_limiter import SecRateLimiter
from scryer.services.sec_repo import SecRepo
from scryer.services.worker_health import WorkerHealthRegistry
from scryer.workers.sec_edgar import SecConfigError, SecEdgarClient, SecEdgarWorker

BACKEND_ROOT = Path(__file__).resolve().parent.parent


def _run_alembic_command(pg_url: str, action: str, revision: str) -> None:
    previous_database_url = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = pg_url
    try:
        alembic_cfg = Config(str(BACKEND_ROOT / "alembic.ini"))
        alembic_cfg.set_main_option("script_location", str(BACKEND_ROOT / "alembic"))
        if action == "upgrade":
            command.upgrade(alembic_cfg, revision)
        else:
            command.downgrade(alembic_cfg, revision)
    finally:
        if previous_database_url is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = previous_database_url


def _as_dict(raw: object) -> dict[str, Any]:
    assert isinstance(raw, dict)
    return cast(dict[str, Any], raw)


def _assert_plain_decimal_str(raw: object) -> Decimal:
    assert isinstance(raw, str)
    assert "e" not in raw.lower()
    return Decimal(raw)


@pytest.fixture(autouse=True)
async def _clean_v2c_state(
    migrated_timescaledb_url: str,
    redis_test_url: str,
) -> AsyncIterator[None]:
    engine = create_db_engine(migrated_timescaledb_url)
    redis_client = aioredis.from_url(redis_test_url, decode_responses=True)
    try:
        async with engine.begin() as conn:
            await conn.execute(text("TRUNCATE TABLE sec_form4_transactions"))
            await conn.execute(
                text("DELETE FROM sec_cik_map WHERE symbol NOT IN ('AAPL', 'MSFT', 'NVDA')")
            )
        await redis_client.flushdb()
        yield
    finally:
        async with engine.begin() as conn:
            await conn.execute(text("TRUNCATE TABLE sec_form4_transactions"))
            await conn.execute(
                text("DELETE FROM sec_cik_map WHERE symbol NOT IN ('AAPL', 'MSFT', 'NVDA')")
            )
        await redis_client.flushdb()
        await redis_client.aclose()
        await engine.dispose()


@pytest.mark.asyncio
async def test_alembic_0005_sec_form4_downgrade_upgrade_and_seed_ciks(
    migrated_timescaledb_url: str,
) -> None:
    engine = create_db_engine(migrated_timescaledb_url)
    try:
        repo = SecRepo(engine)
        initial_map = await repo.get_cik_map()
        assert initial_map == {
            "AAPL": "0000320193",
            "MSFT": "0000789019",
            "NVDA": "0001045810",
        }

        await asyncio.to_thread(
            _run_alembic_command,
            migrated_timescaledb_url,
            "downgrade",
            "0004_anomaly_events",
        )
        async with engine.connect() as conn:
            dropped = await conn.execute(
                text(
                    "SELECT to_regclass('public.sec_form4_transactions'), "
                    "to_regclass('public.sec_cik_map')"
                )
            )
            row = dropped.one()
            assert row[0] is None
            assert row[1] is None

        await asyncio.to_thread(_run_alembic_command, migrated_timescaledb_url, "upgrade", "head")
        restored_map = await repo.get_cik_map()
        assert restored_map == {
            "AAPL": "0000320193",
            "MSFT": "0000789019",
            "NVDA": "0001045810",
        }

        # Verify CHECK (shares > 0) constraint is enforced in PostgreSQL
        with pytest.raises(IntegrityError):
            async with engine.begin() as conn:
                await conn.execute(
                    text(
                        """
                        INSERT INTO sec_form4_transactions (
                            accession_number, transaction_index, symbol, cik,
                            insider_name, transaction_code, transaction_date,
                            filing_accepted_at, shares, source_url
                        )
                        VALUES (
                            '0000320193-26-999999', 0, 'AAPL', '0000320193',
                            'TEST INSIDER', 'P', '2026-12-13',
                            NOW(), 0, 'https://www.sec.gov/Archives/edgar/data/320193/test.htm'
                        )
                        """
                    )
                )
    finally:
        await asyncio.to_thread(_run_alembic_command, migrated_timescaledb_url, "upgrade", "head")
        await engine.dispose()


@pytest.mark.asyncio
async def test_sec_repo_idempotent_upsert_and_numeric_precision(
    migrated_timescaledb_url: str,
) -> None:
    engine = create_db_engine(migrated_timescaledb_url)
    try:
        repo = SecRepo(engine)
        accepted = datetime(2026, 12, 13, 21, 30, 15, tzinfo=UTC)
        tx_date = accepted.date()

        row_v1 = ParsedForm4Transaction(
            accession_number="0001045810-26-000101",
            transaction_index=0,
            symbol="NVDA",
            cik="0001045810",
            insider_name="HUANG JEN HSUN",
            insider_title="CEO",
            is_director=True,
            is_officer=True,
            is_amendment=False,
            is_derivative=False,
            transaction_code="P",
            transaction_date=tx_date,
            filing_accepted_at=accepted,
            shares=Decimal("1234.56789012"),
            price_per_share=Decimal("142.35000000"),
            total_value_usd=Decimal("175740.73915858"),
            footnote_text=None,
            source_url=(
                "https://www.sec.gov/Archives/edgar/data/1045810/"
                "000104581026000101/0001045810-26-000101-index.htm"
            ),
        )
        assert await repo.upsert_form4_transactions([row_v1]) == 1

        # Re-upsert same natural key (accession_number, transaction_index) with updated title
        row_v2 = ParsedForm4Transaction(
            accession_number="0001045810-26-000101",
            transaction_index=0,
            symbol="NVDA",
            cik="0001045810",
            insider_name="HUANG JEN HSUN",
            insider_title="President & CEO",
            is_director=True,
            is_officer=True,
            is_amendment=True,
            is_derivative=False,
            transaction_code="P",
            transaction_date=tx_date,
            filing_accepted_at=accepted,
            shares=Decimal("1234.56789012"),
            price_per_share=Decimal("142.35000000"),
            total_value_usd=Decimal("175740.73915858"),
            footnote_text="Amended title",
            source_url=row_v1.source_url,
        )
        assert await repo.upsert_form4_transactions([row_v2]) == 1

        listed = await repo.list_form4_transactions(symbol="nvda", limit=10)
        assert len(listed) == 1
        assert listed[0].insider_title == "President & CEO"
        assert listed[0].is_amendment is True
        assert listed[0].shares == Decimal("1234.56789012")
        assert listed[0].total_value_usd == Decimal("175740.73915858")
        assert listed[0].footnote_text == "Amended title"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_sec_rate_limiter_atomic_redis_lua_8_rps(
    redis_test_url: str,
) -> None:
    redis_client = aioredis.from_url(redis_test_url, decode_responses=True)
    try:
        limiter = SecRateLimiter(
            redis_client,
            max_requests_per_second=8,
            key_prefix="scryer:test:sec:ratelimit",
        )

        # 8 concurrent acquires must succeed immediately; 9th must be throttled with wait_ms > 0
        burst_results = await asyncio.gather(*(limiter.try_acquire() for _ in range(8)))
        assert all(allowed is True and wait_ms == 0 for allowed, wait_ms in burst_results)

        ninth_allowed, ninth_wait_ms = await limiter.try_acquire()
        assert ninth_allowed is False
        assert ninth_wait_ms > 0

        assert await redis_client.zcard("scryer:test:sec:ratelimit") == 8
        assert await redis_client.pttl("scryer:test:sec:ratelimit") > 0

        # stop_event already set -> immediate CancelledError
        cancelled_stop = asyncio.Event()
        cancelled_stop.set()
        with pytest.raises(asyncio.CancelledError):
            await limiter.acquire(stop_event=cancelled_stop)

        # Flush and test 10 concurrent acquire() calls respect <= 8 req/s window (~>= 0.9s)
        await redis_client.flushdb()
        started = time.monotonic()
        await asyncio.gather(*(limiter.acquire() for _ in range(10)))
        elapsed = time.monotonic() - started
        assert elapsed >= 0.85
    finally:
        await redis_client.aclose()


@pytest.mark.asyncio
async def test_sec_api_form4_clusters_and_system_health_6_workers(
    migrated_timescaledb_url: str,
    settings_factory: Callable[..., Settings],
) -> None:
    engine = create_db_engine(migrated_timescaledb_url)
    try:
        repo = SecRepo(engine)
        today_utc = datetime.now(UTC).date()
        now_utc = datetime.now(UTC).replace(microsecond=0)

        rows = [
            ParsedForm4Transaction(
                accession_number="0001045810-26-000201",
                transaction_index=0,
                symbol="NVDA",
                cik="0001045810",
                insider_name="HUANG JEN HSUN",
                insider_title="President & CEO",
                is_director=True,
                is_officer=True,
                is_amendment=False,
                is_derivative=False,
                transaction_code="P",
                transaction_date=today_utc - timedelta(days=3),
                filing_accepted_at=now_utc - timedelta(days=3),
                shares=Decimal("500.00000000"),
                price_per_share=Decimal("120.00000000"),
                total_value_usd=Decimal("60000.00000000"),
                footnote_text=None,
                source_url=(
                    "https://www.sec.gov/Archives/edgar/data/1045810/"
                    "000104581026000201/0001045810-26-000201-index.htm"
                ),
            ),
            ParsedForm4Transaction(
                accession_number="0001045810-26-000202",
                transaction_index=0,
                symbol="NVDA",
                cik="0001045810",
                insider_name="KRESS COLETTE M",
                insider_title="EVP & CFO",
                is_director=False,
                is_officer=True,
                is_amendment=False,
                is_derivative=False,
                transaction_code="P",
                transaction_date=today_utc - timedelta(days=1),
                filing_accepted_at=now_utc - timedelta(days=1),
                shares=Decimal("400.00000000"),
                price_per_share=Decimal("125.00000000"),
                total_value_usd=Decimal("50000.00000000"),
                footnote_text=None,
                source_url=(
                    "https://www.sec.gov/Archives/edgar/data/1045810/"
                    "000104581026000202/0001045810-26-000202-index.htm"
                ),
            ),
            ParsedForm4Transaction(
                accession_number="0000320193-26-000301",
                transaction_index=0,
                symbol="AAPL",
                cik="0000320193",
                insider_name="COOK TIMOTHY D",
                insider_title="CEO",
                is_director=True,
                is_officer=True,
                is_amendment=True,
                is_derivative=False,
                transaction_code="S",
                transaction_date=today_utc,
                filing_accepted_at=now_utc,
                shares=Decimal("1000.00000000"),
                price_per_share=None,
                total_value_usd=None,
                footnote_text="10b5-1 sale footnote",
                source_url=(
                    "https://www.sec.gov/Archives/edgar/data/320193/"
                    "000032019326000301/0000320193-26-000301-index.htm"
                ),
            ),
        ]
        await repo.upsert_form4_transactions(rows)
    finally:
        await engine.dispose()

    app = create_app(settings=settings_factory(enable_market_workers=False))
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client,
    ):
        form4_resp = await client.get("/api/v1/sec/form4", params={"limit": 50})
        assert form4_resp.status_code == 200
        parsed_form4 = SecForm4ListResponse.model_validate(form4_resp.json())
        assert [t.symbol for t in parsed_form4.transactions] == ["AAPL", "NVDA", "NVDA"]

        raw_form4 = _as_dict(form4_resp.json())
        raw_txs = raw_form4["transactions"]
        assert isinstance(raw_txs, list)
        _assert_plain_decimal_str(_as_dict(raw_txs[0])["shares"])
        assert _as_dict(raw_txs[0])["price_per_share"] is None
        _assert_plain_decimal_str(_as_dict(raw_txs[1])["total_value_usd"])
        assert str(_as_dict(raw_txs[1])["source_url"]).startswith("https://www.sec.gov/")

        # Filter by symbol and code
        nvda_buys = await client.get(
            "/api/v1/sec/form4",
            params={"symbol": " nvda ", "code": " p "},
        )
        assert nvda_buys.status_code == 200
        assert len(SecForm4ListResponse.model_validate(nvda_buys.json()).transactions) == 2

        # Clusters endpoint
        clusters_resp = await client.get("/api/v1/sec/clusters", params={"days": 30})
        assert clusters_resp.status_code == 200
        parsed_clusters = SecClusterListResponse.model_validate(clusters_resp.json())
        assert parsed_clusters.window_days == 14
        assert parsed_clusters.min_insiders == 2
        assert parsed_clusters.min_total_value_usd == Decimal("50000")
        assert len(parsed_clusters.clusters) == 1
        cluster = parsed_clusters.clusters[0]
        assert cluster.symbol == "NVDA"
        assert cluster.unique_insiders_count == 2
        assert cluster.transaction_count == 2
        assert cluster.total_value_usd == Decimal("110000.00000000")

        raw_clusters = _as_dict(clusters_resp.json())
        _assert_plain_decimal_str(raw_clusters["min_total_value_usd"])
        raw_cluster_list = raw_clusters["clusters"]
        assert isinstance(raw_cluster_list, list)
        _assert_plain_decimal_str(_as_dict(raw_cluster_list[0])["total_value_usd"])

        # Validation failures -> 422 ERR_VALIDATION_FAILED
        for endpoint, bad_params in (
            ("/api/v1/sec/form4", {"limit": 0}),
            ("/api/v1/sec/form4", {"limit": 201}),
            ("/api/v1/sec/clusters", {"days": 0}),
            ("/api/v1/sec/clusters", {"days": 366}),
        ):
            bad_resp = await client.get(endpoint, params=bad_params)
            assert bad_resp.status_code == 422
            err_body = _as_dict(bad_resp.json())
            assert err_body["error_code"] == "ERR_VALIDATION_FAILED"

        # /api/v1/system/health lists all 6 workers including sec_edgar
        health_resp = await client.get("/api/v1/system/health")
        assert health_resp.status_code == 200
        health_payload = SystemHealthResponse.model_validate(health_resp.json())
        assert set(health_payload.workers.keys()) == {
            "binance_ws",
            "equity_feed",
            "nbp_fx",
            "anomaly_engine",
            "alert_dispatcher",
            "sec_edgar",
        }
        assert health_payload.workers["sec_edgar"].status == "DEGRADED"


@pytest.mark.asyncio
async def test_sec_edgar_client_and_worker_mock_transport_headers_429_xslt_and_cik_mapping(
    migrated_timescaledb_url: str,
    redis_test_url: str,
) -> None:
    engine = create_db_engine(migrated_timescaledb_url)
    redis_client = aioredis.from_url(redis_test_url, decode_responses=True)

    valid_xml = b"""<?xml version="1.0"?>
<ownershipDocument>
  <documentType>4</documentType>
  <issuer>
    <issuerCik>320193</issuerCik>
    <issuerTradingSymbol>AAPL</issuerTradingSymbol>
  </issuer>
  <reportingOwner>
    <reportingOwnerId><rptOwnerName>COOK TIMOTHY D</rptOwnerName></reportingOwnerId>
    <reportingOwnerRelationship>
      <isDirector>1</isDirector>
      <isOfficer>1</isOfficer>
      <officerTitle>CEO</officerTitle>
    </reportingOwnerRelationship>
  </reportingOwner>
  <nonDerivativeTable>
    <nonDerivativeTransaction>
      <transactionDate><value>2026-12-12</value></transactionDate>
      <transactionCoding><transactionCode>P</transactionCode></transactionCoding>
      <transactionAmounts>
        <transactionShares><value>1000</value></transactionShares>
        <transactionPricePerShare><value>190.50</value></transactionPricePerShare>
      </transactionAmounts>
    </nonDerivativeTransaction>
  </nonDerivativeTable>
</ownershipDocument>
"""
    xxe_xml = b"""<?xml version="1.0"?>
<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>
<ownershipDocument/>
"""

    seen_requests: list[tuple[str, str, str]] = []
    aapl_submissions_calls = 0

    def _mock_handler(request: httpx.Request) -> httpx.Response:
        nonlocal aapl_submissions_calls
        url_str = str(request.url)
        seen_requests.append(
            (
                url_str,
                request.headers.get("user-agent", ""),
                request.headers.get("accept-encoding", ""),
            )
        )

        if url_str.endswith("/files/company_tickers.json"):
            return httpx.Response(
                200,
                json={
                    "0": {"cik_str": 1318605, "ticker": "TSLA", "title": "Tesla, Inc."},
                },
            )

        if url_str.endswith("/submissions/CIK0000320193.json"):
            aapl_submissions_calls += 1
            if aapl_submissions_calls == 1:
                return httpx.Response(429, headers={"Retry-After": "1"})
            return httpx.Response(
                200,
                json={
                    "filings": {
                        "recent": {
                            "form": ["10-K", "4", "4/A"],
                            "accessionNumber": [
                                "0000320193-26-000001",
                                "0000320193-26-000401",
                                "0000320193-26-000402",
                            ],
                            "primaryDocument": [
                                "aapl-10k.htm",
                                "xslF345X05/wk-form4_401.xml",
                                "xslF345X05/bad_xxe.xml",
                            ],
                            "acceptanceDateTime": [
                                "20261201160000",
                                "20261212163000",
                                "20261213163000",
                            ],
                        }
                    }
                },
            )

        if url_str.endswith("/Archives/edgar/data/320193/000032019326000401/wk-form4_401.xml"):
            return httpx.Response(200, content=valid_xml)

        if url_str.endswith("/Archives/edgar/data/320193/000032019326000402/bad_xxe.xml"):
            return httpx.Response(200, content=xxe_xml)

        if "/submissions/CIK" in url_str:
            return httpx.Response(
                200,
                json={
                    "filings": {
                        "recent": {"form": [], "accessionNumber": [], "primaryDocument": []}
                    }
                },
            )

        return httpx.Response(404)

    try:
        sec_repo = SecRepo(engine)
        market_repo = MarketRepo(engine)
        rate_limiter = SecRateLimiter(redis_client, max_requests_per_second=8)

        # Invalid SEC User-Agent must be rejected immediately
        bad_settings = Settings(
            database_url=migrated_timescaledb_url,
            redis_url=redis_test_url,
            app_env="test",
            enable_market_workers=False,
            sec_user_agent="InvalidAgentWithoutEmail",
        )
        async with httpx.AsyncClient(transport=httpx.MockTransport(_mock_handler)) as bad_http:
            with pytest.raises(SecConfigError, match="ERR_SEC_USER_AGENT_INVALID"):
                SecEdgarClient(bad_http, bad_settings, rate_limiter)

        settings = Settings(
            database_url=migrated_timescaledb_url,
            redis_url=redis_test_url,
            app_env="test",
            enable_market_workers=False,
            tracked_equity_symbols="AAPL,TSLA",
            sec_user_agent="ScryerTestSuite qa@scryer.local",
        )
        worker_health = WorkerHealthRegistry(settings)

        async with httpx.AsyncClient(transport=httpx.MockTransport(_mock_handler)) as mock_http:
            client = SecEdgarClient(mock_http, settings, rate_limiter)
            worker = SecEdgarWorker(
                settings=settings,
                sec_repo=sec_repo,
                market_repo=market_repo,
                rate_limiter=rate_limiter,
                worker_health=worker_health,
                client=client,
            )
            inserted = await worker.run_once()
            assert inserted == 1

            # Second run_once must remain idempotent and not re-fetch company_tickers for TSLA
            inserted_again = await worker.run_once()
            assert inserted_again == 1

        # Verify User-Agent & Accept-Encoding on every outbound request
        assert len(seen_requests) >= 5
        for _url, ua, enc in seen_requests:
            assert ua == "ScryerTestSuite qa@scryer.local"
            assert enc == "gzip, deflate"

        # Verify XSLT prefix xslF345X05/ was stripped from primaryDocument URL
        assert any(
            url.endswith("/Archives/edgar/data/320193/000032019326000401/wk-form4_401.xml")
            for url, _, _ in seen_requests
        )
        assert not any("xslF345X05" in url for url, _, _ in seen_requests)

        # Verify dynamic TSLA CIK persisted from company_tickers.json
        cik_map = await sec_repo.get_cik_map()
        assert cik_map["TSLA"] == "0001318605"

        # Verify persisted Form 4 row (XXE filing skipped without killing worker)
        stored = await sec_repo.list_form4_transactions(symbol="AAPL", limit=10)
        assert len(stored) == 1
        assert stored[0].accession_number == "0000320193-26-000401"
        assert stored[0].shares == Decimal("1000.00000000")
        assert stored[0].total_value_usd == Decimal("190500.00000000")
        assert stored[0].source_url == (
            "https://www.sec.gov/Archives/edgar/data/320193/"
            "000032019326000401/0000320193-26-000401-index.htm"
        )

        # Verify sec_edgar worker health transitioned to OK
        assert worker_health.snapshot()["sec_edgar"].status == "OK"

        # Verify resilience if company_tickers.json returns 500 for another missing symbol
        resilient_settings = Settings(
            database_url=migrated_timescaledb_url,
            redis_url=redis_test_url,
            app_env="test",
            enable_market_workers=False,
            tracked_equity_symbols="AAPL,MISSINGX",
            sec_user_agent="ScryerTestSuite qa@scryer.local",
        )

        def _failing_tickers_handler(request: httpx.Request) -> httpx.Response:
            if str(request.url).endswith("/files/company_tickers.json"):
                return httpx.Response(500)
            return _mock_handler(request)

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(_failing_tickers_handler)
        ) as fail_http:
            resilient_client = SecEdgarClient(fail_http, resilient_settings, rate_limiter)
            resilient_worker = SecEdgarWorker(
                settings=resilient_settings,
                sec_repo=sec_repo,
                market_repo=market_repo,
                rate_limiter=rate_limiter,
                worker_health=worker_health,
                client=resilient_client,
            )
            assert await resilient_worker.run_once() == 1
    finally:
        await redis_client.aclose()
        await engine.dispose()
