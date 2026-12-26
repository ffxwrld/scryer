from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol

import httpx
import structlog

from scryer.config import Settings

logger = structlog.get_logger(__name__)

_ONE_MILLION = Decimal("1000000")


class LlmUpstreamError(Exception):
    """Raised when the upstream LLM API fails, times out, or returns an invalid envelope."""


@dataclass(frozen=True, slots=True)
class LlmGenerationResult:
    content: str
    model: str
    prompt_tokens: int
    completion_tokens: int
    cost_usd: Decimal


class LlmProvider(Protocol):
    async def generate_brief(
        self,
        *,
        messages: Sequence[Mapping[str, str]],
        max_tokens: int,
    ) -> LlmGenerationResult: ...


def _safe_non_negative_int(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        return 0
    return max(0, value)


class OpenAICompatibleLlmProvider:
    def __init__(
        self,
        settings: Settings,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._settings = settings
        if http_client is not None:
            self._http = http_client
            self._owns_client = False
        else:
            self._http = httpx.AsyncClient(timeout=settings.llm_timeout_seconds)
            self._owns_client = True

    async def aclose(self) -> None:
        if self._owns_client:
            await self._http.aclose()

    async def generate_brief(
        self,
        *,
        messages: Sequence[Mapping[str, str]],
        max_tokens: int,
    ) -> LlmGenerationResult:
        api_key = (self._settings.llm_api_key or "").strip()
        if not api_key:
            raise LlmUpstreamError("LLM API key is not configured")

        base_url = self._settings.llm_base_url.rstrip("/")
        url = f"{base_url}/chat/completions"
        payload = {
            "model": self._settings.llm_model,
            "messages": [dict(message) for message in messages],
            "max_tokens": max_tokens,
            "temperature": 0.2,
            "response_format": {"type": "json_object"},
        }
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

        try:
            response = await self._http.post(
                url,
                json=payload,
                headers=headers,
                timeout=self._settings.llm_timeout_seconds,
            )
        except httpx.TimeoutException as exc:
            logger.warning(
                "llm_upstream_timeout",
                model=self._settings.llm_model,
                timeout_seconds=self._settings.llm_timeout_seconds,
            )
            raise LlmUpstreamError("Upstream LLM request timed out") from exc
        except httpx.HTTPError as exc:
            logger.warning(
                "llm_upstream_transport_error",
                model=self._settings.llm_model,
                error_type=type(exc).__name__,
            )
            raise LlmUpstreamError("Upstream LLM transport error") from exc

        if response.status_code >= 400:
            logger.warning(
                "llm_upstream_http_error",
                model=self._settings.llm_model,
                status_code=response.status_code,
            )
            raise LlmUpstreamError(f"Upstream LLM returned HTTP {response.status_code}")

        try:
            data = response.json()
        except ValueError as exc:
            logger.warning(
                "llm_upstream_non_json_response",
                model=self._settings.llm_model,
            )
            raise LlmUpstreamError("Upstream LLM returned non-JSON response") from exc

        if not isinstance(data, dict):
            raise LlmUpstreamError("Upstream LLM response must be a JSON object")

        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            raise LlmUpstreamError("Upstream LLM response missing choices")

        first_choice = choices[0]
        if not isinstance(first_choice, dict):
            raise LlmUpstreamError("Upstream LLM choice must be an object")

        message = first_choice.get("message")
        if not isinstance(message, dict):
            raise LlmUpstreamError("Upstream LLM choice missing message")

        content = message.get("content")
        if not isinstance(content, str):
            raise LlmUpstreamError("Upstream LLM response missing string message.content")

        usage = data.get("usage")
        prompt_tokens = 0
        completion_tokens = 0
        if isinstance(usage, dict):
            prompt_tokens = _safe_non_negative_int(usage.get("prompt_tokens"))
            completion_tokens = _safe_non_negative_int(usage.get("completion_tokens"))

        raw_model = data.get("model")
        model = (
            raw_model.strip()
            if isinstance(raw_model, str) and raw_model.strip()
            else self._settings.llm_model
        )

        cost_usd = (
            (Decimal(prompt_tokens) * self._settings.llm_input_cost_per_1m_usd)
            + (Decimal(completion_tokens) * self._settings.llm_output_cost_per_1m_usd)
        ) / _ONE_MILLION

        return LlmGenerationResult(
            content=content,
            model=model,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cost_usd=cost_usd,
        )
