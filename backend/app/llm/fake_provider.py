"""Deterministic FakeLLMProvider for unit tests, CI, and offline benchmarks."""

from collections import deque
from collections.abc import Callable

from app.llm.base import LLMProvider, LLMRequest, LLMResponse, estimate_cost_usd


class FakeLLMProvider(LLMProvider):
    """Deterministic async LLM provider with scripted queue or handler callback."""

    def __init__(
        self,
        responses: list[str | Exception] | None = None,
        handler: Callable[[LLMRequest], str] | None = None,
        cost_table: dict[str, dict[str, float]] | None = None,
    ) -> None:
        """Initialize FakeLLMProvider with a queue of outputs/exceptions or a handler."""
        self._queue: deque[str | Exception] = deque(responses or [])
        self._handler = handler
        self._cost_table = cost_table or {
            "claude-sonnet-5-5": {"input_per_1m": 3.0, "output_per_1m": 15.0},
            "claude-haiku-5-5": {"input_per_1m": 0.8, "output_per_1m": 4.0},
        }
        self.calls: list[LLMRequest] = []

    async def complete(self, req: LLMRequest) -> LLMResponse:
        """Return scripted response or invoke deterministic handler."""
        self.calls.append(req)
        if self._queue:
            item = self._queue.popleft()
            if isinstance(item, Exception):
                raise item
            text = item
        elif self._handler is not None:
            text = self._handler(req)
        else:
            text = "{}"

        in_tok = max(1, (len(req.system_prompt) + len(req.user_prompt)) // 4)
        out_tok = max(1, len(text) // 4)
        cost = estimate_cost_usd(req.model, in_tok, out_tok, self._cost_table)
        return LLMResponse(
            text=text,
            model=req.model,
            prompt_version=req.prompt_version,
            input_tokens=in_tok,
            output_tokens=out_tok,
            cost_usd=cost,
            latency_ms=5.0,
        )
