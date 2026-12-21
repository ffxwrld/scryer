from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, cast
from uuid import UUID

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
from scryer.services.fx_repo import FxRateUpsertRow, FxRepo
from scryer.services.market_repo import CandleUpsertRow, MarketRepo
from scryer.workers.equity_feed import EquityFeedWorker

BACKEND_ROOT = Path(__file__).resolve().parent.parent
DEMO_PORTFOLIO_ID = "00000000-0000-4000-8000-000000000001"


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


async def _seed_demo_market_and_fx(pg_url: str) -> None:
    engine = create_db_engine(pg_url)
    try:
        market_repo = MarketRepo(engine)
        fx_repo = FxRepo(engine)
        now_utc = datetime.now(UTC).replace(microsecond=0)
        today_midnight = now_utc.replace(hour=0, minute=0, second=0, microsecond=0)

        fx_rows = [
            FxRateUpsertRow(
                time=today_midnight - timedelta(days=day_offset),
                pair="USD/PLN",
                rate=Decimal("4.0000") + Decimal(day_offset) * Decimal("0.0100"),
                source="nbp",
            )
            for day_offset in range(10)
        ]
        fx_rows.append(
            FxRateUpsertRow(
                time=now_utc - timedelta(hours=1),
                pair="USD/PLN",
                rate=Decimal("4.0500"),
                source="nbp",
            )
        )
        await fx_repo.upsert_fx_rates(fx_rows)

        symbol_bases = {
            "SPY": (Decimal("580.00"), Decimal("2.50")),
            "AAPL": (Decimal("225.00"), Decimal("1.80")),
            "MSFT": (Decimal("430.00"), Decimal("-1.40")),
            "NVDA": (Decimal("135.00"), Decimal("3.10")),
            "BTCUSDT": (Decimal("92000.00"), Decimal("450.00")),
            "ETHUSDT": (Decimal("3200.00"), Decimal("-28.00")),
        }
        daily_rows: list[CandleUpsertRow] = []
        for sym, (base_px, step) in symbol_bases.items():
            for day_offset in range(1, 10):
                px = base_px + (Decimal(10 - day_offset) * step) + Decimal((day_offset % 3) - 1)
                daily_rows.append(
                    CandleUpsertRow(
                        time=today_midnight - timedelta(days=day_offset),
                        symbol=sym,
                        open=px,
                        high=px + Decimal("2.00"),
                        low=px - Decimal("2.00"),
                        close=px,
                        volume=Decimal("10000.00"),
                        is_closed=True,
                    )
                )
        await market_repo.upsert_candles_1d(daily_rows)

        await market_repo.upsert_candles_1m(
            [
                CandleUpsertRow(
                    time=now_utc - timedelta(seconds=5),
                    symbol="BTCUSDT",
                    open=Decimal("94900.00"),
                    high=Decimal("95100.00"),
                    low=Decimal("94800.00"),
                    close=Decimal("95000.00"),
                    volume=Decimal("2.00"),
                    is_closed=False,
                ),
                CandleUpsertRow(
                    time=now_utc - timedelta(seconds=5),
                    symbol="ETHUSDT",
                    open=Decimal("3290.00"),
                    high=Decimal("3310.00"),
                    low=Decimal("3280.00"),
                    close=Decimal("3300.00"),
                    volume=Decimal("5.00"),
                    is_closed=False,
                ),
            ]
        )
    finally:
        await engine.dispose()


@pytest.fixture(autouse=True)
async def _clean_v2a_state(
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
            await conn.execute(
                text("DELETE FROM portfolio_transactions WHERE portfolio_id != :id"),
                {"id": DEMO_PORTFOLIO_ID},
            )
            await conn.execute(
                text("DELETE FROM portfolios WHERE id != :id"),
                {"id": DEMO_PORTFOLIO_ID},
            )
            await conn.execute(
                text(
                    "DELETE FROM instruments "
                    "WHERE symbol NOT IN ('SPY', 'AAPL', 'MSFT', 'NVDA', 'BTCUSDT', 'ETHUSDT')"
                )
            )
        await redis_client.flushdb()
        yield
    finally:
        await redis_client.aclose()
        await engine.dispose()


@pytest.mark.asyncio
async def test_migration_0003_upgrade_downgrade_upgrade_roundtrip(
    migrated_timescaledb_url: str,
) -> None:
    engine = create_db_engine(migrated_timescaledb_url)
    try:
        async with engine.connect() as conn:
            cols = {
                row.column_name
                for row in (
                    await conn.execute(
                        text(
                            "SELECT column_name FROM information_schema.columns "
                            "WHERE table_schema = 'public' AND table_name = 'portfolios'"
                        )
                    )
                ).all()
            }
            assert {"source_broker", "target_weights"}.issubset(cols)

        # Verify CHECK constraint rejects unknown source_broker values
        with pytest.raises(IntegrityError):
            async with engine.begin() as conn:
                await conn.execute(
                    text(
                        "INSERT INTO portfolios (name, base_currency, is_demo, source_broker) "
                        "VALUES ('Bad Broker', 'PLN', FALSE, 'robinhood')"
                    )
                )

        try:
            await asyncio.to_thread(
                _run_alembic_command,
                migrated_timescaledb_url,
                "downgrade",
                "0002_fx_and_portfolio",
            )
            async with engine.connect() as conn:
                cols_after_down = {
                    row.column_name
                    for row in (
                        await conn.execute(
                            text(
                                "SELECT column_name FROM information_schema.columns "
                                "WHERE table_schema = 'public' AND table_name = 'portfolios'"
                            )
                        )
                    ).all()
                }
                assert "source_broker" not in cols_after_down
                assert "target_weights" not in cols_after_down
        finally:
            await asyncio.to_thread(
                _run_alembic_command,
                migrated_timescaledb_url,
                "upgrade",
                "head",
            )

        async with engine.connect() as conn:
            cols_after_up = {
                row.column_name
                for row in (
                    await conn.execute(
                        text(
                            "SELECT column_name FROM information_schema.columns "
                            "WHERE table_schema = 'public' AND table_name = 'portfolios'"
                        )
                    )
                ).all()
            }
            assert {"source_broker", "target_weights"}.issubset(cols_after_up)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_portfolios_list_summary_risk_cache_stress_and_rebalance_e2e(
    migrated_timescaledb_url: str,
    redis_test_url: str,
    settings_factory: Callable[..., Settings],
) -> None:
    await _seed_demo_market_and_fx(migrated_timescaledb_url)
    app = create_app(settings=settings_factory(enable_market_workers=False))
    redis_client = aioredis.from_url(redis_test_url, decode_responses=True)

    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://testserver",
            ) as client,
        ):
            # 1. GET /api/v1/portfolios + preserved /demo/summary + /{id}/summary
            list_resp = await client.get("/api/v1/portfolios")
            assert list_resp.status_code == 200
            list_body = _as_dict(list_resp.json())
            portfolios = [_as_dict(p) for p in _as_list(list_body["portfolios"])]
            assert len(portfolios) == 1
            assert portfolios[0]["id"] == DEMO_PORTFOLIO_ID
            assert portfolios[0]["is_demo"] is True
            assert portfolios[0]["source_broker"] == "demo"
            assert portfolios[0]["transaction_count"] == 6

            demo_summary_resp = await client.get("/api/v1/portfolio/demo/summary")
            by_id_summary_resp = await client.get(f"/api/v1/portfolio/{DEMO_PORTFOLIO_ID}/summary")
            assert demo_summary_resp.status_code == 200
            assert by_id_summary_resp.status_code == 200
            assert (
                _as_dict(demo_summary_resp.json())["total_value_base"]
                == _as_dict(by_id_summary_resp.json())["total_value_base"]
            )

            missing_id = "00000000-0000-4000-8000-999999999999"
            not_found_summary = await client.get(f"/api/v1/portfolio/{missing_id}/summary")
            assert not_found_summary.status_code == 404
            assert _as_dict(not_found_summary.json())["error_code"] == "ERR_PORTFOLIO_NOT_FOUND"

            # 2. GET /api/v1/portfolio/{id}/risk?seed=42 -> cache_hit False then True with TTL > 0
            risk_1 = await client.get(
                f"/api/v1/portfolio/{DEMO_PORTFOLIO_ID}/risk",
                params={"seed": 42},
            )
            assert risk_1.status_code == 200
            r1_body = _as_dict(risk_1.json())
            assert r1_body["cache_hit"] is False
            assert r1_body["monte_carlo_seed"] == 42
            assert r1_body["monte_carlo_simulations"] == 10000
            assert r1_body["benchmark_symbol"] == "SPY"
            assert r1_body["observation_days"] >= 2
            _assert_plain_decimal_str(r1_body["risk_free_rate_annual_pct"])
            mc95 = _assert_plain_decimal_str(r1_body["monte_carlo_var_95_pct"])
            mc99 = _assert_plain_decimal_str(r1_body["monte_carlo_var_99_pct"])
            assert mc99 >= mc95 >= Decimal("0.00")
            assert _assert_plain_decimal_str(r1_body["max_drawdown_pct"]) <= Decimal("0.00")

            cache_key = f"scryer:risk:{DEMO_PORTFOLIO_ID}:seed=42"
            ttl = await redis_client.ttl(cache_key)
            assert 0 < ttl <= 60

            risk_2 = await client.get(
                f"/api/v1/portfolio/{DEMO_PORTFOLIO_ID}/risk",
                params={"seed": 42},
            )
            assert risk_2.status_code == 200
            r2_body = _as_dict(risk_2.json())
            assert r2_body["cache_hit"] is True
            assert r2_body["monte_carlo_var_95_pct"] == r1_body["monte_carlo_var_95_pct"]
            assert r2_body["monte_carlo_var_99_pct"] == r1_body["monte_carlo_var_99_pct"]
            assert r2_body["correlation_matrix"] == r1_body["correlation_matrix"]

            # Flush Redis and re-query with seed=42 -> bit-for-bit deterministic MC VaR
            await redis_client.flushdb()
            risk_3 = await client.get(
                f"/api/v1/portfolio/{DEMO_PORTFOLIO_ID}/risk",
                params={"seed": 42},
            )
            assert risk_3.status_code == 200
            r3_body = _as_dict(risk_3.json())
            assert r3_body["cache_hit"] is False
            assert r3_body["monte_carlo_var_95_base"] == r1_body["monte_carlo_var_95_base"]
            assert r3_body["monte_carlo_var_99_base"] == r1_body["monte_carlo_var_99_base"]

            risk_missing = await client.get(f"/api/v1/portfolio/{missing_id}/risk")
            assert risk_missing.status_code == 404
            assert _as_dict(risk_missing.json())["error_code"] == "ERR_PORTFOLIO_NOT_FOUND"

            # 3. POST /api/v1/portfolio/{id}/stress-test (gfc_2008 + custom + invalid)
            stress_gfc = await client.post(
                f"/api/v1/portfolio/{DEMO_PORTFOLIO_ID}/stress-test",
                json={"scenario": "gfc_2008", "custom_shocks": None},
            )
            assert stress_gfc.status_code == 200
            sg_body = _as_dict(stress_gfc.json())
            assert sg_body["scenario"] == "gfc_2008"
            assert _as_dict(sg_body["applied_shocks"]) == {
                "equity_shock_pct": "-50.00",
                "crypto_shock_pct": "-70.00",
                "fx_usd_pln_shock_pct": "25.00",
            }
            tot_curr = _assert_plain_decimal_str(sg_body["current_total_value_base"])
            tot_stressed = _assert_plain_decimal_str(sg_body["stressed_total_value_base"])
            tot_asset = _assert_plain_decimal_str(sg_body["asset_shock_impact_base"])
            tot_fx = _assert_plain_decimal_str(sg_body["fx_shock_impact_base"])
            tot_impact = _assert_plain_decimal_str(sg_body["total_impact_base"])
            assert tot_asset + tot_fx == tot_impact
            assert tot_stressed - tot_curr == tot_impact

            for pos_raw in _as_list(sg_body["positions"]):
                pos = _as_dict(pos_raw)
                p_asset = _assert_plain_decimal_str(pos["asset_shock_impact_base"])
                p_fx = _assert_plain_decimal_str(pos["fx_shock_impact_base"])
                p_tot = _assert_plain_decimal_str(pos["total_impact_base"])
                p_curr = _assert_plain_decimal_str(pos["current_value_base"])
                p_str = _assert_plain_decimal_str(pos["stressed_value_base"])
                assert p_asset + p_fx == p_tot
                assert p_str - p_curr == p_tot

            stress_custom = await client.post(
                f"/api/v1/portfolio/{DEMO_PORTFOLIO_ID}/stress-test",
                json={
                    "scenario": "custom",
                    "custom_shocks": {
                        "equity_shock_pct": "-30.00",
                        "crypto_shock_pct": "-55.00",
                        "fx_usd_pln_shock_pct": "12.00",
                    },
                },
            )
            assert stress_custom.status_code == 200
            sc_body = _as_dict(stress_custom.json())
            assert _assert_plain_decimal_str(
                sc_body["asset_shock_impact_base"]
            ) + _assert_plain_decimal_str(
                sc_body["fx_shock_impact_base"]
            ) == _assert_plain_decimal_str(sc_body["total_impact_base"])

            stress_bad = await client.post(
                f"/api/v1/portfolio/{DEMO_PORTFOLIO_ID}/stress-test",
                json={
                    "scenario": "custom",
                    "custom_shocks": {
                        "equity_shock_pct": "-101.00",
                        "crypto_shock_pct": "-50.00",
                        "fx_usd_pln_shock_pct": "0.00",
                    },
                },
            )
            assert stress_bad.status_code == 422
            assert _as_dict(stress_bad.json())["error_code"] == "ERR_STRESS_INVALID_CUSTOM_SHOCKS"

            # 4. POST /api/v1/portfolio/{id}/rebalance
            reb_ok = await client.post(
                f"/api/v1/portfolio/{DEMO_PORTFOLIO_ID}/rebalance",
                json={
                    "new_deposit_base": "10000.00",
                    "target_weights": {
                        "SPY": "40.00",
                        "AAPL": "15.00",
                        "MSFT": "15.00",
                        "NVDA": "15.00",
                        "BTCUSDT": "10.00",
                        "ETHUSDT": "5.00",
                    },
                },
            )
            assert reb_ok.status_code == 200
            reb_body = _as_dict(reb_ok.json())
            assert reb_body["tax_events_count"] == 0
            assert _assert_plain_decimal_str(reb_body["allocated_total_base"]) == Decimal(
                "10000.00"
            )
            buy_sum = Decimal("0.00")
            for alloc_raw in _as_list(reb_body["allocations"]):
                alloc = _as_dict(alloc_raw)
                buy = _assert_plain_decimal_str(alloc["buy_amount_base"])
                assert buy >= Decimal("0.00")
                buy_sum += buy
            assert buy_sum == Decimal("10000.00")

            reb_bad_weights = await client.post(
                f"/api/v1/portfolio/{DEMO_PORTFOLIO_ID}/rebalance",
                json={
                    "new_deposit_base": "1000.00",
                    "target_weights": {"SPY": "50.00", "AAPL": "40.00"},
                },
            )
            assert reb_bad_weights.status_code == 422
            assert _as_dict(reb_bad_weights.json())["error_code"] == "ERR_REBALANCE_INVALID_WEIGHTS"

            reb_bad_deposit = await client.post(
                f"/api/v1/portfolio/{DEMO_PORTFOLIO_ID}/rebalance",
                json={
                    "new_deposit_base": "0.001",
                    "target_weights": {"SPY": "100.00"},
                },
            )
            assert reb_bad_deposit.status_code == 422
            assert _as_dict(reb_bad_deposit.json())["error_code"] == "ERR_REBALANCE_INVALID_DEPOSIT"
    finally:
        await redis_client.aclose()


@pytest.mark.asyncio
async def test_demo_summary_preserved_503_without_candles(
    migrated_timescaledb_url: str,
    settings_factory: Callable[..., Settings],
) -> None:
    engine = create_db_engine(migrated_timescaledb_url)
    try:
        fx_repo = FxRepo(engine)
        await fx_repo.upsert_fx_rates(
            [
                FxRateUpsertRow(
                    time=datetime.now(UTC),
                    pair="USD/PLN",
                    rate=Decimal("4.0500"),
                    source="nbp",
                )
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
        assert resp.status_code == 503
        assert _as_dict(resp.json())["error_code"] == "ERR_MARKET_DATA_UNAVAILABLE"


@pytest.mark.asyncio
async def test_csv_import_e2e_limits_injection_dry_run_commit_and_stale_fallback(
    migrated_timescaledb_url: str,
    settings_factory: Callable[..., Settings],
) -> None:
    await _seed_demo_market_and_fx(migrated_timescaledb_url)
    app = create_app(settings=settings_factory(enable_market_workers=False))

    valid_xtb_csv = (
        "\ufeffSymbol;Type;Volume;Open price;Open time;Commission\n"
        "SPY.US;Kupno;2;580,00;2026-12-15 14:30:00;0,00\n"
        "TSLA.US;Kupno;4;410,50;2026-12-16 15:00:00;5,00\n"
    ).encode("utf-8")

    injection_csv = (
        b"Symbol,Type,Volume,Open price,Open time\n"
        b"=CMD|' /C calc'!A0,Buy,1,100.00,2026-12-15 10:00:00\n"
    )

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client,
    ):
        # 1. > 2 MB streaming rejection -> 413 ERR_CSV_FILE_TOO_LARGE
        oversize_payload = b"a" * (2_097_152 + 128)
        too_large_resp = await client.post(
            "/api/v1/portfolio/import/csv",
            data={"broker": "xtb", "portfolio_name": "Too Large", "dry_run": "true"},
            files={"file": ("big.csv", oversize_payload, "text/csv")},
        )
        assert too_large_resp.status_code == 413
        assert _as_dict(too_large_resp.json())["error_code"] == "ERR_CSV_FILE_TOO_LARGE"

        # 2. Formula injection in portfolio_name -> 422 ERR_CSV_FORMULA_INJECTION
        for bad_portfolio_name in ("=SUM(1,2)", "\n=1+1", "\x0b=1+1", "\u00a0=1+1"):
            bad_name_resp = await client.post(
                "/api/v1/portfolio/import/csv",
                data={"broker": "xtb", "portfolio_name": bad_portfolio_name, "dry_run": "true"},
                files={"file": ("ok.csv", valid_xtb_csv, "text/csv")},
            )
            assert bad_name_resp.status_code == 422
            assert _as_dict(bad_name_resp.json())["error_code"] == "ERR_CSV_FORMULA_INJECTION"

        # 3. Formula injection in CSV row -> dry_run preview error, dry_run=false aborted
        inj_dry = await client.post(
            "/api/v1/portfolio/import/csv",
            data={"broker": "xtb", "portfolio_name": "Inj Test", "dry_run": "true"},
            files={"file": ("inj.csv", injection_csv, "text/csv")},
        )
        assert inj_dry.status_code == 200
        inj_body = _as_dict(inj_dry.json())
        assert inj_body["error_rows"] == 1
        assert (
            _as_dict(_as_list(inj_body["errors"])[0])["error_code"] == "ERR_CSV_FORMULA_INJECTION"
        )

        inj_commit = await client.post(
            "/api/v1/portfolio/import/csv",
            data={"broker": "xtb", "portfolio_name": "Inj Test", "dry_run": "false"},
            files={"file": ("inj.csv", injection_csv, "text/csv")},
        )
        assert inj_commit.status_code == 422
        assert _as_dict(inj_commit.json())["error_code"] == "ERR_CSV_VALIDATION_FAILED"

        # 4. dry_run=true writes nothing to DB
        dry_resp = await client.post(
            "/api/v1/portfolio/import/csv",
            data={"broker": "xtb", "portfolio_name": "XTB IKE 2026", "dry_run": "true"},
            files={"file": ("xtb.csv", valid_xtb_csv, "text/csv")},
        )
        assert dry_resp.status_code == 200
        dry_body = _as_dict(dry_resp.json())
        assert dry_body["dry_run"] is True
        assert dry_body["portfolio_id"] is None
        assert dry_body["valid_rows"] == 2
        assert dry_body["error_rows"] == 0
        assert dry_body["new_instruments"] == ["TSLA"]

        portfolios_after_dry = _as_list(
            _as_dict((await client.get("/api/v1/portfolios")).json())["portfolios"]
        )
        assert len(portfolios_after_dry) == 1

        # 5. dry_run=false creates portfolio & new instrument TSLA atomically
        commit_resp = await client.post(
            "/api/v1/portfolio/import/csv",
            data={"broker": "xtb", "portfolio_name": "XTB IKE 2026", "dry_run": "false"},
            files={"file": ("xtb.csv", valid_xtb_csv, "text/csv")},
        )
        assert commit_resp.status_code == 200
        commit_body = _as_dict(commit_resp.json())
        assert commit_body["dry_run"] is False
        new_id = str(commit_body["portfolio_id"])
        UUID(new_id)

        # Appears in /portfolios (Demo first, imported after)
        list_after = [
            _as_dict(p)
            for p in _as_list(
                _as_dict((await client.get("/api/v1/portfolios")).json())["portfolios"]
            )
        ]
        assert len(list_after) == 2
        assert list_after[0]["is_demo"] is True
        assert list_after[1]["id"] == new_id
        assert list_after[1]["is_demo"] is False
        assert list_after[1]["source_broker"] == "xtb"
        assert list_after[1]["transaction_count"] == 2

        # 6. /summary returns 200 with TSLA price fallback & price_is_stale=True (NOT 503)
        summary_resp = await client.get(f"/api/v1/portfolio/{new_id}/summary")
        assert summary_resp.status_code == 200
        sum_body = _as_dict(summary_resp.json())
        assert sum_body["has_stale_prices"] is True
        by_sym = {str(_as_dict(p)["symbol"]): _as_dict(p) for p in _as_list(sum_body["positions"])}
        assert by_sym["TSLA"]["price_is_stale"] is True
        assert _assert_plain_decimal_str(by_sym["TSLA"]["current_price"]) == Decimal("410.50000000")
        assert by_sym["SPY"]["price_is_stale"] is False

        # 7. Works end-to-end with /risk, /stress-test, and /rebalance
        risk_resp = await client.get(f"/api/v1/portfolio/{new_id}/risk", params={"seed": 7})
        assert risk_resp.status_code == 200
        assert _as_dict(risk_resp.json())["portfolio_id"] == new_id

        stress_resp = await client.post(
            f"/api/v1/portfolio/{new_id}/stress-test",
            json={"scenario": "fx_shock_usd_pln", "custom_shocks": None},
        )
        assert stress_resp.status_code == 200

        reb_resp = await client.post(
            f"/api/v1/portfolio/{new_id}/rebalance",
            json={
                "new_deposit_base": "2000.00",
                "target_weights": {"SPY": "60.00", "TSLA": "40.00"},
            },
        )
        assert reb_resp.status_code == 200
        assert _assert_plain_decimal_str(_as_dict(reb_resp.json())["allocated_total_base"]) == (
            Decimal("2000.00")
        )


@pytest.mark.asyncio
async def test_same_second_csv_buy_then_sell_persistence_order_e2e(
    migrated_timescaledb_url: str,
    settings_factory: Callable[..., Settings],
) -> None:
    await _seed_demo_market_and_fx(migrated_timescaledb_url)
    app = create_app(settings=settings_factory(enable_market_workers=False))

    same_second_rows = [b"Symbol,Buy/Sell,Quantity,T. Price,Currency,Date/Time,Comm/Fee"]
    for _ in range(5):
        same_second_rows.append(b"SPY,BUY,10,580.00,USD,2026-12-01 10:00:00,-1.00")
        same_second_rows.append(b"SPY,SELL,-10,582.00,USD,2026-12-01 10:00:00,-1.00")
    same_second_rows.append(b"SPY,BUY,5,585.00,USD,2026-12-01 10:00:00,-1.00")
    csv_payload = b"\n".join(same_second_rows) + b"\n"

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client,
    ):
        imp_resp = await client.post(
            "/api/v1/portfolio/import/csv",
            data={"broker": "ibkr", "portfolio_name": "Same Second Order", "dry_run": "false"},
            files={"file": ("same_sec.csv", csv_payload, "text/csv")},
        )
        assert imp_resp.status_code == 200
        pid = str(_as_dict(imp_resp.json())["portfolio_id"])

        sum_resp = await client.get(f"/api/v1/portfolio/{pid}/summary")
        assert sum_resp.status_code == 200
        positions = _as_list(_as_dict(sum_resp.json())["positions"])
        assert len(positions) == 1
        assert _assert_plain_decimal_str(_as_dict(positions[0])["quantity"]) == Decimal(
            "5.00000000"
        )

        risk_resp = await client.get(f"/api/v1/portfolio/{pid}/risk", params={"seed": 42})
        assert risk_resp.status_code == 200

        stress_resp = await client.post(
            f"/api/v1/portfolio/{pid}/stress-test",
            json={"scenario": "gfc_2008", "custom_shocks": None},
        )
        assert stress_resp.status_code == 200

        reb_resp = await client.post(
            f"/api/v1/portfolio/{pid}/rebalance",
            json={"new_deposit_base": "1000.00", "target_weights": {"SPY": "100.00"}},
        )
        assert reb_resp.status_code == 200


@pytest.mark.asyncio
async def test_portfolios_ordering_demo_first_then_created_at_desc(
    migrated_timescaledb_url: str,
    settings_factory: Callable[..., Settings],
) -> None:
    engine = create_db_engine(migrated_timescaledb_url)
    try:
        t_old = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
        t_new = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO portfolios "
                    "(id, name, base_currency, is_demo, source_broker, created_at) "
                    "VALUES (:id1, 'Older IBKR', 'PLN', FALSE, 'ibkr', :t1), "
                    "       (:id2, 'Newer XTB', 'PLN', FALSE, 'xtb', :t2)"
                ),
                {
                    "id1": "00000000-0000-4000-8000-000000000010",
                    "t1": t_old,
                    "id2": "00000000-0000-4000-8000-000000000020",
                    "t2": t_new,
                },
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
        resp = await client.get("/api/v1/portfolios")
        assert resp.status_code == 200
        items = [_as_dict(p) for p in _as_list(_as_dict(resp.json())["portfolios"])]
        assert [item["name"] for item in items] == [
            "Scryer Demo Portfolio (PLN)",
            "Newer XTB",
            "Older IBKR",
        ]


class _FakeEquityProvider:
    def __init__(
        self,
        stop_after_symbol: str | None = None,
        stop_event: asyncio.Event | None = None,
    ) -> None:
        self.fetched_1m: list[str] = []
        self.fetched_1d: list[str] = []
        self._stop_after_symbol = stop_after_symbol
        self._stop_event = stop_event

    async def fetch_1m_candles(self, symbol: str, range_str: str = "5d") -> list[CandleUpsertRow]:
        _ = range_str
        self.fetched_1m.append(symbol)
        now = datetime.now(UTC).replace(second=0, microsecond=0)
        return [
            CandleUpsertRow(
                time=now - timedelta(minutes=2),
                symbol=symbol,
                open=Decimal("400.00"),
                high=Decimal("402.00"),
                low=Decimal("399.00"),
                close=Decimal("401.50"),
                volume=Decimal("1000"),
                is_closed=True,
            )
        ]

    async def fetch_daily_candles(
        self,
        symbol: str,
        range_str: str = "6mo",
    ) -> list[CandleUpsertRow]:
        _ = range_str
        self.fetched_1d.append(symbol)
        today = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
        row = CandleUpsertRow(
            time=today - timedelta(days=1),
            symbol=symbol,
            open=Decimal("398.00"),
            high=Decimal("403.00"),
            low=Decimal("397.00"),
            close=Decimal("401.00"),
            volume=Decimal("50000"),
            is_closed=True,
        )
        if self._stop_after_symbol == symbol and self._stop_event is not None:
            self._stop_event.set()
        return [row]


@pytest.mark.asyncio
async def test_equity_feed_worker_dynamic_instruments_and_backfill_symbols(
    migrated_timescaledb_url: str,
    redis_test_url: str,
    settings_factory: Callable[..., Settings],
) -> None:
    engine = create_db_engine(migrated_timescaledb_url)
    redis_client = aioredis.from_url(redis_test_url, decode_responses=True)
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO instruments "
                    "(symbol, asset_class, base_currency, quote_currency, source, is_active) "
                    "VALUES ('TSLA', 'equity', 'TSLA', 'USD', 'yahoo', TRUE), "
                    "       ('INACT', 'equity', 'INACT', 'USD', 'yahoo', FALSE)"
                )
            )

        market_repo = MarketRepo(engine)
        settings = settings_factory(enable_market_workers=False)

        # 1. On-demand backfill_symbols populates 1m & 1d candles + Redis tick
        provider_backfill = _FakeEquityProvider()
        in_flight: set[str] = {"AAPL"}  # Verify in-flight deduplication skips AAPL
        worker = EquityFeedWorker(
            settings=settings,
            repo=market_repo,
            redis_client=redis_client,
            provider=provider_backfill,
            in_flight_backfills=in_flight,
        )
        stop_event = asyncio.Event()
        await worker.backfill_symbols(["TSLA", "AAPL"], stop_event)

        assert provider_backfill.fetched_1m == ["TSLA"]
        assert provider_backfill.fetched_1d == ["TSLA"]
        assert "TSLA" not in in_flight
        assert "AAPL" in in_flight

        candles_1m = await market_repo.get_candles("TSLA", "1m", limit=10)
        candles_1d = await market_repo.get_candles("TSLA", "1d", limit=10)
        assert len(candles_1m) == 1
        assert candles_1m[0].close == Decimal("401.50000000")
        assert len(candles_1d) == 2
        assert candles_1d[0].close == Decimal("401.00000000")
        assert candles_1d[1].close == Decimal("401.50000000")
        assert await redis_client.get("market:last_tick:TSLA") is not None

        # 2. run_session queries active equity instruments from DB (includes TSLA, excludes INACT)
        session_stop = asyncio.Event()
        provider_session = _FakeEquityProvider(stop_after_symbol="TSLA", stop_event=session_stop)
        worker_session = EquityFeedWorker(
            settings=settings,
            repo=market_repo,
            redis_client=redis_client,
            provider=provider_session,
            in_flight_backfills=set(),
        )
        await asyncio.wait_for(worker_session.run_session(session_stop), timeout=15.0)
        assert "TSLA" in provider_session.fetched_1d
        assert "INACT" not in provider_session.fetched_1d
    finally:
        await redis_client.aclose()
        await engine.dispose()
