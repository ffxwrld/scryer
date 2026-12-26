from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any, cast

import httpx
import pytest
import redis.asyncio as aioredis
from sqlalchemy import text

from scryer.config import Settings
from scryer.db import create_db_engine
from scryer.main import create_app
from scryer.schemas.research import ResearchBriefResponse
from scryer.services.anomaly_detector import DetectedAnomaly
from scryer.services.anomaly_repo import AnomalyRepo
from scryer.services.llm_provider import (
    LlmGenerationResult,
    LlmUpstreamError,
    OpenAICompatibleLlmProvider,
)
from scryer.services.market_repo import CandleUpsertRow, MarketRepo
from scryer.services.sec_form4_parser import ParsedForm4Transaction
from scryer.services.sec_repo import SecRepo


def _as_dict(raw: object) -> dict[str, Any]:
    assert isinstance(raw, dict)
    return cast(dict[str, Any], raw)


@pytest.fixture(autouse=True)
async def _clean_v3a_state(
    migrated_timescaledb_url: str,
    redis_test_url: str,
) -> AsyncIterator[None]:
    engine = create_db_engine(migrated_timescaledb_url)
    redis_client = aioredis.from_url(redis_test_url, decode_responses=True)
    try:
        async with engine.begin() as conn:
            await conn.execute(text("TRUNCATE TABLE market_candles_1d"))
            await conn.execute(text("TRUNCATE TABLE anomaly_events"))
            await conn.execute(text("TRUNCATE TABLE sec_form4_transactions"))
        await redis_client.flushdb()
        yield
    finally:
        async with engine.begin() as conn:
            await conn.execute(text("TRUNCATE TABLE market_candles_1d"))
            await conn.execute(text("TRUNCATE TABLE anomaly_events"))
            await conn.execute(text("TRUNCATE TABLE sec_form4_transactions"))
        await redis_client.flushdb()
        await redis_client.aclose()
        await engine.dispose()


async def _seed_nvda_evidence(pg_url: str) -> None:
    engine = create_db_engine(pg_url)
    try:
        market_repo = MarketRepo(engine)
        anomaly_repo = AnomalyRepo(engine)
        sec_repo = SecRepo(engine)

        base_day = datetime(2026, 12, 1, 0, 0, tzinfo=UTC)
        candles = [
            CandleUpsertRow(
                time=base_day + timedelta(days=idx),
                symbol="NVDA",
                open=Decimal("130.00") + Decimal(idx),
                high=Decimal("135.00") + Decimal(idx),
                low=Decimal("128.00") + Decimal(idx),
                close=Decimal("132.50") + Decimal(idx),
                volume=Decimal("45000000"),
                is_closed=True,
            )
            for idx in range(5)
        ]
        await market_repo.upsert_candles_1d(candles)

        await anomaly_repo.insert_anomaly(
            DetectedAnomaly(
                detected_at=datetime(2026, 12, 12, 18, 0, 0, tzinfo=UTC),
                symbol="NVDA",
                anomaly_type="VOLUME_SPIKE",
                severity="HIGH",
                z_score=Decimal("3.7500"),
                metric_value=Decimal("95000000.0000"),
                baseline_mean=Decimal("42000000.0000"),
                baseline_std=Decimal("14000000.0000"),
                metadata={"window": 30},
            ),
            delivery_status="SENT",
        )

        await sec_repo.upsert_form4_transactions(
            [
                ParsedForm4Transaction(
                    accession_number="0001045810-26-000501",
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
                    transaction_date=date(2026, 12, 11),
                    filing_accepted_at=datetime(2026, 12, 11, 21, 15, 0, tzinfo=UTC),
                    shares=Decimal("2000.00000000"),
                    price_per_share=Decimal("135.00000000"),
                    total_value_usd=Decimal("270000.00000000"),
                    footnote_text=None,
                    source_url=(
                        "https://www.sec.gov/Archives/edgar/data/1045810/"
                        "000104581026000501/0001045810-26-000501-index.htm"
                    ),
                )
            ]
        )
    finally:
        await engine.dispose()


def _make_test_settings(
    pg_url: str,
    redis_url: str,
    *,
    llm_api_key: str | None = "sk-test-v3a-key",
    trust_proxy_headers: bool = False,
    llm_daily_budget_usd: Decimal = Decimal("5.00"),
    llm_per_ip_requests_per_hour: int = 10,
    llm_cb_failure_threshold: int = 3,
) -> Settings:
    return Settings(
        database_url=pg_url,
        redis_url=redis_url,
        app_env="test",
        enable_market_workers=False,
        llm_api_key=llm_api_key,
        trust_proxy_headers=trust_proxy_headers,
        llm_daily_budget_usd=llm_daily_budget_usd,
        llm_per_ip_requests_per_hour=llm_per_ip_requests_per_hour,
        llm_cb_failure_threshold=llm_cb_failure_threshold,
    )


@pytest.mark.asyncio
async def test_research_get_empty_cache_unknown_symbol_and_evidence_only_without_api_key(
    migrated_timescaledb_url: str,
    redis_test_url: str,
) -> None:
    await _seed_nvda_evidence(migrated_timescaledb_url)
    app = create_app(
        settings=_make_test_settings(
            migrated_timescaledb_url,
            redis_test_url,
            llm_api_key=None,
        )
    )

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("198.51.100.5", 40000)),
            base_url="http://testserver",
        ) as client,
    ):
        # Empty cache -> 404 ERR_BRIEF_NOT_CACHED
        miss_resp = await client.get("/api/v1/research/NVDA/brief", params={"lang": "en"})
        assert miss_resp.status_code == 404
        assert _as_dict(miss_resp.json())["error_code"] == "ERR_BRIEF_NOT_CACHED"

        # Unknown symbol -> 404 ERR_INSTRUMENT_NOT_FOUND
        unknown_resp = await client.get("/api/v1/research/UNKNOWN99/brief", params={"lang": "en"})
        assert unknown_resp.status_code == 404
        assert _as_dict(unknown_resp.json())["error_code"] == "ERR_INSTRUMENT_NOT_FOUND"

        # Invalid lang -> 422 ERR_VALIDATION_FAILED
        bad_lang_resp = await client.get("/api/v1/research/NVDA/brief", params={"lang": "de"})
        assert bad_lang_resp.status_code == 422
        assert _as_dict(bad_lang_resp.json())["error_code"] == "ERR_VALIDATION_FAILED"

        # POST without LLM_API_KEY -> 200 OK EVIDENCE_ONLY (LLM_NOT_CONFIGURED), not cached
        post_resp = await client.post(
            "/api/v1/research/nvda/brief",
            json={"lang": "en", "force_refresh": False},
        )
        assert post_resp.status_code == 200
        brief = ResearchBriefResponse.model_validate(post_resp.json())
        assert brief.symbol == "NVDA"
        assert brief.lang == "en"
        assert brief.mode == "EVIDENCE_ONLY"
        assert brief.reason_code == "LLM_NOT_CONFIGURED"
        assert brief.cached is False
        assert brief.disclaimer_code == "DECISION_SUPPORT_ONLY"
        assert brief.bull_insufficient_evidence is True
        assert brief.bear_insufficient_evidence is True
        assert brief.bull_points == []
        assert brief.bear_points == []
        source_types = {s.source_type for s in brief.sources}
        assert {"market_metrics", "anomaly_event", "sec_form4"}.issubset(source_types)

        # Must NOT have been written to 12h cache
        after_get = await client.get("/api/v1/research/NVDA/brief", params={"lang": "en"})
        assert after_get.status_code == 404
        assert _as_dict(after_get.json())["error_code"] == "ERR_BRIEF_NOT_CACHED"


@pytest.mark.asyncio
async def test_research_ai_verified_caching_and_citation_filtering(
    migrated_timescaledb_url: str,
    redis_test_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _seed_nvda_evidence(migrated_timescaledb_url)
    llm_calls = 0

    async def _fake_generate(
        _self: OpenAICompatibleLlmProvider,
        *,
        messages: Sequence[Mapping[str, str]],
        max_tokens: int,
    ) -> LlmGenerationResult:
        nonlocal llm_calls
        llm_calls += 1
        assert len(messages) == 2
        assert max_tokens == 1400
        return LlmGenerationResult(
            content=json.dumps(
                {
                    "bull_points": [
                        {
                            "claim": "Positive 5-day trend supported by insider buying.",
                            "source_ids": ["SRC-1", "SRC-999"],
                            "confidence": "high",
                        }
                    ],
                    "bear_points": [
                        {
                            "claim": "Elevated volume spike flagged by anomaly engine.",
                            "source_ids": ["SRC-2"],
                            "confidence": "medium",
                        },
                        {
                            "claim": "Fabricated point with empty citations.",
                            "source_ids": [],
                            "confidence": "low",
                        },
                    ],
                }
            ),
            model="gemini-2.5-flash",
            prompt_tokens=1200,
            completion_tokens=300,
            cost_usd=Decimal("0.000360"),
        )

    monkeypatch.setattr(OpenAICompatibleLlmProvider, "generate_brief", _fake_generate)

    app = create_app(settings=_make_test_settings(migrated_timescaledb_url, redis_test_url))
    redis_client = aioredis.from_url(redis_test_url, decode_responses=True)
    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app, client=("198.51.100.20", 40001)),
                base_url="http://testserver",
            ) as client,
        ):
            first_post = await client.post(
                "/api/v1/research/NVDA/brief",
                json={"lang": "en", "force_refresh": False},
            )
            assert first_post.status_code == 200
            first_brief = ResearchBriefResponse.model_validate(first_post.json())
            assert first_brief.mode == "AI_VERIFIED"
            assert first_brief.reason_code is None
            assert first_brief.cached is False
            assert first_brief.disclaimer_code == "DECISION_SUPPORT_ONLY"
            assert first_brief.rejected_claims_count == 1
            assert first_brief.bull_points[0].source_ids == ["SRC-1"]
            assert len(first_brief.bear_points) == 1
            assert first_brief.bear_points[0].source_ids == ["SRC-2"]
            assert llm_calls == 1

            # Subsequent GET hits 12h cache
            cached_get = await client.get("/api/v1/research/NVDA/brief", params={"lang": "en"})
            assert cached_get.status_code == 200
            get_brief = ResearchBriefResponse.model_validate(cached_get.json())
            assert get_brief.cached is True
            assert get_brief.evidence_hash == first_brief.evidence_hash
            assert llm_calls == 1

            # Subsequent POST with force_refresh=false hits 12h cache without calling LLM
            second_post = await client.post(
                "/api/v1/research/NVDA/brief",
                json={"lang": "en", "force_refresh": False},
            )
            assert second_post.status_code == 200
            second_brief = ResearchBriefResponse.model_validate(second_post.json())
            assert second_brief.cached is True
            assert llm_calls == 1

            # Verify Redis cache TTLs (~43200s)
            brief_key = f"scryer:brief:NVDA:en:{first_brief.evidence_hash}"
            latest_key = "scryer:brief:latest:NVDA:en"
            assert 43_000 <= await redis_client.ttl(brief_key) <= 43_200
            assert 43_000 <= await redis_client.ttl(latest_key) <= 43_200
    finally:
        await redis_client.aclose()


@pytest.mark.asyncio
async def test_research_single_flight_lock_deduplicates_concurrent_posts(
    migrated_timescaledb_url: str,
    redis_test_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _seed_nvda_evidence(migrated_timescaledb_url)
    llm_calls = 0

    async def _slow_generate(
        _self: OpenAICompatibleLlmProvider,
        *,
        messages: Sequence[Mapping[str, str]],
        max_tokens: int,
    ) -> LlmGenerationResult:
        nonlocal llm_calls
        llm_calls += 1
        await asyncio.sleep(0.3)
        return LlmGenerationResult(
            content=json.dumps(
                {
                    "bull_points": [
                        {
                            "claim": "Verified concurrent brief claim.",
                            "source_ids": ["SRC-1"],
                            "confidence": "high",
                        }
                    ],
                    "bear_points": [
                        {
                            "claim": "Verified concurrent risk claim.",
                            "source_ids": ["SRC-2"],
                            "confidence": "medium",
                        }
                    ],
                }
            ),
            model="gemini-2.5-flash",
            prompt_tokens=800,
            completion_tokens=200,
            cost_usd=Decimal("0.000240"),
        )

    monkeypatch.setattr(OpenAICompatibleLlmProvider, "generate_brief", _slow_generate)

    app = create_app(settings=_make_test_settings(migrated_timescaledb_url, redis_test_url))
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("198.51.100.30", 40002)),
            base_url="http://testserver",
        ) as client,
    ):
        resp_a, resp_b = await asyncio.gather(
            client.post(
                "/api/v1/research/NVDA/brief",
                json={"lang": "en", "force_refresh": False},
            ),
            client.post(
                "/api/v1/research/NVDA/brief",
                json={"lang": "en", "force_refresh": False},
            ),
        )
        assert resp_a.status_code == 200
        assert resp_b.status_code == 200
        brief_a = ResearchBriefResponse.model_validate(resp_a.json())
        brief_b = ResearchBriefResponse.model_validate(resp_b.json())
        assert brief_a.mode == "AI_VERIFIED"
        assert brief_b.mode == "AI_VERIFIED"
        assert llm_calls == 1
        assert {brief_a.cached, brief_b.cached} == {False, True}


@pytest.mark.asyncio
async def test_research_per_ip_rate_limit_anti_spoofing_and_trusted_proxy_headers(
    migrated_timescaledb_url: str,
    redis_test_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _seed_nvda_evidence(migrated_timescaledb_url)

    async def _fast_generate(
        _self: OpenAICompatibleLlmProvider,
        *,
        messages: Sequence[Mapping[str, str]],
        max_tokens: int,
    ) -> LlmGenerationResult:
        return LlmGenerationResult(
            content=json.dumps(
                {
                    "bull_points": [
                        {"claim": "Price trend", "source_ids": ["SRC-1"], "confidence": "high"}
                    ],
                    "bear_points": [
                        {"claim": "Volume spike", "source_ids": ["SRC-2"], "confidence": "medium"}
                    ],
                }
            ),
            model="gemini-2.5-flash",
            prompt_tokens=100,
            completion_tokens=50,
            cost_usd=Decimal("0.000045"),
        )

    monkeypatch.setattr(OpenAICompatibleLlmProvider, "generate_brief", _fast_generate)

    # 1. Default trust_proxy_headers=False: ignores spoofed X-Forwarded-For / CF-Connecting-IP
    untrusted_app = create_app(
        settings=_make_test_settings(
            migrated_timescaledb_url,
            redis_test_url,
            trust_proxy_headers=False,
        )
    )
    async with (
        untrusted_app.router.lifespan_context(untrusted_app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=untrusted_app, client=("198.51.100.10", 51000)),
            base_url="http://testserver",
        ) as client,
    ):
        for i in range(10):
            resp = await client.post(
                "/api/v1/research/NVDA/brief",
                json={"lang": "en", "force_refresh": True},
                headers={
                    "X-Forwarded-For": f"203.0.113.{10 + i}",
                    "CF-Connecting-IP": f"192.0.2.{10 + i}",
                },
            )
            assert resp.status_code == 200

        # 11th request from same client.host must trip 429 despite fresh spoofed headers
        blocked = await client.post(
            "/api/v1/research/NVDA/brief",
            json={"lang": "en", "force_refresh": True},
            headers={
                "X-Forwarded-For": "203.0.113.250",
                "CF-Connecting-IP": "192.0.2.250",
            },
        )
        assert blocked.status_code == 429
        err_body = _as_dict(blocked.json())
        assert err_body["error_code"] == "ERR_RESEARCH_RATE_LIMITED"
        assert int(_as_dict(err_body["meta"])["retry_after_seconds"]) >= 1

        # GET cached brief never consumes rate limit and still succeeds
        get_resp = await client.get("/api/v1/research/NVDA/brief", params={"lang": "en"})
        assert get_resp.status_code == 200

    # Reset Redis for trusted proxy mode check
    redis_client = aioredis.from_url(redis_test_url, decode_responses=True)
    try:
        await redis_client.flushdb()
    finally:
        await redis_client.aclose()

    # 2. trust_proxy_headers=True: distinct CF-Connecting-IP / X-Forwarded-For have own 10 req/h
    trusted_app = create_app(
        settings=_make_test_settings(
            migrated_timescaledb_url,
            redis_test_url,
            trust_proxy_headers=True,
        )
    )
    async with (
        trusted_app.router.lifespan_context(trusted_app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=trusted_app, client=("10.0.0.5", 52000)),
            base_url="http://testserver",
        ) as client,
    ):
        for _ in range(10):
            r1 = await client.post(
                "/api/v1/research/NVDA/brief",
                json={"lang": "en", "force_refresh": True},
                headers={"CF-Connecting-IP": "203.0.113.1"},
            )
            assert r1.status_code == 200

        r1_blocked = await client.post(
            "/api/v1/research/NVDA/brief",
            json={"lang": "en", "force_refresh": True},
            headers={"CF-Connecting-IP": "203.0.113.1"},
        )
        assert r1_blocked.status_code == 429
        assert _as_dict(r1_blocked.json())["error_code"] == "ERR_RESEARCH_RATE_LIMITED"

        # Different CF-Connecting-IP has a clean bucket
        r2_allowed = await client.post(
            "/api/v1/research/NVDA/brief",
            json={"lang": "en", "force_refresh": True},
            headers={"CF-Connecting-IP": "203.0.113.2"},
        )
        assert r2_allowed.status_code == 200

        # X-Forwarded-For leftmost IP gets its own bucket too
        for _ in range(10):
            xff_ok = await client.post(
                "/api/v1/research/NVDA/brief",
                json={"lang": "en", "force_refresh": True},
                headers={"X-Forwarded-For": "198.51.100.77, 10.0.0.5"},
            )
            assert xff_ok.status_code == 200

        xff_blocked = await client.post(
            "/api/v1/research/NVDA/brief",
            json={"lang": "en", "force_refresh": True},
            headers={"X-Forwarded-For": "198.51.100.77, 10.0.0.5"},
        )
        assert xff_blocked.status_code == 429
        assert _as_dict(xff_blocked.json())["error_code"] == "ERR_RESEARCH_RATE_LIMITED"


@pytest.mark.asyncio
async def test_research_daily_budget_cap_returns_evidence_only(
    migrated_timescaledb_url: str,
    redis_test_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _seed_nvda_evidence(migrated_timescaledb_url)
    llm_calls = 0

    async def _expensive_generate(
        _self: OpenAICompatibleLlmProvider,
        *,
        messages: Sequence[Mapping[str, str]],
        max_tokens: int,
    ) -> LlmGenerationResult:
        nonlocal llm_calls
        llm_calls += 1
        return LlmGenerationResult(
            content=json.dumps(
                {
                    "bull_points": [
                        {"claim": "Price trend", "source_ids": ["SRC-1"], "confidence": "high"}
                    ],
                    "bear_points": [],
                }
            ),
            model="gemini-2.5-flash",
            prompt_tokens=10_000,
            completion_tokens=2_000,
            cost_usd=Decimal("0.080000"),
        )

    monkeypatch.setattr(OpenAICompatibleLlmProvider, "generate_brief", _expensive_generate)

    app = create_app(
        settings=_make_test_settings(
            migrated_timescaledb_url,
            redis_test_url,
            llm_daily_budget_usd=Decimal("0.05"),
        )
    )
    redis_client = aioredis.from_url(redis_test_url, decode_responses=True)
    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app, client=("198.51.100.40", 40003)),
                base_url="http://testserver",
            ) as client,
        ):
            first = await client.post(
                "/api/v1/research/NVDA/brief",
                json={"lang": "en", "force_refresh": True},
            )
            assert first.status_code == 200
            assert ResearchBriefResponse.model_validate(first.json()).mode == "AI_VERIFIED"
            assert llm_calls == 1

            today_utc = datetime.now(UTC).strftime("%Y-%m-%d")
            spend_key = f"scryer:llm:daily:spend_usd:{today_utc}"
            assert 89_000 <= await redis_client.ttl(spend_key) <= 90_000

            second = await client.post(
                "/api/v1/research/NVDA/brief",
                json={"lang": "en", "force_refresh": True},
            )
            assert second.status_code == 200
            budget_brief = ResearchBriefResponse.model_validate(second.json())
            assert budget_brief.mode == "EVIDENCE_ONLY"
            assert budget_brief.reason_code == "LLM_DAILY_BUDGET_EXCEEDED"
            assert len(budget_brief.sources) >= 1
            assert llm_calls == 1
    finally:
        await redis_client.aclose()


@pytest.mark.asyncio
async def test_research_circuit_breaker_opens_after_3_upstream_errors(
    migrated_timescaledb_url: str,
    redis_test_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _seed_nvda_evidence(migrated_timescaledb_url)
    llm_calls = 0

    async def _failing_generate(
        _self: OpenAICompatibleLlmProvider,
        *,
        messages: Sequence[Mapping[str, str]],
        max_tokens: int,
    ) -> LlmGenerationResult:
        nonlocal llm_calls
        llm_calls += 1
        raise LlmUpstreamError("Upstream LLM 503")

    monkeypatch.setattr(OpenAICompatibleLlmProvider, "generate_brief", _failing_generate)

    app = create_app(
        settings=_make_test_settings(
            migrated_timescaledb_url,
            redis_test_url,
            llm_cb_failure_threshold=3,
        )
    )
    redis_client = aioredis.from_url(redis_test_url, decode_responses=True)
    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app, client=("198.51.100.50", 40004)),
                base_url="http://testserver",
            ) as client,
        ):
            for _ in range(3):
                resp = await client.post(
                    "/api/v1/research/NVDA/brief",
                    json={"lang": "en", "force_refresh": True},
                )
                assert resp.status_code == 200
                parsed = ResearchBriefResponse.model_validate(resp.json())
                assert parsed.mode == "EVIDENCE_ONLY"
                assert parsed.reason_code == "LLM_UPSTREAM_UNAVAILABLE"

            assert llm_calls == 3
            assert 280 <= await redis_client.ttl("scryer:llm:cb:open") <= 300

            fourth = await client.post(
                "/api/v1/research/NVDA/brief",
                json={"lang": "en", "force_refresh": True},
            )
            assert fourth.status_code == 200
            cb_brief = ResearchBriefResponse.model_validate(fourth.json())
            assert cb_brief.mode == "EVIDENCE_ONLY"
            assert cb_brief.reason_code == "LLM_CIRCUIT_OPEN"
            assert llm_calls == 3
    finally:
        await redis_client.aclose()
