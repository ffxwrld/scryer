from __future__ import annotations

import hashlib
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, cast

import httpx
import pytest
import redis.asyncio as aioredis
from sqlalchemy import text

from scryer.config import Settings
from scryer.db import create_db_engine
from scryer.main import create_app
from scryer.services.fx_repo import FxRateUpsertRow, FxRepo
from scryer.services.market_repo import CandleUpsertRow, MarketRepo

DEMO_PORTFOLIO_ID = "00000000-0000-4000-8000-000000000001"
STRONG_TEST_SECRET = "9f4b8c2a1e7d6035a9c4b8e2f1d03764a5b9c8d7e6f50123456789abcdef0123"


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


def _assert_auth_cache_headers(resp: httpx.Response) -> None:
    cache_control = resp.headers.get("cache-control", "")
    pragma = resp.headers.get("pragma", "")
    assert "no-store" in cache_control.lower(), f"Missing Cache-Control: no-store on {resp.url}"
    assert "no-cache" in pragma.lower(), f"Missing Pragma: no-cache on {resp.url}"


def _assert_cookie_cleared(resp: httpx.Response, cookie_name: str = "scryer_refresh_token") -> None:
    set_cookies = resp.headers.get_list("set-cookie")
    matching = [hdr for hdr in set_cookies if hdr.startswith(f"{cookie_name}=")]
    assert matching, f"Expected Set-Cookie deletion header for {cookie_name}, got {set_cookies}"
    lowered = matching[-1].lower()
    assert "max-age=0" in lowered or f'{cookie_name}=""' in lowered or f"{cookie_name}=;" in lowered


def _assert_cookie_set_secure_flags(
    resp: httpx.Response,
    cookie_name: str = "scryer_refresh_token",
) -> str:
    set_cookies = resp.headers.get_list("set-cookie")
    matching = [hdr for hdr in set_cookies if hdr.startswith(f"{cookie_name}=")]
    assert matching, f"Expected Set-Cookie for {cookie_name}, got {set_cookies}"
    lowered = matching[-1].lower()
    assert "httponly" in lowered
    assert "samesite=lax" in lowered
    assert "path=/api/v1/auth" in lowered
    raw_val = resp.cookies.get(cookie_name)
    assert raw_val is not None and len(raw_val) >= 32
    return raw_val


async def _seed_market_and_fx(pg_url: str) -> None:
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
                px = base_px + (Decimal(10 - day_offset) * step)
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
async def _clean_v3b_state(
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
            await conn.execute(text("DELETE FROM refresh_tokens"))
            await conn.execute(text("DELETE FROM users"))
            await conn.execute(
                text(
                    "DELETE FROM instruments "
                    "WHERE symbol NOT IN ('SPY', 'AAPL', 'MSFT', 'NVDA', 'BTCUSDT', 'ETHUSDT')"
                )
            )
        await redis_client.flushdb()
        yield
    finally:
        await redis_client.flushdb()
        await redis_client.aclose()
        await engine.dispose()


async def _register_user(
    client: httpx.AsyncClient,
    email: str,
    password: str = "StrongPass123!",
) -> tuple[str, str, str]:
    resp = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": password},
    )
    assert resp.status_code == 201
    _assert_auth_cache_headers(resp)
    cookie_val = _assert_cookie_set_secure_flags(resp)
    body = _as_dict(resp.json())
    user = _as_dict(body["user"])
    return str(body["access_token"]), cookie_val, str(user["id"])


@pytest.mark.asyncio
async def test_open_demo_mode_anonymous_access_and_malformed_bearer_rejected(
    migrated_timescaledb_url: str,
    settings_factory: Callable[..., Settings],
) -> None:
    await _seed_market_and_fx(migrated_timescaledb_url)
    app = create_app(settings=settings_factory(enable_market_workers=False))

    engine = create_db_engine(migrated_timescaledb_url)
    try:
        async with engine.connect() as conn:
            tables = {
                row.table_name
                for row in (
                    await conn.execute(
                        text(
                            "SELECT table_name FROM information_schema.tables "
                            "WHERE table_schema = 'public'"
                        )
                    )
                ).all()
            }
            assert {"users", "refresh_tokens", "portfolios"}.issubset(tables)
    finally:
        await engine.dispose()

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client,
    ):
        list_resp = await client.get("/api/v1/portfolios")
        assert list_resp.status_code == 200
        portfolios = [_as_dict(p) for p in _as_list(_as_dict(list_resp.json())["portfolios"])]
        assert len(portfolios) == 1
        assert portfolios[0]["id"] == DEMO_PORTFOLIO_ID
        assert portfolios[0]["is_demo"] is True
        assert portfolios[0]["is_owned_by_current_user"] is False

        demo_summary = await client.get("/api/v1/portfolio/demo/summary")
        assert demo_summary.status_code == 200

        demo_risk = await client.get(f"/api/v1/portfolio/{DEMO_PORTFOLIO_ID}/risk")
        assert demo_risk.status_code == 200

        # Anonymous CSV sandbox import retains owner_id = None
        csv_bytes = (
            b"\xef\xbb\xbfSymbol;Type;Volume;Open price;Open time;Commission\n"
            b"SPY.US;Kupno;2;580,00;2026-12-15 14:30:00;0,00\n"
        )
        anon_import = await client.post(
            "/api/v1/portfolio/import/csv",
            data={"broker": "xtb", "portfolio_name": "Anon Sandbox", "dry_run": "false"},
            files={"file": ("anon.csv", csv_bytes, "text/csv")},
        )
        assert anon_import.status_code == 200
        anon_pid = str(_as_dict(anon_import.json())["portfolio_id"])

        anon_list = await client.get("/api/v1/portfolios")
        assert anon_list.status_code == 200
        anon_ids = {
            str(_as_dict(p)["id"]) for p in _as_list(_as_dict(anon_list.json())["portfolios"])
        }
        assert anon_pid in anon_ids

        # Anonymous /auth/me requires auth and returns cache headers
        me_anon = await client.get("/api/v1/auth/me")
        assert me_anon.status_code == 401
        assert _as_dict(me_anon.json())["error_code"] == "ERR_AUTHENTICATION_REQUIRED"
        _assert_auth_cache_headers(me_anon)

        # Malformed Authorization header on optional-auth endpoint returns 401
        bad_bearer = await client.get(
            "/api/v1/portfolios",
            headers={"Authorization": "Bearer not.a.valid.jwt"},
        )
        assert bad_bearer.status_code == 401
        assert _as_dict(bad_bearer.json())["error_code"] == "ERR_INVALID_ACCESS_TOKEN"


@pytest.mark.asyncio
async def test_register_mass_assignment_login_no_enumeration_logout_and_cache_headers(
    migrated_timescaledb_url: str,
    settings_factory: Callable[..., Settings],
) -> None:
    app = create_app(settings=settings_factory(enable_market_workers=False))
    engine = create_db_engine(migrated_timescaledb_url)

    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://testserver",
            ) as client,
        ):
            # 1. Mass assignment injection rejected with 422 + cache headers
            mass_resp = await client.post(
                "/api/v1/auth/register",
                json={
                    "email": "hacker@scryer.pl",
                    "password": "StrongPass123!",
                    "role": "admin",
                },
            )
            assert mass_resp.status_code == 422
            assert _as_dict(mass_resp.json())["error_code"] == "ERR_VALIDATION_FAILED"
            _assert_auth_cache_headers(mass_resp)

            # 2. Valid registration -> 201, role forced to 'user', SHA-256 refresh hash in DB
            reg_resp = await client.post(
                "/api/v1/auth/register",
                json={"email": "  Alice@Scryer.PL ", "password": "StrongPass123!"},
            )
            assert reg_resp.status_code == 201
            _assert_auth_cache_headers(reg_resp)
            raw_refresh_1 = _assert_cookie_set_secure_flags(reg_resp)
            reg_body = _as_dict(reg_resp.json())
            assert reg_body["token_type"] == "bearer"
            assert isinstance(reg_body["expires_in"], int)
            reg_user = _as_dict(reg_body["user"])
            assert reg_user["email"] == "alice@scryer.pl"
            assert reg_user["role"] == "user"
            access_token = str(reg_body["access_token"])

            expected_digest = hashlib.sha256(raw_refresh_1.encode("utf-8")).hexdigest()
            async with engine.connect() as conn:
                user_row = (
                    await conn.execute(
                        text("SELECT email, password_hash, role, is_active FROM users")
                    )
                ).one()
                assert user_row.email == "alice@scryer.pl"
                assert str(user_row.password_hash).startswith("$argon2id$")
                assert user_row.role == "user"
                assert user_row.is_active is True

                rt_rows = (
                    await conn.execute(text("SELECT token_hash, revoked_at FROM refresh_tokens"))
                ).all()
                assert len(rt_rows) == 1
                assert rt_rows[0].token_hash == expected_digest
                assert rt_rows[0].token_hash != raw_refresh_1
                assert rt_rows[0].revoked_at is None

            # 3. Duplicate email -> 409 ERR_EMAIL_ALREADY_REGISTERED + cache headers
            dup_resp = await client.post(
                "/api/v1/auth/register",
                json={"email": "ALICE@scryer.pl", "password": "StrongPass123!"},
            )
            assert dup_resp.status_code == 409
            assert _as_dict(dup_resp.json())["error_code"] == "ERR_EMAIL_ALREADY_REGISTERED"
            _assert_auth_cache_headers(dup_resp)

            # 4. /auth/me 200 + cache headers
            me_ok = await client.get(
                "/api/v1/auth/me",
                headers={"Authorization": f"Bearer {access_token}"},
            )
            assert me_ok.status_code == 200
            _assert_auth_cache_headers(me_ok)
            assert _as_dict(me_ok.json())["email"] == "alice@scryer.pl"

            # 5. No enumeration on /auth/login: unknown email vs wrong password identical 401
            bad_pw_resp = await client.post(
                "/api/v1/auth/login",
                json={"email": "alice@scryer.pl", "password": "WrongPassword999!"},
            )
            unknown_email_resp = await client.post(
                "/api/v1/auth/login",
                json={"email": "nobody@scryer.pl", "password": "WrongPassword999!"},
            )
            assert bad_pw_resp.status_code == 401
            assert unknown_email_resp.status_code == 401
            assert _as_dict(bad_pw_resp.json())["error_code"] == "ERR_INVALID_CREDENTIALS"
            assert _as_dict(unknown_email_resp.json())["error_code"] == "ERR_INVALID_CREDENTIALS"
            _assert_auth_cache_headers(bad_pw_resp)
            _assert_auth_cache_headers(unknown_email_resp)

            # 6. Valid login -> 200 + new cookie + cache headers
            login_resp = await client.post(
                "/api/v1/auth/login",
                json={"email": "alice@scryer.pl", "password": "StrongPass123!"},
            )
            assert login_resp.status_code == 200
            _assert_auth_cache_headers(login_resp)
            raw_refresh_2 = _assert_cookie_set_secure_flags(login_resp)
            assert raw_refresh_2 != raw_refresh_1

            # 7. Logout revokes family & clears cookie + cache headers
            client.cookies.set("scryer_refresh_token", raw_refresh_2)
            logout_resp = await client.post("/api/v1/auth/logout")
            assert logout_resp.status_code == 200
            assert _as_dict(logout_resp.json()) == {"logged_out": True}
            _assert_auth_cache_headers(logout_resp)
            _assert_cookie_cleared(logout_resp)

            digest_2 = hashlib.sha256(raw_refresh_2.encode("utf-8")).hexdigest()
            async with engine.connect() as conn:
                revoked_at = (
                    await conn.execute(
                        text("SELECT revoked_at FROM refresh_tokens WHERE token_hash = :th"),
                        {"th": digest_2},
                    )
                ).scalar_one()
                assert revoked_at is not None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_refresh_rotation_reuse_detection_and_expiry(
    migrated_timescaledb_url: str,
    settings_factory: Callable[..., Settings],
) -> None:
    app = create_app(settings=settings_factory(enable_market_workers=False))
    engine = create_db_engine(migrated_timescaledb_url)

    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://testserver",
            ) as client,
        ):
            # Missing cookie -> 401 ERR_INVALID_REFRESH_TOKEN + cache headers
            no_cookie_resp = await client.post("/api/v1/auth/refresh")
            assert no_cookie_resp.status_code == 401
            assert _as_dict(no_cookie_resp.json())["error_code"] == "ERR_INVALID_REFRESH_TOKEN"
            _assert_auth_cache_headers(no_cookie_resp)

            _, cookie_1, _ = await _register_user(client, "rotator@scryer.pl")

            # Normal rotation: cookie_1 -> cookie_2
            client.cookies.set("scryer_refresh_token", cookie_1)
            ref_resp = await client.post("/api/v1/auth/refresh")
            assert ref_resp.status_code == 200
            _assert_auth_cache_headers(ref_resp)
            cookie_2 = _assert_cookie_set_secure_flags(ref_resp)
            assert cookie_2 != cookie_1

            digest_1 = hashlib.sha256(cookie_1.encode("utf-8")).hexdigest()
            digest_2 = hashlib.sha256(cookie_2.encode("utf-8")).hexdigest()
            async with engine.connect() as conn:
                row_1 = (
                    await conn.execute(
                        text(
                            "SELECT id, family_id, revoked_at, replaced_by_id "
                            "FROM refresh_tokens WHERE token_hash = :th"
                        ),
                        {"th": digest_1},
                    )
                ).one()
                row_2 = (
                    await conn.execute(
                        text(
                            "SELECT id, family_id, revoked_at, replaced_by_id "
                            "FROM refresh_tokens WHERE token_hash = :th"
                        ),
                        {"th": digest_2},
                    )
                ).one()
                assert row_1.revoked_at is not None
                assert row_1.replaced_by_id == row_2.id
                assert row_1.family_id == row_2.family_id
                assert row_2.revoked_at is None

            # Reuse attack: replay cookie_1 -> 401 ERR_REFRESH_TOKEN_REUSED + whole family revoked
            client.cookies.set("scryer_refresh_token", cookie_1)
            reuse_resp = await client.post("/api/v1/auth/refresh")
            assert reuse_resp.status_code == 401
            assert _as_dict(reuse_resp.json())["error_code"] == "ERR_REFRESH_TOKEN_REUSED"
            _assert_auth_cache_headers(reuse_resp)
            _assert_cookie_cleared(reuse_resp)

            async with engine.connect() as conn:
                unrevoked = (
                    await conn.execute(
                        text(
                            "SELECT COUNT(*) FROM refresh_tokens "
                            "WHERE family_id = :fid AND revoked_at IS NULL"
                        ),
                        {"fid": row_1.family_id},
                    )
                ).scalar_one()
                assert unrevoked == 0

            # Legitimate cookie_2 is now dead too
            client.cookies.set("scryer_refresh_token", cookie_2)
            dead_resp = await client.post("/api/v1/auth/refresh")
            assert dead_resp.status_code == 401
            assert _as_dict(dead_resp.json())["error_code"] == "ERR_REFRESH_TOKEN_REUSED"
            _assert_auth_cache_headers(dead_resp)

            # Expired token -> 401 ERR_REFRESH_TOKEN_EXPIRED + cookie cleared
            client.cookies.clear()
            _, cookie_exp, _ = await _register_user(client, "expired@scryer.pl")
            exp_digest = hashlib.sha256(cookie_exp.encode("utf-8")).hexdigest()
            async with engine.begin() as conn:
                await conn.execute(
                    text("UPDATE refresh_tokens SET expires_at = :past WHERE token_hash = :th"),
                    {"past": datetime.now(UTC) - timedelta(minutes=1), "th": exp_digest},
                )
            client.cookies.set("scryer_refresh_token", cookie_exp)
            exp_resp = await client.post("/api/v1/auth/refresh")
            assert exp_resp.status_code == 401
            assert _as_dict(exp_resp.json())["error_code"] == "ERR_REFRESH_TOKEN_EXPIRED"
            _assert_auth_cache_headers(exp_resp)
            _assert_cookie_cleared(exp_resp)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_disabled_account_enforcement_on_login_refresh_and_me(
    migrated_timescaledb_url: str,
    settings_factory: Callable[..., Settings],
) -> None:
    app = create_app(settings=settings_factory(enable_market_workers=False))
    engine = create_db_engine(migrated_timescaledb_url)

    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://testserver",
            ) as client,
        ):
            access_token, cookie_1, user_id = await _register_user(
                client,
                "disabled@scryer.pl",
                password="ValidPassword123!",
            )

            # Rotate once so family has 2 tokens
            client.cookies.set("scryer_refresh_token", cookie_1)
            rot_resp = await client.post("/api/v1/auth/refresh")
            assert rot_resp.status_code == 200
            cookie_2 = _assert_cookie_set_secure_flags(rot_resp)

            # Disable account in DB
            async with engine.begin() as conn:
                await conn.execute(
                    text("UPDATE users SET is_active = FALSE WHERE id = :uid"),
                    {"uid": user_id},
                )

            # 1. Wrong password on disabled user MUST still return 401 ERR_INVALID_CREDENTIALS
            bad_pw = await client.post(
                "/api/v1/auth/login",
                json={"email": "disabled@scryer.pl", "password": "WrongPassword!"},
            )
            assert bad_pw.status_code == 401
            assert _as_dict(bad_pw.json())["error_code"] == "ERR_INVALID_CREDENTIALS"
            _assert_auth_cache_headers(bad_pw)

            # 2. Correct password on disabled user MUST return 403 ERR_ACCOUNT_DISABLED
            client.cookies.set("scryer_refresh_token", cookie_2)
            login_disabled = await client.post(
                "/api/v1/auth/login",
                json={"email": "disabled@scryer.pl", "password": "ValidPassword123!"},
            )
            assert login_disabled.status_code == 403
            assert _as_dict(login_disabled.json())["error_code"] == "ERR_ACCOUNT_DISABLED"
            _assert_auth_cache_headers(login_disabled)
            _assert_cookie_cleared(login_disabled)

            # 3. /auth/me for disabled user -> 403 ERR_ACCOUNT_DISABLED
            me_disabled = await client.get(
                "/api/v1/auth/me",
                headers={"Authorization": f"Bearer {access_token}"},
            )
            assert me_disabled.status_code == 403
            assert _as_dict(me_disabled.json())["error_code"] == "ERR_ACCOUNT_DISABLED"
            _assert_auth_cache_headers(me_disabled)

            # 4. /auth/refresh for disabled user -> revokes entire family, clears cookie, 403
            client.cookies.set("scryer_refresh_token", cookie_2)
            refresh_disabled = await client.post("/api/v1/auth/refresh")
            assert refresh_disabled.status_code == 403
            assert _as_dict(refresh_disabled.json())["error_code"] == "ERR_ACCOUNT_DISABLED"
            _assert_auth_cache_headers(refresh_disabled)
            _assert_cookie_cleared(refresh_disabled)

            async with engine.connect() as conn:
                active_tokens = (
                    await conn.execute(
                        text(
                            "SELECT COUNT(*) FROM refresh_tokens "
                            "WHERE user_id = :uid AND revoked_at IS NULL"
                        ),
                        {"uid": user_id},
                    )
                ).scalar_one()
                assert active_tokens == 0

            # 5. Subsequent refresh with any token from that family continues to fail
            client.cookies.set("scryer_refresh_token", cookie_2)
            retry_resp = await client.post("/api/v1/auth/refresh")
            assert retry_resp.status_code == 401
            assert _as_dict(retry_resp.json())["error_code"] == "ERR_REFRESH_TOKEN_REUSED"
            _assert_auth_cache_headers(retry_resp)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_auth_sliding_window_rate_limit_returns_429(
    migrated_timescaledb_url: str,
    redis_test_url: str,
) -> None:
    settings = Settings(
        database_url=migrated_timescaledb_url,
        redis_url=redis_test_url,
        app_env="test",
        enable_market_workers=False,
        jwt_secret_key=STRONG_TEST_SECRET,
        auth_rate_limit_max_attempts=3,
        auth_rate_limit_window_seconds=60,
    )
    app = create_app(settings=settings)

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client,
    ):
        for _ in range(3):
            resp = await client.post(
                "/api/v1/auth/login",
                json={"email": "ratelimit@scryer.pl", "password": "BadPassword!"},
            )
            assert resp.status_code == 401
            _assert_auth_cache_headers(resp)

        limited = await client.post(
            "/api/v1/auth/login",
            json={"email": "ratelimit@scryer.pl", "password": "BadPassword!"},
        )
        assert limited.status_code == 429
        _assert_auth_cache_headers(limited)
        limited_body = _as_dict(limited.json())
        assert limited_body["error_code"] == "ERR_AUTH_RATE_LIMITED"
        meta = _as_dict(limited_body["meta"])
        assert isinstance(meta["retry_after_seconds"], int)
        assert meta["retry_after_seconds"] >= 1


@pytest.mark.asyncio
async def test_idor_isolation_and_delete_clears_redis_via_scan_iter_never_keys(
    migrated_timescaledb_url: str,
    redis_test_url: str,
    settings_factory: Callable[..., Settings],
) -> None:
    await _seed_market_and_fx(migrated_timescaledb_url)
    app = create_app(settings=settings_factory(enable_market_workers=False))
    redis_check = aioredis.from_url(redis_test_url, decode_responses=True)

    csv_bytes = (
        b"\xef\xbb\xbfSymbol;Type;Volume;Open price;Open time;Commission\n"
        b"SPY.US;Kupno;2;580,00;2026-12-15 14:30:00;0,00\n"
    )

    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://testserver",
            ) as client,
        ):
            token_a, _, _ = await _register_user(client, "user_a@scryer.pl")
            token_b, _, _ = await _register_user(client, "user_b@scryer.pl")
            headers_a = {"Authorization": f"Bearer {token_a}"}
            headers_b = {"Authorization": f"Bearer {token_b}"}

            # User A imports private portfolio
            imp_resp = await client.post(
                "/api/v1/portfolio/import/csv",
                headers=headers_a,
                data={"broker": "xtb", "portfolio_name": "Alice Private IKE", "dry_run": "false"},
                files={"file": ("alice.csv", csv_bytes, "text/csv")},
            )
            assert imp_resp.status_code == 200
            portfolio_a_id = str(_as_dict(imp_resp.json())["portfolio_id"])

            # /portfolios visibility & is_owned_by_current_user
            list_a = [
                _as_dict(p)
                for p in _as_list(
                    _as_dict((await client.get("/api/v1/portfolios", headers=headers_a)).json())[
                        "portfolios"
                    ]
                )
            ]
            by_id_a = {str(p["id"]): p for p in list_a}
            assert DEMO_PORTFOLIO_ID in by_id_a
            assert by_id_a[DEMO_PORTFOLIO_ID]["is_owned_by_current_user"] is False
            assert portfolio_a_id in by_id_a
            assert by_id_a[portfolio_a_id]["is_owned_by_current_user"] is True

            list_b = [
                _as_dict(p)
                for p in _as_list(
                    _as_dict((await client.get("/api/v1/portfolios", headers=headers_b)).json())[
                        "portfolios"
                    ]
                )
            ]
            assert {str(p["id"]) for p in list_b} == {DEMO_PORTFOLIO_ID}

            list_anon = [
                _as_dict(p)
                for p in _as_list(
                    _as_dict((await client.get("/api/v1/portfolios")).json())["portfolios"]
                )
            ]
            assert {str(p["id"]) for p in list_anon} == {DEMO_PORTFOLIO_ID}

            # User A reads & caches risk for portfolio_a_id
            sum_a = await client.get(
                f"/api/v1/portfolio/{portfolio_a_id}/summary",
                headers=headers_a,
            )
            assert sum_a.status_code == 200

            risk_a = await client.get(
                f"/api/v1/portfolio/{portfolio_a_id}/risk",
                params={"seed": 42},
                headers=headers_a,
            )
            assert risk_a.status_code == 200
            risk_cache_key = f"scryer:risk:{portfolio_a_id}:seed=42"
            assert await redis_check.get(risk_cache_key) is not None

            # Strict IDOR: User B & Anonymous get 403 ERR_FORBIDDEN across read/compute routes
            for hdrs in (headers_b, {}):
                r_sum = await client.get(
                    f"/api/v1/portfolio/{portfolio_a_id}/summary",
                    headers=hdrs,
                )
                assert r_sum.status_code == 403
                assert _as_dict(r_sum.json())["error_code"] == "ERR_FORBIDDEN"

                r_risk = await client.get(
                    f"/api/v1/portfolio/{portfolio_a_id}/risk",
                    headers=hdrs,
                )
                assert r_risk.status_code == 403
                assert _as_dict(r_risk.json())["error_code"] == "ERR_FORBIDDEN"

                r_stress = await client.post(
                    f"/api/v1/portfolio/{portfolio_a_id}/stress-test",
                    headers=hdrs,
                    json={"scenario": "gfc_2008", "custom_shocks": None},
                )
                assert r_stress.status_code == 403
                assert _as_dict(r_stress.json())["error_code"] == "ERR_FORBIDDEN"

                r_reb = await client.post(
                    f"/api/v1/portfolio/{portfolio_a_id}/rebalance",
                    headers=hdrs,
                    json={"new_deposit_base": "1000.00", "target_weights": {"SPY": "100.00"}},
                )
                assert r_reb.status_code == 403
                assert _as_dict(r_reb.json())["error_code"] == "ERR_FORBIDDEN"

            # DELETE auth & IDOR checks
            del_anon = await client.delete(f"/api/v1/portfolio/{portfolio_a_id}")
            assert del_anon.status_code == 401
            assert _as_dict(del_anon.json())["error_code"] == "ERR_AUTHENTICATION_REQUIRED"

            del_b = await client.delete(
                f"/api/v1/portfolio/{portfolio_a_id}",
                headers=headers_b,
            )
            assert del_b.status_code == 403
            assert _as_dict(del_b.json())["error_code"] == "ERR_FORBIDDEN"

            del_demo = await client.delete(
                f"/api/v1/portfolio/{DEMO_PORTFOLIO_ID}",
                headers=headers_a,
            )
            assert del_demo.status_code == 403
            assert _as_dict(del_demo.json())["error_code"] == "ERR_DEMO_PORTFOLIO_PROTECTED"

            # Security Req #3: Assert scan_iter is used and KEYS is NEVER called during DELETE
            app_redis = app.state.redis_client
            orig_scan_iter = app_redis.scan_iter
            scan_iter_matches: list[str | None] = []

            def _forbid_keys(*_args: object, **_kwargs: object) -> None:
                raise AssertionError("Blocking Redis KEYS command must never be called")

            async def _spy_scan_iter(
                match: str | None = None,
                count: int | None = None,
                _type: str | None = None,
            ) -> AsyncIterator[str]:
                scan_iter_matches.append(match)
                async for item in orig_scan_iter(match=match, count=count, _type=_type):
                    yield str(item)

            app_redis.keys = _forbid_keys
            app_redis.scan_iter = _spy_scan_iter

            del_a = await client.delete(
                f"/api/v1/portfolio/{portfolio_a_id}",
                headers=headers_a,
            )
            assert del_a.status_code == 200
            assert _as_dict(del_a.json()) == {"deleted_portfolio_id": portfolio_a_id}
            assert any(m == f"scryer:risk:{portfolio_a_id}:*" for m in scan_iter_matches)
            assert await redis_check.get(risk_cache_key) is None

            # Confirm portfolio is gone
            after_del = await client.get(
                f"/api/v1/portfolio/{portfolio_a_id}/summary",
                headers=headers_a,
            )
            assert after_del.status_code == 404
            assert _as_dict(after_del.json())["error_code"] == "ERR_PORTFOLIO_NOT_FOUND"
    finally:
        await redis_check.aclose()


@pytest.mark.asyncio
async def test_rbac_admin_overview_enforcement_and_metrics(
    migrated_timescaledb_url: str,
    redis_test_url: str,
    settings_factory: Callable[..., Settings],
) -> None:
    await _seed_market_and_fx(migrated_timescaledb_url)
    app = create_app(settings=settings_factory(enable_market_workers=False))
    engine = create_db_engine(migrated_timescaledb_url)
    redis_client = aioredis.from_url(redis_test_url, decode_responses=True)

    csv_bytes = (
        b"\xef\xbb\xbfSymbol;Type;Volume;Open price;Open time;Commission\n"
        b"SPY.US;Kupno;1;580,00;2026-12-15 14:30:00;0,00\n"
    )

    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://testserver",
            ) as client,
        ):
            # 1. Anonymous -> 401 ERR_AUTHENTICATION_REQUIRED
            anon_resp = await client.get("/api/v1/admin/overview")
            assert anon_resp.status_code == 401
            assert _as_dict(anon_resp.json())["error_code"] == "ERR_AUTHENTICATION_REQUIRED"

            # 2. Standard user -> 403 ERR_ADMIN_REQUIRED
            user_token, _, user_id = await _register_user(client, "regular@scryer.pl")
            user_resp = await client.get(
                "/api/v1/admin/overview",
                headers={"Authorization": f"Bearer {user_token}"},
            )
            assert user_resp.status_code == 403
            assert _as_dict(user_resp.json())["error_code"] == "ERR_ADMIN_REQUIRED"

            # Create a second user (disabled) and an admin user + private portfolio
            _, _, disabled_id = await _register_user(client, "inactive@scryer.pl")
            await _register_user(client, "admin@scryer.pl", password="AdminPassword123!")

            async with engine.begin() as conn:
                await conn.execute(
                    text("UPDATE users SET is_active = FALSE WHERE id = :uid"),
                    {"uid": disabled_id},
                )
                await conn.execute(
                    text("UPDATE users SET role = 'admin' WHERE email = 'admin@scryer.pl'")
                )

            # Import 1 private portfolio owned by regular user
            imp_resp = await client.post(
                "/api/v1/portfolio/import/csv",
                headers={"Authorization": f"Bearer {user_token}"},
                data={"broker": "xtb", "portfolio_name": "Regular Private", "dry_run": "false"},
                files={"file": ("reg.csv", csv_bytes, "text/csv")},
            )
            assert imp_resp.status_code == 200
            _ = user_id

            # Seed Redis daily LLM metrics for today (UTC)
            today_str = datetime.now(UTC).strftime("%Y-%m-%d")
            await redis_client.set(f"scryer:llm:daily:requests:{today_str}", "7")
            await redis_client.set(f"scryer:llm:daily:spend_usd:{today_str}", "1.2345")

            # Login as admin to get JWT with role="admin"
            admin_login = await client.post(
                "/api/v1/auth/login",
                json={"email": "admin@scryer.pl", "password": "AdminPassword123!"},
            )
            assert admin_login.status_code == 200
            admin_token = str(_as_dict(admin_login.json())["access_token"])

            overview_resp = await client.get(
                "/api/v1/admin/overview",
                headers={"Authorization": f"Bearer {admin_token}"},
            )
            assert overview_resp.status_code == 200
            ov = _as_dict(overview_resp.json())
            assert ov["users_count"] == 3
            assert ov["active_users_count"] == 2
            assert ov["portfolios_count"] == 2
            assert ov["demo_portfolios_count"] == 1
            assert ov["private_portfolios_count"] == 1
            assert ov["llm_daily_date"] == today_str
            assert ov["llm_daily_requests"] == 7
            assert _assert_plain_decimal_str(ov["llm_daily_spend_usd"]) == Decimal("1.2345")
            _assert_plain_decimal_str(ov["llm_daily_budget_usd"])
            assert isinstance(ov["generated_at"], int)
    finally:
        await redis_client.aclose()
        await engine.dispose()
