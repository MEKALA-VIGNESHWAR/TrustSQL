"""Anthropic LLM provider using AsyncAnthropic with timeouts, retries, and cost accounting."""

import time

import anthropic
from anthropic.types import TextBlock
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from app.core.errors import AppError
from app.llm.base import (
    LLMProvider,
    LLMRequest,
    LLMResponse,
    TransientLLMError,
    estimate_cost_usd,
)


class AnthropicProvider(LLMProvider):
    """Async Anthropic Messages API provider."""

    def __init__(
        self,
        api_key: str,
        cost_table: dict[str, dict[str, float]] | None = None,
    ) -> None:
        """Initialize provider with API key and env-derived cost table."""
        if not api_key or api_key.startswith("replace-with-"):
            raise AppError(
                code="LLM_CONFIG_ERROR",
                message="LLM_API_KEY must be configured for Anthropic provider.",
                status_code=500,
            )
        self._client = anthropic.AsyncAnthropic(api_key=api_key)
        self._cost_table = cost_table or {}

    @retry(
        retry=retry_if_exception_type(TransientLLMError),
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=0.5, min=0.5, max=4.0),
        reraise=True,
    )
    async def complete(self, req: LLMRequest) -> LLMResponse:
        """Call Anthropic Messages API with timeout and transient-only retries."""
        started = time.perf_counter()
        try:
            msg = await self._client.messages.create(
                model=req.model,
                max_tokens=req.max_tokens,
                system=req.system_prompt,
                messages=[{"role": "user", "content": req.user_prompt}],
                timeout=req.timeout_s,
            )
        except (
            anthropic.APITimeoutError,
            anthropic.APIConnectionError,
            anthropic.RateLimitError,
            anthropic.InternalServerError,
        ) as exc:
            raise TransientLLMError(f"Transient Anthropic error: {type(exc).__name__}") from exc
        except anthropic.APIStatusError as exc:
            if exc.status_code >= 500 or exc.status_code == 429:
                raise TransientLLMError(f"Anthropic HTTP {exc.status_code}") from exc
            raise AppError(
                code="LLM_REQUEST_FAILED",
                message=f"LLM provider rejected request ({exc.status_code}).",
                status_code=502,
            ) from exc

        text_parts = [
            block.text for block in msg.content if isinstance(block, TextBlock)
        ]
        text = "".join(text_parts)
        in_tok = int(getattr(msg.usage, "input_tokens", 0) or 0)
        out_tok = int(getattr(msg.usage, "output_tokens", 0) or 0)
        cost = estimate_cost_usd(req.model, in_tok, out_tok, self._cost_table)
        return LLMResponse(
            text=text,
            model=req.model,
            prompt_version=req.prompt_version,
            input_tokens=in_tok,
            output_tokens=out_tok,
            cost_usd=cost,
            latency_ms=round((time.perf_counter() - started) * 1000, 2),
        )
