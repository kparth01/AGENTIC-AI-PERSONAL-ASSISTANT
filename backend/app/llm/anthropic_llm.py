"""Claude through the official Anthropic SDK (Messages API, manual tool loop, streaming)."""
from __future__ import annotations

import logging

import anthropic

import os

from .base import LLMClient, LLMConfigError, LLMResponse, StreamEvent, ToolCall

logger = logging.getLogger(__name__)

# Models that take the server-side refusal fallback (`fallbacks: "default"`).
FALLBACK_MODELS = {"claude-fable-5-2", "claude-fable-5-1", "claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5"}
FALLBACK_BETA = "server-side-fallback-2026-07-01"
# Models that accept output_config.effort.
EFFORT_PREFIXES = ("claude-fable", "claude-mythos", "claude-opus", "claude-sonnet-5", "claude-haiku-5")
# Blocks that must not be echoed back when they sit before a fallback boundary.
_PRE_FALLBACK_DROP = {"thinking", "redacted_thinking", "tool_use", "server_tool_use"}


def _btype(block) -> str:
    return block.get("type", "") if isinstance(block, dict) else getattr(block, "type", "")


def replayable(content: list) -> list:
    """After a mid-output refusal fallback, drop the declined attempt's thinking and tool_use blocks
    that come before the last `fallback` block; keep that block where it is."""
    last = max((i for i, b in enumerate(content) if _btype(b) == "fallback"), default=-1)
    if last < 0:
        return list(content)
    return [b for i, b in enumerate(content) if i >= last or _btype(b) not in _PRE_FALLBACK_DROP]


def to_anthropic_messages(messages: list[dict]) -> list[dict]:
    out: list[dict] = []
    for msg in messages:
        role = msg["role"]
        if role == "user":
            if msg.get("images"):
                out.append({"role": "user", "content": [
                    *[{"type": "image", "source": {"type": "base64", "media_type": i["mime"], "data": i["data"]}}
                      for i in msg["images"]],
                    {"type": "text", "text": msg["content"]},
                ]})
            else:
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
        self._client: anthropic.AsyncAnthropic | None = None
        self.effort = effort
        self.refusal_fallback = refusal_fallback

    @property
    def client(self) -> anthropic.AsyncAnthropic:
        if self._client is None:
            if not (os.getenv("ANTHROPIC_API_KEY") or os.getenv("ANTHROPIC_AUTH_TOKEN")):
                raise LLMConfigError("ANTHROPIC_API_KEY is not set on the server, so I can't answer yet.")
            self._client = anthropic.AsyncAnthropic()  # reads ANTHROPIC_API_KEY
        return self._client

    @client.setter
    def client(self, value) -> None:
        self._client = value

    def _request(self, model, system, messages, tools, max_tokens, streaming: bool) -> tuple[dict, bool]:
        kwargs: dict = {
            "model": model,
            "max_tokens": max_tokens,
            "system": system,
            "messages": to_anthropic_messages(messages),
            # Caches the stable prefix (system prompt, tools, earlier turns) between calls.
            "cache_control": {"type": "ephemeral"},
        }
        if tools:
            specs = []
            for t in tools:
                spec = {"name": t["name"], "description": t["description"], "input_schema": t["parameters"]}
                if streaming:
                    spec["eager_input_streaming"] = True  # inputs stream as generated; validated by the registry
                specs.append(spec)
            kwargs["tools"] = specs
        if self.effort and model.startswith(EFFORT_PREFIXES):
            kwargs["output_config"] = {"effort": self.effort}
        use_beta = self.refusal_fallback and model in FALLBACK_MODELS
        if use_beta:
            kwargs["betas"] = [FALLBACK_BETA]
            kwargs["fallbacks"] = "default"
        return kwargs, use_beta

    def _parse(self, response) -> LLMResponse:
        content = list(response.content)
        last_fallback = max((i for i, b in enumerate(content) if _btype(b) == "fallback"), default=-1)
        text = "".join(b.text for b in content if _btype(b) == "text")
        # Tool calls of a declined attempt (before the fallback boundary) are not run.
        tool_calls = [
            ToolCall(id=b.id, name=b.name, arguments=dict(b.input or {}))
            for i, b in enumerate(content)
            if _btype(b) == "tool_use" and i > last_fallback
        ]
        stop = response.stop_reason or "end_turn"
        if stop == "refusal":
            details = getattr(response, "stop_details", None)
            logger.warning("Claude declined: %s", getattr(details, "category", None))
        if stop == "max_tokens" and tool_calls:
            # A tool input cut off by max_tokens may be incomplete: never run it.
            logger.warning("Reply hit max_tokens inside a tool call; not running it")
            tool_calls = []
        usage = response.usage
        cache_read = getattr(usage, "cache_read_input_tokens", 0) or 0
        cache_write = getattr(usage, "cache_creation_input_tokens", 0) or 0
        return LLMResponse(
            text=text,
            tool_calls=tool_calls,
            raw=replayable(content),
            stop_reason="tool_use" if tool_calls else stop,
            input_tokens=(usage.input_tokens or 0) + cache_read + cache_write,
            output_tokens=usage.output_tokens or 0,
            cache_read_tokens=cache_read,
            cache_write_tokens=cache_write,
        )

    async def complete(self, *, model, system, messages, tools=None, max_tokens=4096) -> LLMResponse:
        kwargs, use_beta = self._request(model, system, messages, tools, max_tokens, streaming=False)
        api = self.client.beta.messages if use_beta else self.client.messages
        return self._parse(await api.create(**kwargs))

    async def stream(self, *, model, system, messages, tools=None, max_tokens=4096):
        kwargs, use_beta = self._request(model, system, messages, tools, max_tokens, streaming=True)
        api = self.client.beta.messages if use_beta else self.client.messages
        for attempt in range(3):
            try:
                async with api.stream(**kwargs) as stream:
                    async for event in stream:
                        if event.type == "text":
                            yield StreamEvent("text", text=event.text)
                    final = await stream.get_final_message()
                break
            except ValueError:
                # Tool input JSON the SDK could not parse at all: re-issue the call (bounded).
                # API errors are not ValueError and propagate.
                if attempt == 2:
                    raise
                logger.warning("Unparseable streamed tool input; retrying the call")
                yield StreamEvent("reset")
        yield StreamEvent("final", response=self._parse(final))
