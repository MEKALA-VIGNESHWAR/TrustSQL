"""Optional local Ollama LLM provider using httpx with timeouts and transient retries."""

import time

import httpx
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from app.core.errors import AppError
from app.llm.base import LLMProvider, LLMRequest, LLMResponse, TransientLLMError


class OllamaProvider(LLMProvider):
    """Async Ollama /api/chat provider."""

    def __init__(self, base_url: str = "http://localhost:11434") -> None:
        """Initialize Ollama provider with base URL."""
        self._base_url = base_url.rstrip("/")

    @retry(
        retry=retry_if_exception_type(TransientLLMError),
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=0.5, min=0.5, max=4.0),
        reraise=True,
    )
    async def complete(self, req: LLMRequest) -> LLMResponse:
        """Call Ollama /api/chat with timeout and transient-only retries."""
        started = time.perf_counter()
        payload = {
            "model": req.model,
            "stream": False,
            "options": {"temperature": req.temperature},
            "messages": [
                {"role": "system", "content": req.system_prompt},
                {"role": "user", "content": req.user_prompt},
            ],
        }
        try:
            async with httpx.AsyncClient(timeout=req.timeout_s) as client:
                resp = await client.post(f"{self._base_url}/api/chat", json=payload)
        except (httpx.TimeoutException, httpx.ConnectError) as exc:
            raise TransientLLMError(f"Transient Ollama error: {type(exc).__name__}") from exc

        if resp.status_code >= 500:
            raise TransientLLMError(f"Ollama HTTP {resp.status_code}")
        if resp.status_code >= 400:
            raise AppError(
                code="LLM_REQUEST_FAILED",
                message=f"Ollama rejected request ({resp.status_code}).",
                status_code=502,
            )

        data = resp.json()
        text = str((data.get("message") or {}).get("content") or "")
        in_tok = int(data.get("prompt_eval_count") or 0)
        out_tok = int(data.get("eval_count") or 0)
        return LLMResponse(
            text=text,
            model=req.model,
            prompt_version=req.prompt_version,
            input_tokens=in_tok,
            output_tokens=out_tok,
            cost_usd=0.0,
            latency_ms=round((time.perf_counter() - started) * 1000, 2),
        )
