"""Optional OpenAI / OpenAI-compatible LLM provider using httpx with timeouts and retries."""

from __future__ import annotations

import time
from typing import Any

import httpx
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


class OpenAIProvider(LLMProvider):
    """Async OpenAI /v1/chat/completions provider."""

    def __init__(
        self,
        api_key: str,
        *,
        base_url: str = "https://api.openai.com/v1",
        cost_table: dict[str, dict[str, float]] | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        """Initialize OpenAI provider with API key, base URL, and optional test transport."""
        self._api_key = api_key.strip()
        self._base_url = base_url.rstrip("/")
        self._cost_table = cost_table or {}
        self._transport = transport

    @retry(
        retry=retry_if_exception_type(TransientLLMError),
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=0.2, min=0.1, max=2.0),
        reraise=True,
    )
    async def complete(self, req: LLMRequest) -> LLMResponse:
        """Call OpenAI chat completions with timeout, transient retries, and cost accounting."""
        if not self._api_key:
            raise AppError(
                code="LLM_NOT_CONFIGURED",
                message="OPENAI_API_KEY (or LLM_API_KEY) is required for LLM_PROVIDER=openai.",
                status_code=500,
            )
        started = time.perf_counter()
        payload: dict[str, Any] = {
            "model": req.model,
            "temperature": req.temperature,
            "max_tokens": req.max_tokens,
            "messages": [
                {"role": "system", "content": req.system_prompt},
                {"role": "user", "content": req.user_prompt},
            ],
        }
        try:
            async with httpx.AsyncClient(
                timeout=req.timeout_s, transport=self._transport
            ) as client:
                resp = await client.post(
                    f"{self._base_url}/chat/completions",
                    headers={"Authorization": f"Bearer {self._api_key}"},
                    json=payload,
                )
        except (httpx.TimeoutException, httpx.ConnectError) as exc:
            raise TransientLLMError(f"Transient OpenAI error: {type(exc).__name__}") from exc

        if resp.status_code in (429, 500, 502, 503, 504):
            raise TransientLLMError(f"OpenAI HTTP {resp.status_code}")
        if resp.status_code >= 400:
            raise AppError(
                code="LLM_REQUEST_FAILED",
                message=f"OpenAI rejected request ({resp.status_code}).",
                status_code=502,
            )

        data = resp.json()
        choices = data.get("choices") or []
        text = str(((choices[0].get("message") or {}).get("content")) or "") if choices else ""
        usage = data.get("usage") or {}
        in_tok = int(usage.get("prompt_tokens") or 0)
        out_tok = int(usage.get("completion_tokens") or 0)
        return LLMResponse(
            text=text,
            model=req.model,
            prompt_version=req.prompt_version,
            input_tokens=in_tok,
            output_tokens=out_tok,
            cost_usd=estimate_cost_usd(req.model, in_tok, out_tok, self._cost_table),
            latency_ms=round((time.perf_counter() - started) * 1000, 2),
        )
