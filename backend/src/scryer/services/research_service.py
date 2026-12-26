import asyncio
import secrets
import time
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import cast

import structlog
from pydantic import ValidationError
from redis.asyncio import Redis

from scryer.config import Settings
from scryer.schemas.research import (
    ResearchBriefResponse,
    ResearchLang,
    ResearchReasonCode,
)
from scryer.services.citation_verifier import (
    LlmInvalidOutputError,
    build_research_messages,
    verify_and_filter_brief,
)
from scryer.services.evidence_builder import (
    EvidencePack,
    EvidencePackBuilder,
    InstrumentNotFoundError,
)
from scryer.services.llm_provider import LlmProvider, LlmUpstreamError
from scryer.services.market_repo import MarketRepo

logger = structlog.get_logger(__name__)

_DAILY_BUDGET_TTL_SECONDS = 90_000
_RATE_LIMIT_WINDOW_SECONDS = 3600
_RATE_LIMIT_WINDOW_MS = _RATE_LIMIT_WINDOW_SECONDS * 1000
_SINGLE_FLIGHT_MAX_WAIT_SECONDS = 10.0
_SINGLE_FLIGHT_POLL_INTERVAL_SECONDS = 0.1
_CB_FAILURES_KEY = "scryer:llm:cb:failures"
_CB_OPEN_KEY = "scryer:llm:cb:open"

_DAILY_USAGE_LUA = """
redis.call('INCR', KEYS[1])
redis.call('EXPIRE', KEYS[1], tonumber(ARGV[2]))
redis.call('INCRBYFLOAT', KEYS[2], ARGV[1])
redis.call('EXPIRE', KEYS[2], tonumber(ARGV[2]))
return 1
"""

_UNLOCK_LUA = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
    return redis.call('DEL', KEYS[1])
end
return 0
"""

_IP_RATE_LIMIT_LUA = """
local window_ms = tonumber(ARGV[1])
local max_requests = tonumber(ARGV[2])
local window_ttl = tonumber(ARGV[3])
local t = redis.call('TIME')
local now_ms = tonumber(t[1]) * 1000 + math.floor(tonumber(t[2]) / 1000)
local cutoff = now_ms - window_ms
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', cutoff)
local count = redis.call('ZCARD', KEYS[1])
if count < max_requests then
    local seq = redis.call('INCR', KEYS[2])
    local member = tostring(now_ms) .. ':' .. tostring(seq)
    redis.call('ZADD', KEYS[1], now_ms, member)
    redis.call('EXPIRE', KEYS[1], window_ttl)
    redis.call('EXPIRE', KEYS[2], window_ttl)
    return {1, 0}
else
    local oldest = redis.call('ZRANGE', KEYS[1], 0, 0, 'WITHSCORES')
    local retry_after = 1
    if #oldest >= 2 then
        local remaining_ms = tonumber(oldest[2]) + window_ms - now_ms
        retry_after = math.max(1, math.ceil(remaining_ms / 1000))
    end
    redis.call('EXPIRE', KEYS[1], window_ttl)
    redis.call('EXPIRE', KEYS[2], window_ttl)
    return {0, retry_after}
end
"""


class BriefNotCachedError(Exception):
    def __init__(self, symbol: str, lang: ResearchLang) -> None:
        self.symbol = symbol
        self.lang = lang
        super().__init__(f"Brief not cached for {symbol} ({lang})")


class ResearchRateLimitedError(Exception):
    def __init__(self, retry_after_seconds: int) -> None:
        self.retry_after_seconds = retry_after_seconds
        super().__init__(f"Research rate limit exceeded; retry after {retry_after_seconds}s")


class BriefGenerationInProgressError(Exception):
    def __init__(self, symbol: str) -> None:
        self.symbol = symbol
        super().__init__(f"Brief generation already in progress for {symbol}")


def _brief_cache_key(symbol: str, lang: ResearchLang, evidence_hash: str) -> str:
    return f"scryer:brief:{symbol}:{lang}:{evidence_hash}"


def _brief_latest_key(symbol: str, lang: ResearchLang) -> str:
    return f"scryer:brief:latest:{symbol}:{lang}"


def _brief_lock_key(symbol: str, lang: ResearchLang, evidence_hash: str) -> str:
    return f"scryer:brief:lock:{symbol}:{lang}:{evidence_hash}"


class ResearchService:
    def __init__(
        self,
        *,
        market_repo: MarketRepo,
        evidence_builder: EvidencePackBuilder,
        llm_provider: LlmProvider,
        redis_client: Redis,
        settings: Settings,
    ) -> None:
        self._market_repo = market_repo
        self._evidence_builder = evidence_builder
        self._llm_provider = llm_provider
        self._redis = redis_client
        self._settings = settings
        self._unlock_script = self._redis.register_script(_UNLOCK_LUA)
        self._rate_limit_script = self._redis.register_script(_IP_RATE_LIMIT_LUA)
        self._daily_usage_script = self._redis.register_script(_DAILY_USAGE_LUA)

    async def _read_cached_brief_by_hash(
        self,
        symbol: str,
        lang: ResearchLang,
        evidence_hash: str,
    ) -> ResearchBriefResponse | None:
        cache_key = _brief_cache_key(symbol, lang, evidence_hash)
        raw_brief = await self._redis.get(cache_key)
        if raw_brief is None:
            return None
        try:
            model = ResearchBriefResponse.model_validate_json(raw_brief)
        except ValidationError as exc:
            logger.warning("research_brief_cache_corrupt", key=cache_key, error=str(exc))
            return None
        return model.model_copy(update={"cached": True})

    async def _store_verified_brief(self, response: ResearchBriefResponse) -> None:
        ttl = self._settings.llm_brief_cache_ttl_seconds
        cache_key = _brief_cache_key(response.symbol, response.lang, response.evidence_hash)
        latest_key = _brief_latest_key(response.symbol, response.lang)
        payload = response.model_dump_json()
        await self._redis.set(cache_key, payload, ex=ttl)
        await self._redis.set(latest_key, response.evidence_hash, ex=ttl)

    async def _check_ip_rate_limit(self, client_ip: str) -> tuple[bool, int]:
        zset_key = f"scryer:research:ratelimit:{client_ip}"
        seq_key = f"{zset_key}:seq"
        raw_result = await self._rate_limit_script(
            keys=[zset_key, seq_key],
            args=[
                _RATE_LIMIT_WINDOW_MS,
                self._settings.llm_per_ip_requests_per_hour,
                _RATE_LIMIT_WINDOW_SECONDS,
            ],
        )
        result = cast(list[int], raw_result)
        allowed = bool(int(result[0]))
        retry_after = max(1, int(result[1])) if not allowed else 0
        return allowed, retry_after

    async def _record_cb_failure(self) -> None:
        ttl = self._settings.llm_cb_cooldown_seconds
        failures = int(await self._redis.incr(_CB_FAILURES_KEY))
        await self._redis.expire(_CB_FAILURES_KEY, ttl)
        if failures >= self._settings.llm_cb_failure_threshold:
            await self._redis.set(_CB_OPEN_KEY, "1", ex=ttl)

    async def _clear_cb_failures(self) -> None:
        await self._redis.delete(_CB_FAILURES_KEY)

    async def _is_daily_budget_exceeded(self) -> bool:
        today_str = datetime.now(UTC).strftime("%Y-%m-%d")
        req_key = f"scryer:llm:daily:requests:{today_str}"
        spend_key = f"scryer:llm:daily:spend_usd:{today_str}"

        req_raw = await self._redis.get(req_key)
        spend_raw = await self._redis.get(spend_key)

        daily_requests = 0
        if req_raw is not None:
            try:
                daily_requests = int(req_raw)
            except ValueError:
                daily_requests = 0

        daily_spend = Decimal("0")
        if spend_raw is not None:
            try:
                daily_spend = Decimal(str(spend_raw))
            except (InvalidOperation, ValueError):
                daily_spend = Decimal("0")

        return (
            daily_requests >= self._settings.llm_daily_max_requests
            or daily_spend >= self._settings.llm_daily_budget_usd
        )

    async def _record_daily_usage(self, cost_usd: Decimal) -> None:
        today_str = datetime.now(UTC).strftime("%Y-%m-%d")
        req_key = f"scryer:llm:daily:requests:{today_str}"
        spend_key = f"scryer:llm:daily:spend_usd:{today_str}"
        await self._daily_usage_script(
            keys=[req_key, spend_key],
            args=[format(cost_usd, "f"), _DAILY_BUDGET_TTL_SECONDS],
        )

    def _evidence_only_response(
        self,
        evidence_pack: EvidencePack,
        lang: ResearchLang,
        *,
        reason_code: ResearchReasonCode | None,
    ) -> ResearchBriefResponse:
        return ResearchBriefResponse(
            symbol=evidence_pack.symbol,
            lang=lang,
            mode="EVIDENCE_ONLY",
            reason_code=reason_code,
            cached=False,
            evidence_hash=evidence_pack.evidence_hash,
            generated_at=int(datetime.now(UTC).timestamp()),
            model=None,
            disclaimer_code="DECISION_SUPPORT_ONLY",
            bull_insufficient_evidence=True,
            bear_insufficient_evidence=True,
            rejected_claims_count=0,
            bull_points=[],
            bear_points=[],
            sources=evidence_pack.sources,
        )

    async def get_cached_brief(
        self,
        symbol: str,
        lang: ResearchLang,
    ) -> ResearchBriefResponse:
        norm_symbol = symbol.strip().upper()
        instrument = await self._market_repo.get_instrument(norm_symbol)
        if instrument is None:
            raise InstrumentNotFoundError(norm_symbol)

        latest_key = _brief_latest_key(norm_symbol, lang)
        evidence_hash = await self._redis.get(latest_key)
        if not evidence_hash:
            raise BriefNotCachedError(norm_symbol, lang)

        cached = await self._read_cached_brief_by_hash(norm_symbol, lang, str(evidence_hash))
        if cached is None:
            raise BriefNotCachedError(norm_symbol, lang)
        return cached

    async def generate_brief(
        self,
        symbol: str,
        lang: ResearchLang,
        client_ip: str,
        force_refresh: bool = False,
    ) -> ResearchBriefResponse:
        norm_symbol = symbol.strip().upper()
        evidence_pack = await self._evidence_builder.build(norm_symbol)

        if not force_refresh:
            cached_hit = await self._read_cached_brief_by_hash(
                norm_symbol,
                lang,
                evidence_pack.evidence_hash,
            )
            if cached_hit is not None:
                return cached_hit

        lock_key = _brief_lock_key(norm_symbol, lang, evidence_pack.evidence_hash)
        lock_token = secrets.token_hex(16)
        lock_ttl = self._settings.llm_single_flight_lock_seconds
        lock_acquired = bool(await self._redis.set(lock_key, lock_token, nx=True, ex=lock_ttl))

        if not lock_acquired:
            deadline = time.monotonic() + min(float(lock_ttl), _SINGLE_FLIGHT_MAX_WAIT_SECONDS)
            while not lock_acquired and time.monotonic() < deadline:
                await asyncio.sleep(_SINGLE_FLIGHT_POLL_INTERVAL_SECONDS)
                if not force_refresh:
                    cached_hit = await self._read_cached_brief_by_hash(
                        norm_symbol,
                        lang,
                        evidence_pack.evidence_hash,
                    )
                    if cached_hit is not None:
                        return cached_hit
                lock_acquired = bool(
                    await self._redis.set(lock_key, lock_token, nx=True, ex=lock_ttl)
                )

            if not lock_acquired:
                if not force_refresh:
                    cached_hit = await self._read_cached_brief_by_hash(
                        norm_symbol,
                        lang,
                        evidence_pack.evidence_hash,
                    )
                    if cached_hit is not None:
                        return cached_hit
                raise BriefGenerationInProgressError(norm_symbol)

        try:
            if not force_refresh:
                cached_hit = await self._read_cached_brief_by_hash(
                    norm_symbol,
                    lang,
                    evidence_pack.evidence_hash,
                )
                if cached_hit is not None:
                    return cached_hit

            allowed, retry_after_seconds = await self._check_ip_rate_limit(client_ip)
            if not allowed:
                raise ResearchRateLimitedError(retry_after_seconds)

            if not evidence_pack.sources:
                return self._evidence_only_response(
                    evidence_pack,
                    lang,
                    reason_code=None,
                )

            if not (self._settings.llm_api_key or "").strip():
                return self._evidence_only_response(
                    evidence_pack,
                    lang,
                    reason_code="LLM_NOT_CONFIGURED",
                )

            if await self._redis.get(_CB_OPEN_KEY) is not None:
                return self._evidence_only_response(
                    evidence_pack,
                    lang,
                    reason_code="LLM_CIRCUIT_OPEN",
                )

            if await self._is_daily_budget_exceeded():
                return self._evidence_only_response(
                    evidence_pack,
                    lang,
                    reason_code="LLM_DAILY_BUDGET_EXCEEDED",
                )

            messages = build_research_messages(evidence_pack, lang)
            try:
                llm_result = await self._llm_provider.generate_brief(
                    messages=messages,
                    max_tokens=self._settings.llm_max_output_tokens,
                )
            except LlmUpstreamError:
                await self._record_cb_failure()
                return self._evidence_only_response(
                    evidence_pack,
                    lang,
                    reason_code="LLM_UPSTREAM_UNAVAILABLE",
                )

            await self._record_daily_usage(llm_result.cost_usd)

            try:
                verified = verify_and_filter_brief(llm_result.content, evidence_pack)
            except LlmInvalidOutputError:
                await self._record_cb_failure()
                return self._evidence_only_response(
                    evidence_pack,
                    lang,
                    reason_code="LLM_INVALID_OUTPUT",
                )

            await self._clear_cb_failures()

            response = ResearchBriefResponse(
                symbol=norm_symbol,
                lang=lang,
                mode="AI_VERIFIED",
                reason_code=None,
                cached=False,
                evidence_hash=evidence_pack.evidence_hash,
                generated_at=int(datetime.now(UTC).timestamp()),
                model=llm_result.model,
                disclaimer_code="DECISION_SUPPORT_ONLY",
                bull_insufficient_evidence=verified.bull_insufficient_evidence,
                bear_insufficient_evidence=verified.bear_insufficient_evidence,
                rejected_claims_count=verified.rejected_claims_count,
                bull_points=verified.bull_points,
                bear_points=verified.bear_points,
                sources=evidence_pack.sources,
            )
            await self._store_verified_brief(response)
            return response
        finally:
            try:
                await self._unlock_script(keys=[lock_key], args=[lock_token])
            except Exception as exc:
                logger.warning("research_brief_unlock_failed", key=lock_key, error=str(exc))
