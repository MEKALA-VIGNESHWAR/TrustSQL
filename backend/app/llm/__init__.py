"""LLM provider factory and exports."""

from app.config import Settings
from app.core.errors import AppError
from app.llm.anthropic_provider import AnthropicProvider
from app.llm.base import LLMProvider, LLMRequest, LLMResponse, TransientLLMError
from app.llm.fake_provider import FakeLLMProvider
from app.llm.ollama_provider import OllamaProvider


def build_llm_provider(settings: Settings) -> LLMProvider:
    """Instantiate configured LLM provider from Settings."""
    provider = settings.llm_provider.strip().lower()
    if provider == "anthropic":
        return AnthropicProvider(
            api_key=settings.llm_api_key,
            cost_table=settings.get_llm_cost_table(),
        )
    if provider == "ollama":
        return OllamaProvider(base_url=settings.ollama_url)
    if provider == "fake":
        return FakeLLMProvider(cost_table=settings.get_llm_cost_table())
    raise AppError(
        code="UNSUPPORTED_LLM_PROVIDER",
        message=f"Unsupported LLM_PROVIDER '{settings.llm_provider}'.",
        status_code=500,
    )


__all__ = [
    "AnthropicProvider",
    "FakeLLMProvider",
    "LLMProvider",
    "LLMRequest",
    "LLMResponse",
    "OllamaProvider",
    "TransientLLMError",
    "build_llm_provider",
]
