"""OpenAI Chat Completions, or any compatible server (Ollama at http://host:11434/v1)."""
from __future__ import annotations

import json
import os

from openai import AsyncOpenAI

from .base import LLMClient, LLMResponse, ToolCall


def to_openai_messages(system: str, messages: list[dict]) -> list[dict]:
    out: list[dict] = [{"role": "system", "content": system}]
    pending_images: list[str] = []
    for msg in messages:
        role = msg["role"]
        if role != "tool" and pending_images:
            # Tool messages can't carry images in this API; pass screenshots as a user turn.
            out.append({"role": "user", "content": [
                {"type": "text", "text": "Screenshot(s) from the last tool call:"},
                *[{"type": "image_url", "image_url": {"url": f"data:image/png;base64,{i}"}} for i in pending_images],
            ]})
            pending_images = []
        if role == "user":
            out.append({"role": "user", "content": msg["content"]})
        elif role == "assistant":
            entry: dict = {"role": "assistant", "content": msg.get("content") or ""}
            if msg.get("tool_calls"):
                entry["tool_calls"] = [
                    {"id": tc.id, "type": "function",
                     "function": {"name": tc.name, "arguments": json.dumps(tc.arguments)}}
                    for tc in msg["tool_calls"]
                ]
            out.append(entry)
        elif role == "tool":
            out.append({"role": "tool", "tool_call_id": msg["tool_call_id"], "content": msg.get("content") or ""})
            pending_images.extend(msg.get("images") or [])
    if pending_images:
        out.append({"role": "user", "content": [
            {"type": "text", "text": "Screenshot(s) from the last tool call:"},
            *[{"type": "image_url", "image_url": {"url": f"data:image/png;base64,{i}"}} for i in pending_images],
        ]})
    return out


class OpenAILLM(LLMClient):
    provider = "openai"

    def __init__(self, base_url: str = ""):
        kwargs = {}
        if base_url:
            kwargs["base_url"] = base_url
            # Ollama ignores the key but the client insists on one.
            kwargs["api_key"] = os.getenv("OPENAI_API_KEY") or "ollama"
        self.client = AsyncOpenAI(**kwargs)
        # Ollama and most compatible servers only know the older parameter name.
        self.max_tokens_param = "max_tokens" if base_url else "max_completion_tokens"

    async def complete(self, *, model, system, messages, tools=None, max_tokens=4096) -> LLMResponse:
        kwargs: dict = {
            "model": model,
            "messages": to_openai_messages(system, messages),
        }
        kwargs[self.max_tokens_param] = max_tokens
        if tools:
            kwargs["tools"] = [
                {"type": "function", "function": {
                    "name": t["name"], "description": t["description"], "parameters": t["parameters"]}}
                for t in tools
            ]
        response = await self.client.chat.completions.create(**kwargs)
        choice = response.choices[0]
        tool_calls: list[ToolCall] = []
        for tc in choice.message.tool_calls or []:
            try:
                args = json.loads(tc.function.arguments or "{}")
            except json.JSONDecodeError:
                args = {"_invalid_json": tc.function.arguments}
            tool_calls.append(ToolCall(id=tc.id, name=tc.function.name, arguments=args))
        stop = {"length": "max_tokens", "content_filter": "refusal"}.get(choice.finish_reason, "end_turn")
        usage = response.usage
        return LLMResponse(
            text=choice.message.content or "",
            tool_calls=tool_calls,
            raw=None,
            stop_reason="tool_use" if tool_calls else stop,
            input_tokens=getattr(usage, "prompt_tokens", 0) or 0,
            output_tokens=getattr(usage, "completion_tokens", 0) or 0,
        )
