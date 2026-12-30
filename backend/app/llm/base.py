"""Provider-neutral message, response and usage types used by the harness.

Messages inside the harness use one shape, and each provider converts it:
  {"role": "user", "content": str}
  {"role": "assistant", "content": str, "tool_calls": [ToolCall], "raw": <provider blocks>}
  {"role": "tool", "tool_call_id": str, "name": str, "content": str, "images": [base64 png]}

"raw" holds the provider's own response blocks (for Claude: thinking + tool_use blocks) so
they are replayed unchanged within a turn, as the APIs require.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from typing import Any, AsyncIterator


class LLMConfigError(RuntimeError):
    """The provider can't be called as configured (e.g. no API key). Shown to the owner as-is."""


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class LLMResponse:
    text: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    raw: Any = None
    stop_reason: str = "end_turn"  # end_turn | tool_use | max_tokens | refusal
    input_tokens: int = 0          # all input tokens, cached ones included
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0


@dataclass
class StreamEvent:
    type: str                      # "text" (a delta), "reset" (discard streamed text), or "final"
    text: str = ""
    response: LLMResponse | None = None


@dataclass
class Usage:
    """Tokens spent in one turn, across every model call (main and housekeeping)."""

    model_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    web_searches: int = 0
    search_result_tokens: int = 0   # tokens of search results added to the context
    pages_read: int = 0
    page_tokens: int = 0            # tokens of fetched / browsed page text added to the context

    def add(self, resp: LLMResponse) -> None:
        self.model_calls += 1
        self.input_tokens += resp.input_tokens
        self.output_tokens += resp.output_tokens
        self.cache_read_tokens += resp.cache_read_tokens
        self.cache_write_tokens += resp.cache_write_tokens

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens

    def to_dict(self) -> dict:
        return {**asdict(self), "total_tokens": self.total_tokens}


class LLMClient(ABC):
    provider: str = ""

    @abstractmethod
    async def complete(
        self,
        *,
        model: str,
        system: str,
        messages: list[dict],
        tools: list[dict] | None = None,
        max_tokens: int = 4096,
    ) -> LLMResponse:
        """One model call. `tools` are JSON-schema tool specs: {name, description, parameters}."""

    async def stream(
        self,
        *,
        model: str,
        system: str,
        messages: list[dict],
        tools: list[dict] | None = None,
        max_tokens: int = 4096,
    ) -> AsyncIterator[StreamEvent]:
        """Same call, streamed: text deltas, then one "final" event. Providers override this."""
        resp = await self.complete(model=model, system=system, messages=messages, tools=tools,
                                   max_tokens=max_tokens)
        if resp.text:
            yield StreamEvent("text", text=resp.text)
        yield StreamEvent("final", response=resp)

    async def simple(self, *, model: str, prompt: str, max_tokens: int = 1024, system: str = "",
                     usage: Usage | None = None) -> str:
        resp = await self.complete(
            model=model,
            system=system or "You are a precise assistant. Follow the instructions exactly.",
            messages=[{"role": "user", "content": prompt}],
            max_tokens=max_tokens,
        )
        if usage is not None:
            usage.add(resp)
        return resp.text.strip()
