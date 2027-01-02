"""Optional Google Gemini LLM provider using httpx with timeouts and transient retries."""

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


class GeminiProvider(LLMProvider):
    """Async Google Gemini generateContent REST provider."""

    def __init__(
        self,
        api_key: str,
        *,
        base_url: str = "https://generativelanguage.googleapis.com/v1beta",
        cost_table: dict[str, dict[str, float]] | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        """Initialize Gemini provider with API key and optional custom transport."""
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
        """Call Gemini generateContent with timeout, retries, and token accounting."""
        if not self._api_key:
            raise AppError(
                code="LLM_NOT_CONFIGURED",
                message="GEMINI_API_KEY (or LLM_API_KEY) is required for LLM_PROVIDER=gemini.",
                status_code=500,
            )
        started = time.perf_counter()
        url = f"{self._base_url}/models/{req.model}:generateContent"
        payload: dict[str, Any] = {
            "systemInstruction": {"parts": [{"text": req.system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": req.user_prompt}]}],
            "generationConfig": {
                "temperature": req.temperature,
                "maxOutputTokens": req.max_tokens,
            },
        }
        try:
            async with httpx.AsyncClient(
                timeout=req.timeout_s, transport=self._transport
            ) as client:
                resp = await client.post(
                    url,
                    headers={"x-goog-api-key": self._api_key},
                    json=payload,
                )
        except (httpx.TimeoutException, httpx.ConnectError) as exc:
            raise TransientLLMError(f"Transient Gemini error: {type(exc).__name__}") from exc

        if resp.status_code in (429, 500, 502, 503, 504):
            raise TransientLLMError(f"Gemini HTTP {resp.status_code}")
        if resp.status_code >= 400:
            raise AppError(
                code="LLM_REQUEST_FAILED",
                message=f"Gemini rejected request ({resp.status_code}).",
                status_code=502,
            )

        data = resp.json()
        candidates = data.get("candidates") or []
        parts = ((candidates[0].get("content") or {}).get("parts") or []) if candidates else []
        text = "".join(str(p.get("text") or "") for p in parts)
        usage = data.get("usageMetadata") or {}
        in_tok = int(usage.get("promptTokenCount") or 0)
        out_tok = int(usage.get("candidatesTokenCount") or 0)
        return LLMResponse(
            text=text,
            model=req.model,
            prompt_version=req.prompt_version,
            input_tokens=in_tok,
            output_tokens=out_tok,
            cost_usd=estimate_cost_usd(req.model, in_tok, out_tok, self._cost_table),
            latency_ms=round((time.perf_counter() - started) * 1000, 2),
        )
