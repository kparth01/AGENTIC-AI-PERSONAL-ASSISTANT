"""Claude through the official Anthropic SDK (Messages API, manual tool loop)."""
from __future__ import annotations

import logging

import anthropic

from .base import LLMClient, LLMResponse, ToolCall

logger = logging.getLogger(__name__)

# Models that take the server-side refusal fallback (`fallbacks: "default"`).
FALLBACK_MODELS = {"claude-fable-5-2", "claude-fable-5-1", "claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5"}
FALLBACK_BETA = "server-side-fallback-2026-07-01"
# Models that accept output_config.effort.
EFFORT_PREFIXES = ("claude-fable", "claude-mythos", "claude-opus", "claude-sonnet-5", "claude-haiku-5")


def to_anthropic_messages(messages: list[dict]) -> list[dict]:
    out: list[dict] = []
    for msg in messages:
        role = msg["role"]
        if role == "user":
            out.append({"role": "user", "content": msg["content"]})
        elif role == "assistant":
            if msg.get("raw") is not None:
                # Replay Claude's own blocks (thinking, text, tool_use) unchanged.
                out.append({"role": "assistant", "content": msg["raw"]})
            else:
                blocks: list[dict] = []
                if msg.get("content"):
                    blocks.append({"type": "text", "text": msg["content"]})
                for tc in msg.get("tool_calls") or []:
                    blocks.append({"type": "tool_use", "id": tc.id, "name": tc.name, "input": tc.arguments})
                out.append({"role": "assistant", "content": blocks or msg.get("content", "")})
        elif role == "tool":
            content: list[dict] = [{"type": "text", "text": msg.get("content") or "(empty result)"}]
            for img in msg.get("images") or []:
                content.append({"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": img}})
            block = {"type": "tool_result", "tool_use_id": msg["tool_call_id"], "content": content}
            if msg.get("is_error"):
                block["is_error"] = True
            # All results of one assistant turn go back in a single user message.
            if out and out[-1]["role"] == "user" and isinstance(out[-1]["content"], list) and \
                    out[-1]["content"] and out[-1]["content"][0].get("type") == "tool_result":
                out[-1]["content"].append(block)
            else:
                out.append({"role": "user", "content": [block]})
    return out


class AnthropicLLM(LLMClient):
    provider = "anthropic"

    def __init__(self, effort: str = "medium", refusal_fallback: bool = True):
        self.client = anthropic.AsyncAnthropic()  # reads ANTHROPIC_API_KEY
        self.effort = effort
        self.refusal_fallback = refusal_fallback

    async def complete(self, *, model, system, messages, tools=None, max_tokens=4096) -> LLMResponse:
        kwargs: dict = {
            "model": model,
            "max_tokens": max_tokens,
            "system": system,
            "messages": to_anthropic_messages(messages),
            # Caches the stable prefix (system prompt, tools, earlier turns) between calls.
            "cache_control": {"type": "ephemeral"},
        }
        if tools:
            kwargs["tools"] = [
                {"name": t["name"], "description": t["description"], "input_schema": t["parameters"]}
                for t in tools
            ]
        if self.effort and model.startswith(EFFORT_PREFIXES):
            kwargs["output_config"] = {"effort": self.effort}

        if self.refusal_fallback and model in FALLBACK_MODELS:
            response = await self.client.beta.messages.create(
                betas=[FALLBACK_BETA], fallbacks="default", **kwargs
            )
        else:
            response = await self.client.messages.create(**kwargs)

        text = "".join(b.text for b in response.content if getattr(b, "type", "") == "text")
        tool_calls = [
            ToolCall(id=b.id, name=b.name, arguments=dict(b.input or {}))
            for b in response.content
            if getattr(b, "type", "") == "tool_use"
        ]
        stop = response.stop_reason or "end_turn"
        if stop == "refusal":
            details = getattr(response, "stop_details", None)
            logger.warning("Claude declined: %s", getattr(details, "category", None))
        usage = response.usage
        input_tokens = (usage.input_tokens or 0) + (getattr(usage, "cache_read_input_tokens", 0) or 0) + \
            (getattr(usage, "cache_creation_input_tokens", 0) or 0)
        return LLMResponse(
            text=text,
            tool_calls=tool_calls,
            raw=response.content,
            stop_reason="tool_use" if tool_calls else stop,
            input_tokens=input_tokens,
            output_tokens=usage.output_tokens or 0,
        )
