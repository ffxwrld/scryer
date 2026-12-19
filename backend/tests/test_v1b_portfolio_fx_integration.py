from __future__ import annotations

import asyncio
import json
import os
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, cast
from unittest.mock import MagicMock

import httpx
import pytest
import redis.asyncio as aioredis
from alembic import command
from alembic.config import Config
from sqlalchemy import text

from scryer.config import Settings
from scryer.db import create_db_engine
from scryer.main import create_app
from scryer.services.fx_repo import FxRateUpsertRow, FxRepo
from scryer.services.market_repo import CandleUpsertRow, MarketRepo
from scryer.services.ws_hub import MarketWsHub
from scryer.workers.equity_feed import (
    FallbackEquityFeedProvider,
    StooqEquityFeedProvider,
    YahooEquityFeedProvider,
)
from scryer.workers.nbp_fx import NbpFxWorker, fetch_nbp_rates, parse_nbp_rates_payload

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


def _as_list(raw: object) -> list[Any]:
    assert isinstance(raw, list)
    return raw


def _assert_plain_decimal_str(raw: object) -> Decimal:
    assert isinstance(raw, str)
    assert "e" not in raw.lower()
    return Decimal(raw)


@pytest.fixture(autouse=True)
async def _clean_v1b_state(
    migrated_timescaledb_url: str,
    redis_test_url: str,
) -> AsyncIterator[None]:
    engine = create_db_engine(migrated_timescaledb_url)
    redis_client = aioredis.from_url(redis_test_url, decode_responses=True)
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text("TRUNCATE TABLE market_candles_1m, market_candles_1d, fx_rates")
            )
        await redis_client.flushdb()
        yield
    finally:
        await redis_client.aclose()
        await engine.dispose()


@pytest.mark.asyncio
async def test_migration_0002_upgrade_downgrade_upgrade_roundtrip(
    migrated_timescaledb_url: str,
) -> None:
    engine = create_db_engine(migrated_timescaledb_url)
    try:
        repo = MarketRepo(engine)
        now_utc = datetime.now(UTC).replace(second=0, microsecond=0)
        # Insert equity 1m & 1d candles before downgrade to verify FK cleanup works cleanly.
        await repo.upsert_candles_1m(
            [
                CandleUpsertRow(
                    time=now_utc - timedelta(minutes=5),
                    symbol="SPY",
                    open=Decimal("580.00"),
                    high=Decimal("581.00"),
                    low=Decimal("579.00"),
                    close=Decimal("580.50"),
                    volume=Decimal("1000.00"),
                    is_closed=True,
                )
            ]
        )
        await repo.upsert_candles_1d(
            [
                CandleUpsertRow(
                    time=now_utc - timedelta(days=1),
                    symbol="SPY",
                    open=Decimal("578.00"),
                    high=Decimal("582.00"),
                    low=Decimal("577.00"),
                    close=Decimal("580.00"),
                    volume=Decimal("5000000.00"),
                    is_closed=True,
                )
            ]
        )

        try:
            await asyncio.to_thread(
                _run_alembic_command,
                migrated_timescaledb_url,
                "downgrade",
                "0001_market_candles",
            )
            async with engine.connect() as conn:
                tables = set(
                    (
                        await conn.execute(
                            text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
                        )
                    )
                    .scalars()
                    .all()
                )
                assert "fx_rates" not in tables
                assert "portfolios" not in tables
                assert "portfolio_transactions" not in tables
                assert "market_candles_1d" not in tables

                remaining_symbols = (
                    (await conn.execute(text("SELECT symbol FROM instruments ORDER BY symbol ASC")))
                    .scalars()
                    .all()
                )
                assert remaining_symbols == ["BTCUSDT", "ETHUSDT"]
        finally:
            await asyncio.to_thread(
                _run_alembic_command,
                migrated_timescaledb_url,
                "upgrade",
                "head",
            )

        async with engine.connect() as conn:
            hypertables = set(
                (
                    await conn.execute(
                        text("SELECT hypertable_name FROM timescaledb_information.hypertables")
                    )
                )
                .scalars()
                .all()
            )
            assert {"market_candles_1m", "market_candles_1d", "fx_rates"}.issubset(hypertables)

            symbols = (
                (await conn.execute(text("SELECT symbol FROM instruments ORDER BY symbol ASC")))
                .scalars()
                .all()
            )
            assert symbols == ["AAPL", "BTCUSDT", "ETHUSDT", "MSFT", "NVDA", "SPY"]

            portfolio_count = (
                await conn.execute(text("SELECT COUNT(*) FROM portfolios WHERE is_demo = TRUE"))
            ).scalar_one()
            assert portfolio_count == 1

            tx_count = (
                await conn.execute(
                    text(
                        "SELECT COUNT(*) FROM portfolio_transactions "
                        "WHERE portfolio_id = '00000000-0000-4000-8000-000000000001'"
                    )
                )
            ).scalar_one()
            assert tx_count == 6
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_fx_latest_endpoint_and_staleness(
    migrated_timescaledb_url: str,
    settings_factory: Callable[..., Settings],
) -> None:
    app = create_app(settings=settings_factory(enable_market_workers=False))
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client,
    ):
        empty_resp = await client.get("/api/v1/fx/latest")
        assert empty_resp.status_code == 200
        assert empty_resp.json() == {"base_currency": "PLN", "rates": []}

    engine = create_db_engine(migrated_timescaledb_url)
    try:
        fx_repo = FxRepo(engine)
        now_utc = datetime.now(UTC).replace(microsecond=0)
        await fx_repo.upsert_fx_rates(
            [
                FxRateUpsertRow(
                    time=now_utc - timedelta(hours=12),
                    pair="USD/PLN",
                    rate=Decimal("4.0412"),
                    source="nbp",
                ),
                FxRateUpsertRow(
                    time=now_utc - timedelta(hours=100),
                    pair="EUR/PLN",
                    rate=Decimal("4.2685"),
                    source="nbp",
                ),
            ]
        )
    finally:
        await engine.dispose()

    app2 = create_app(settings=settings_factory(enable_market_workers=False))
    async with (
        app2.router.lifespan_context(app2),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app2),
            base_url="http://testserver",
        ) as client,
    ):
        resp = await client.get("/api/v1/fx/latest")
        assert resp.status_code == 200
        body = _as_dict(resp.json())
        assert body["base_currency"] == "PLN"
        rates = [_as_dict(item) for item in _as_list(body["rates"])]
        by_pair = {str(item["pair"]): item for item in rates}
        assert set(by_pair.keys()) == {"USD/PLN", "EUR/PLN"}

        usd = by_pair["USD/PLN"]
        assert _assert_plain_decimal_str(usd["rate"]) == Decimal("4.04120000")
        assert usd["base_currency"] == "USD"
        assert usd["quote_currency"] == "PLN"
        assert usd["source"] == "nbp"
        assert isinstance(usd["timestamp"], int)
        assert usd["is_stale"] is False

        eur = by_pair["EUR/PLN"]
        assert _assert_plain_decimal_str(eur["rate"]) == Decimal("4.26850000")
        assert eur["is_stale"] is True


@pytest.mark.asyncio
async def test_demo_portfolio_summary_end_to_end_real_db(
    migrated_timescaledb_url: str,
    settings_factory: Callable[..., Settings],
) -> None:
    engine = create_db_engine(migrated_timescaledb_url)
    try:
        market_repo = MarketRepo(engine)
        fx_repo = FxRepo(engine)
        now_utc = datetime.now(UTC).replace(microsecond=0)
        today_midnight = now_utc.replace(hour=0, minute=0, second=0, microsecond=0)

        # Seed 6 days of FX history + latest USD/PLN within 96h
        fx_rows = [
            FxRateUpsertRow(
                time=today_midnight - timedelta(days=day_offset),
                pair="USD/PLN",
                rate=Decimal("4.0200") + Decimal(day_offset) * Decimal("0.0050"),
                source="nbp",
            )
            for day_offset in range(6)
        ]
        fx_rows.append(
            FxRateUpsertRow(
                time=now_utc - timedelta(hours=2),
                pair="USD/PLN",
                rate=Decimal("4.0412"),
                source="nbp",
            )
        )
        await fx_repo.upsert_fx_rates(fx_rows)

        # Seed daily history for all 6 symbols (latest 1d bar 48h ago -> fresh for equity <96h)
        symbol_base_prices = {
            "SPY": Decimal("589.10"),
            "AAPL": Decimal("228.40"),
            "MSFT": Decimal("435.00"),
            "NVDA": Decimal("138.00"),
            "BTCUSDT": Decimal("95000.00"),
            "ETHUSDT": Decimal("3300.00"),
        }
        daily_rows: list[CandleUpsertRow] = []
        for sym, px in symbol_base_prices.items():
            for day_offset in range(1, 6):
                adj = Decimal(day_offset - 2) * Decimal("1.50")
                bar_px = px + adj
                daily_rows.append(
                    CandleUpsertRow(
                        time=today_midnight - timedelta(days=day_offset),
                        symbol=sym,
                        open=bar_px,
                        high=bar_px + Decimal("2.00"),
                        low=bar_px - Decimal("2.00"),
                        close=bar_px,
                        volume=Decimal("1000.00"),
                        is_closed=True,
                    )
                )
        await market_repo.upsert_candles_1d(daily_rows)

        # Seed 1m candles for crypto: BTCUSDT fresh (5s ago), ETHUSDT stale (30s ago > 15s)
        await market_repo.upsert_candles_1m(
            [
                CandleUpsertRow(
                    time=now_utc - timedelta(seconds=5),
                    symbol="BTCUSDT",
                    open=Decimal("94950.00"),
                    high=Decimal("95050.00"),
                    low=Decimal("94900.00"),
                    close=Decimal("95000.00"),
                    volume=Decimal("1.50"),
                    is_closed=False,
                ),
                CandleUpsertRow(
                    time=now_utc - timedelta(seconds=30),
                    symbol="ETHUSDT",
                    open=Decimal("3290.00"),
                    high=Decimal("3310.00"),
                    low=Decimal("3280.00"),
                    close=Decimal("3300.00"),
                    volume=Decimal("4.20"),
                    is_closed=True,
                ),
            ]
        )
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
        resp = await client.get("/api/v1/portfolio/demo/summary")
        assert resp.status_code == 200
        body = _as_dict(resp.json())

        assert body["portfolio_id"] == "00000000-0000-4000-8000-000000000001"
        assert body["base_currency"] == "PLN"
        assert isinstance(body["as_of"], int)
        assert body["has_stale_prices"] is True

        total_val = _assert_plain_decimal_str(body["total_value_base"])
        total_cost = _assert_plain_decimal_str(body["total_cost_basis_base"])
        total_fees = _assert_plain_decimal_str(body["total_fees_base"])
        total_pnl = _assert_plain_decimal_str(body["total_pnl_base"])
        asset_pnl = _assert_plain_decimal_str(body["asset_pnl_base"])
        fx_impact = _assert_plain_decimal_str(body["fx_impact_base"])
        _assert_plain_decimal_str(body["total_pnl_pct"])

        assert asset_pnl + fx_impact - total_fees == total_pnl
        assert total_val - total_cost - total_fees == total_pnl

        max_dd = _assert_plain_decimal_str(body["max_drawdown_pct"])
        ann_vol = _assert_plain_decimal_str(body["annualized_volatility_pct"])
        assert max_dd <= Decimal("0.00")
        assert ann_vol >= Decimal("0.00")

        positions = [_as_dict(item) for item in _as_list(body["positions"])]
        assert len(positions) == 6

        market_values = [_assert_plain_decimal_str(p["market_value_base"]) for p in positions]
        assert market_values == sorted(market_values, reverse=True)

        weights_sum = sum(_assert_plain_decimal_str(p["weight_pct"]) for p in positions)
        assert abs(weights_sum - Decimal("100.00")) <= Decimal("0.05")

        by_symbol = {str(p["symbol"]): p for p in positions}
        assert set(by_symbol.keys()) == {"SPY", "AAPL", "MSFT", "NVDA", "BTCUSDT", "ETHUSDT"}

        for sym in ("SPY", "AAPL", "MSFT", "NVDA", "BTCUSDT"):
            assert by_symbol[sym]["price_is_stale"] is False
        assert by_symbol["ETHUSDT"]["price_is_stale"] is True

        for pos in positions:
            p_mv = _assert_plain_decimal_str(pos["market_value_base"])
            p_cb = _assert_plain_decimal_str(pos["cost_basis_base"])
            p_fee = _assert_plain_decimal_str(pos["fees_base"])
            p_apnl = _assert_plain_decimal_str(pos["asset_pnl_base"])
            p_fx = _assert_plain_decimal_str(pos["fx_impact_base"])
            p_tpnl = _assert_plain_decimal_str(pos["total_pnl_base"])
            assert p_apnl + p_fx - p_fee == p_tpnl
            assert p_mv - p_cb - p_fee == p_tpnl


@pytest.mark.asyncio
async def test_portfolio_summary_error_contracts(
    migrated_timescaledb_url: str,
    settings_factory: Callable[..., Settings],
) -> None:
    app = create_app(settings=settings_factory(enable_market_workers=False))
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client,
    ):
        # 1. No FX rate in fx_rates -> 503 ERR_FX_RATE_UNAVAILABLE
        fx_err = await client.get("/api/v1/portfolio/demo/summary")
        assert fx_err.status_code == 503
        fx_body = _as_dict(fx_err.json())
        assert fx_body["error_code"] == "ERR_FX_RATE_UNAVAILABLE"
        assert _as_dict(fx_body["meta"])["pair"] == "USD/PLN"
        assert "detail" not in fx_body

        # 2. Seed USD/PLN FX rate, leave SPY without candles -> 503 ERR_MARKET_DATA_UNAVAILABLE
        engine = create_db_engine(migrated_timescaledb_url)
        try:
            fx_repo = FxRepo(engine)
            market_repo = MarketRepo(engine)
            now_utc = datetime.now(UTC).replace(microsecond=0)
            await fx_repo.upsert_fx_rates(
                [
                    FxRateUpsertRow(
                        time=now_utc,
                        pair="USD/PLN",
                        rate=Decimal("4.0412"),
                        source="nbp",
                    )
                ]
            )
            await market_repo.upsert_candles_1d(
                [
                    CandleUpsertRow(
                        time=now_utc,
                        symbol=sym,
                        open=Decimal("100"),
                        high=Decimal("101"),
                        low=Decimal("99"),
                        close=Decimal("100"),
                        volume=Decimal("100"),
                        is_closed=True,
                    )
                    for sym in ("AAPL", "MSFT", "NVDA", "BTCUSDT", "ETHUSDT")
                ]
            )
        finally:
            await engine.dispose()

        mkt_err = await client.get("/api/v1/portfolio/demo/summary")
        assert mkt_err.status_code == 503
        mkt_body = _as_dict(mkt_err.json())
        assert mkt_body["error_code"] == "ERR_MARKET_DATA_UNAVAILABLE"
        assert _as_dict(mkt_body["meta"])["symbols"] == ["SPY"]
        assert "detail" not in mkt_body

        # 3. No demo portfolio -> 404 ERR_PORTFOLIO_NOT_FOUND
        engine = create_db_engine(migrated_timescaledb_url)
        try:
            async with engine.begin() as conn:
                await conn.execute(
                    text(
                        "UPDATE portfolios SET is_demo = FALSE "
                        "WHERE id = '00000000-0000-4000-8000-000000000001'"
                    )
                )

            not_found_err = await client.get("/api/v1/portfolio/demo/summary")
            assert not_found_err.status_code == 404
            nf_body = _as_dict(not_found_err.json())
            assert nf_body["error_code"] == "ERR_PORTFOLIO_NOT_FOUND"
            assert _as_dict(nf_body["meta"])["portfolio"] == "demo"
            assert "detail" not in nf_body
        finally:
            async with engine.begin() as conn:
                await conn.execute(
                    text(
                        "UPDATE portfolios SET is_demo = TRUE "
                        "WHERE id = '00000000-0000-4000-8000-000000000001'"
                    )
                )
            await engine.dispose()


@pytest.mark.asyncio
async def test_daily_candle_merge_1d_and_cagg_without_double_counting(
    migrated_timescaledb_url: str,
) -> None:
    engine = create_db_engine(migrated_timescaledb_url)
    try:
        repo = MarketRepo(engine)
        today_start = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
        old_day = today_start - timedelta(days=120)  # Beyond 90d 1m retention window

        await repo.upsert_candles_1d(
            [
                CandleUpsertRow(
                    time=old_day,
                    symbol="SPY",
                    open=Decimal("520.00"),
                    high=Decimal("525.00"),
                    low=Decimal("518.00"),
                    close=Decimal("524.00"),
                    volume=Decimal("4000000.00"),
                    is_closed=True,
                ),
                CandleUpsertRow(
                    time=today_start,
                    symbol="SPY",
                    open=Decimal("580.00"),
                    high=Decimal("585.00"),
                    low=Decimal("579.00"),
                    close=Decimal("584.00"),
                    volume=Decimal("3000000.00"),
                    is_closed=True,
                ),
            ]
        )

        # Open intraday 1m bars for today must take precedence in merged 1d without summing volumes
        await repo.upsert_candles_1m(
            [
                CandleUpsertRow(
                    time=today_start + timedelta(minutes=1),
                    symbol="SPY",
                    open=Decimal("586.00"),
                    high=Decimal("588.00"),
                    low=Decimal("585.50"),
                    close=Decimal("587.25"),
                    volume=Decimal("125.00"),
                    is_closed=False,
                )
            ]
        )

        merged = await repo.get_candles("SPY", "1d", limit=10)
        assert len(merged) == 2
        assert merged[0].time == int(old_day.timestamp())
        assert merged[0].close == Decimal("524.00000000")
        assert merged[1].time == int(today_start.timestamp())
        assert merged[1].close == Decimal("587.25000000")
        assert merged[1].volume == Decimal("125.00000000")
        assert merged[1].is_closed is False
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_nbp_fx_worker_mocked_http_parsing_404_and_malformed(
    migrated_timescaledb_url: str,
    settings_factory: Callable[..., Settings],
) -> None:
    raw_payload = json.dumps(
        {
            "table": "A",
            "currency": "dolar amerykański",
            "code": "USD",
            "rates": [
                {"no": "240/A/NBP/2026", "effectiveDate": "2026-12-17", "mid": 4.0315},
                {"no": "bad", "effectiveDate": "not-a-date", "mid": 4.01},
                {"no": "zero", "effectiveDate": "2026-12-16", "mid": 0},
                {"no": "241/A/NBP/2026", "effectiveDate": "2026-12-18", "mid": "4.0412"},
            ],
        }
    )
    parsed = parse_nbp_rates_payload(raw_payload, "usd")
    assert len(parsed) == 2
    assert parsed[0].pair == "USD/PLN"
    assert parsed[0].rate == Decimal("4.0315")
    assert parsed[0].time == datetime(2026, 12, 17, 0, 0, 0, tzinfo=UTC)
    assert parsed[1].rate == Decimal("4.0412")
    assert parsed[1].source == "nbp"

    requested_urls: list[str] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        requested_urls.append(str(request.url))
        if "/EUR/" in str(request.url):
            return httpx.Response(404, text="404 NotFound")
        return httpx.Response(200, text=raw_payload)

    settings = settings_factory(enable_market_workers=False)
    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as client:
        usd_rows = await fetch_nbp_rates(client, settings, "USD", 180)
        eur_rows = await fetch_nbp_rates(client, settings, "EUR", 180)

    assert len(usd_rows) == 2
    assert eur_rows == []
    assert any("/rates/A/USD/last/180/?format=json" in u for u in requested_urls)
    assert any("/rates/A/EUR/last/180/?format=json" in u for u in requested_urls)

    engine = create_db_engine(migrated_timescaledb_url)
    try:
        fx_repo = FxRepo(engine)
        await fx_repo.upsert_fx_rates(usd_rows)
        stored = await fx_repo.get_latest_fx_rates(["USD/PLN"])
        assert len(stored) == 1
        assert stored[0].rate == Decimal("4.04120000")

        # Verify NbpFxWorker clean shutdown
        worker = NbpFxWorker(settings=settings, fx_repo=fx_repo)
        stop_event = asyncio.Event()
        stop_event.set()
        await worker.backfill_and_poll(stop_event)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_yahoo_equity_provider_user_agent_and_stooq_fallback(
    settings_factory: Callable[..., Settings],
) -> None:
    settings = settings_factory(enable_market_workers=False)
    captured_headers: list[dict[str, str]] = []

    valid_yahoo_payload = json.dumps(
        {
            "chart": {
                "result": [
                    {
                        "timestamp": [1797163200, 1797249600],
                        "indicators": {
                            "quote": [
                                {
                                    "open": [585.10, None],
                                    "high": [590.25, 591.00],
                                    "low": [584.00, 588.00],
                                    "close": [589.10, 590.00],
                                    "volume": [1234567, 0],
                                }
                            ]
                        },
                    }
                ],
                "error": None,
            }
        }
    )
    today_str = datetime.now(UTC).date().isoformat()
    stooq_csv = (
        f"Date,Open,High,Low,Close,Volume\n{today_str},136.50,139.20,135.80,138.00,45000000\n"
    )

    def _yahoo_ok_handler(request: httpx.Request) -> httpx.Response:
        captured_headers.append(dict(request.headers))
        return httpx.Response(200, text=valid_yahoo_payload)

    async with httpx.AsyncClient(transport=httpx.MockTransport(_yahoo_ok_handler)) as client:
        yahoo = YahooEquityFeedProvider(client=client, settings=settings)
        rows = await yahoo.fetch_daily_candles("SPY", range_str="6mo")

    assert len(rows) == 1
    assert rows[0].symbol == "SPY"
    assert rows[0].close == Decimal("589.1")
    assert rows[0].time.hour == 0 and rows[0].time.minute == 0
    assert captured_headers[0]["user-agent"] == settings.yahoo_user_agent
    assert captured_headers[0]["accept"] == "application/json"

    # Fallback on HTTP 429, network error, and malformed/empty chart response
    for mode in ("429", "network_error", "empty_chart"):

        def _fallback_handler(request: httpx.Request, m: str = mode) -> httpx.Response:
            url = str(request.url)
            if "stooq.com" in url:
                return httpx.Response(200, text=stooq_csv)
            if m == "429":
                return httpx.Response(429, text="Too Many Requests")
            if m == "network_error":
                raise httpx.ConnectError("connection reset", request=request)
            return httpx.Response(200, text=json.dumps({"chart": {"result": [], "error": None}}))

        async with httpx.AsyncClient(transport=httpx.MockTransport(_fallback_handler)) as client:
            fallback_provider = FallbackEquityFeedProvider(
                primary=YahooEquityFeedProvider(client=client, settings=settings),
                secondary=StooqEquityFeedProvider(client=client, settings=settings),
            )
            daily = await fallback_provider.fetch_daily_candles("NVDA", range_str="6mo")
            intraday = await fallback_provider.fetch_1m_candles("NVDA", range_str="5d")

        assert len(daily) == 1
        assert daily[0].symbol == "NVDA"
        assert daily[0].close == Decimal("138.00")
        assert intraday == []

    # Stooq "No data" returns empty list cleanly
    def _stooq_no_data(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="No data")

    async with httpx.AsyncClient(transport=httpx.MockTransport(_stooq_no_data)) as client:
        stooq = StooqEquityFeedProvider(client=client, settings=settings)
        assert await stooq.fetch_daily_candles("NVDA") == []


def test_market_ws_hub_equity_96h_vs_crypto_15s_staleness(
    settings_factory: Callable[..., Settings],
) -> None:
    settings = settings_factory(
        enable_market_workers=False,
        feed_stale_threshold_seconds=15.0,
    )
    hub = MarketWsHub(redis_client=MagicMock(), settings=settings)

    now_unix = int(datetime.now(UTC).timestamp())
    # 72h old bar for equity SPY -> still LIVE (< 96h)
    hub._handle_pubsub_message(
        "market:kline:SPY",
        json.dumps(
            {
                "type": "candle",
                "symbol": "SPY",
                "interval": "1m",
                "status": "LIVE",
                "server_time": now_unix,
                "candle": {
                    "time": now_unix - 72 * 3600,
                    "open": "580",
                    "high": "581",
                    "low": "579",
                    "close": "580",
                    "volume": "10",
                    "is_closed": True,
                },
            }
        ),
    )
    assert hub.get_status("SPY") == "LIVE"

    # 97h old bar for equity SPY -> STALE (> 96h)
    hub._handle_pubsub_message(
        "market:kline:SPY",
        json.dumps(
            {
                "type": "candle",
                "symbol": "SPY",
                "interval": "1m",
                "status": "STALE",
                "server_time": now_unix,
                "candle": {
                    "time": now_unix - 97 * 3600,
                    "open": "580",
                    "high": "581",
                    "low": "579",
                    "close": "580",
                    "volume": "10",
                    "is_closed": True,
                },
            }
        ),
    )
    assert hub.get_status("SPY") == "STALE"
