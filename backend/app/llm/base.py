"""LLM provider interface, retry policy, cost accounting, and structured output repair."""

import json
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import TypeVar

from pydantic import BaseModel, ValidationError
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from app.core.errors import AppError
from app.llm.prompts import PROMPT_VERSION, build_structured_repair_prompt

TModel = TypeVar("TModel", bound=BaseModel)

_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE | re.DOTALL)


class TransientLLMError(Exception):
    """Retryable transient LLM failure (rate limits, timeouts, 5xx)."""


@dataclass(frozen=True)
class LLMRequest:
    """Normalized LLM completion request."""

    system_prompt: str
    user_prompt: str
    model: str
    temperature: float = 0.0
    max_tokens: int = 1200
    timeout_s: float = 30.0
    prompt_version: str = PROMPT_VERSION


@dataclass(frozen=True)
class LLMResponse:
    """Normalized LLM completion response with token and cost accounting."""

    text: str
    model: str
    prompt_version: str
    input_tokens: int
    output_tokens: int
    cost_usd: float
    latency_ms: float


def estimate_cost_usd(
    model: str,
    input_tokens: int,
    output_tokens: int,
    cost_table: dict[str, dict[str, float]],
) -> float:
    """Estimate USD cost from per-1M-token rates in env cost_table."""
    rates = cost_table.get(model)
    if not rates:
        return 0.0
    in_cost = (max(0, input_tokens) / 1_000_000.0) * rates.get("input_per_1m", 0.0)
    out_cost = (max(0, output_tokens) / 1_000_000.0) * rates.get("output_per_1m", 0.0)
    return round(in_cost + out_cost, 6)


def strip_json_fences(raw: str) -> str:
    """Strip optional markdown ```json fences from LLM output."""
    return _FENCE_RE.sub("", raw.strip()).strip()


def with_transient_retries() -> object:
    """Return tenacity retry decorator for TransientLLMError only."""
    return retry(
        retry=retry_if_exception_type(TransientLLMError),
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=0.1, min=0.05, max=2.0),
        reraise=True,
    )


class LLMProvider(ABC):
    """Abstract async LLM provider interface."""

    @abstractmethod
    async def complete(self, req: LLMRequest) -> LLMResponse:
        """Execute a single LLM completion with timeout, retries, and cost accounting."""

    async def generate_structured(
        self,
        req: LLMRequest,
        schema: type[TModel],
    ) -> tuple[TModel, LLMResponse]:
        """Parse and validate structured JSON output with at most one repair attempt."""
        first_resp = await self.complete(req)
        try:
            parsed = schema.model_validate_json(strip_json_fences(first_resp.text))
            return parsed, first_resp
        except (ValidationError, ValueError) as first_err:
            # One structured repair attempt
            sys_p, usr_p = build_structured_repair_prompt(
                raw_output=first_resp.text,
                validation_error=str(first_err),
                schema_json=json.dumps(schema.model_json_schema()),
            )
            repair_req = LLMRequest(
                system_prompt=sys_p,
                user_prompt=usr_p,
                model=req.model,
                temperature=0.0,
                max_tokens=req.max_tokens,
                timeout_s=req.timeout_s,
                prompt_version=req.prompt_version,
            )
            repair_resp = await self.complete(repair_req)
            combined_resp = LLMResponse(
                text=repair_resp.text,
                model=repair_resp.model,
                prompt_version=repair_resp.prompt_version,
                input_tokens=first_resp.input_tokens + repair_resp.input_tokens,
                output_tokens=first_resp.output_tokens + repair_resp.output_tokens,
                cost_usd=round(first_resp.cost_usd + repair_resp.cost_usd, 6),
                latency_ms=round(first_resp.latency_ms + repair_resp.latency_ms, 2),
            )
            try:
                parsed = schema.model_validate_json(strip_json_fences(repair_resp.text))
                return parsed, combined_resp
            except (ValidationError, ValueError) as second_err:
                raise AppError(
                    code="LLM_STRUCTURED_OUTPUT_INVALID",
                    message="Model failed to return valid structured JSON after repair attempt.",
                    status_code=502,
                ) from second_err
