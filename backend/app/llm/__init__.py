from __future__ import annotations

from ..config import Settings
from .base import LLMClient, LLMResponse, ToolCall


def make_llm(settings: Settings) -> LLMClient:
    if settings.llm_provider == "anthropic":
        from .anthropic_llm import AnthropicLLM

        return AnthropicLLM(effort=settings.anthropic_effort, refusal_fallback=settings.anthropic_refusal_fallback)
    if settings.llm_provider in {"openai", "ollama"}:
        from .openai_llm import OpenAILLM

        return OpenAILLM(base_url=settings.openai_base_url)
    raise ValueError(f"Unknown LLM_PROVIDER {settings.llm_provider!r}; use 'anthropic' or 'openai'")


__all__ = ["LLMClient", "LLMResponse", "ToolCall", "make_llm"]
