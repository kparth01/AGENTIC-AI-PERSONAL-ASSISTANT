"""Provider-neutral message and response types used by the harness.

Messages inside the harness use one shape, and each provider converts it:
  {"role": "user", "content": str}
  {"role": "assistant", "content": str, "tool_calls": [ToolCall], "raw": <provider blocks>}
  {"role": "tool", "tool_call_id": str, "name": str, "content": str, "images": [base64 png]}

"raw" holds the provider's own response blocks (for Claude: thinking + tool_use blocks) so
they are replayed unchanged within a turn, as the APIs require.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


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
    input_tokens: int = 0
    output_tokens: int = 0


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

    async def simple(self, *, model: str, prompt: str, max_tokens: int = 1024, system: str = "") -> str:
        resp = await self.complete(
            model=model,
            system=system or "You are a precise assistant. Follow the instructions exactly.",
            messages=[{"role": "user", "content": prompt}],
            max_tokens=max_tokens,
        )
        return resp.text.strip()
