"""OpenAI Chat Completions, or any compatible server (Ollama at http://host:11434/v1)."""
from __future__ import annotations

import json
import os

import openai
from openai import AsyncOpenAI

from .base import LLMClient, LLMConfigError, LLMResponse, StreamEvent, ToolCall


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
            if msg.get("images"):
                out.append({"role": "user", "content": [
                    {"type": "text", "text": msg["content"]},
                    *[{"type": "image_url", "image_url": {"url": f"data:{i['mime']};base64,{i['data']}"}}
                      for i in msg["images"]],
                ]})
            else:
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
        self.base_url = base_url
        self._client: AsyncOpenAI | None = None
    @property
    def client(self) -> AsyncOpenAI:
        """Created on first use, so the app starts (and reports it clearly) before a key is set."""
        if self._client is None:
            if self.base_url:
                # Ollama ignores the key but the client insists on one.
                self._client = AsyncOpenAI(base_url=self.base_url, api_key=os.getenv("OPENAI_API_KEY") or "ollama")
            elif not os.getenv("OPENAI_API_KEY"):
                raise LLMConfigError("OPENAI_API_KEY is not set on the server, so I can't answer yet.")
            else:
                self._client = AsyncOpenAI()
        return self._client

    @client.setter
    def client(self, value: AsyncOpenAI) -> None:
        self._client = value

    @property
    def max_tokens_param(self) -> str:
        # Ollama and most compatible servers only know the older parameter name.
        return "max_tokens" if self.base_url else "max_completion_tokens"

    def _request(self, model, system, messages, tools, max_tokens) -> dict:
        kwargs: dict = {"model": model, "messages": to_openai_messages(system, messages)}
        kwargs[self.max_tokens_param] = max_tokens
        if tools:
            kwargs["tools"] = [
                {"type": "function", "function": {
                    "name": t["name"], "description": t["description"], "parameters": t["parameters"]}}
                for t in tools
            ]
        return kwargs

    @staticmethod
    def _tool_calls(raw_calls: list[tuple[str, str, str]]) -> list[ToolCall]:
        calls = []
        for call_id, name, arguments in raw_calls:
            try:
                args = json.loads(arguments or "{}")
            except json.JSONDecodeError:
                args = {"_invalid_json": arguments}
            calls.append(ToolCall(id=call_id, name=name, arguments=args))
        return calls

    @staticmethod
    def _usage(usage) -> dict:
        details = getattr(usage, "prompt_tokens_details", None)
        return {
            "input_tokens": getattr(usage, "prompt_tokens", 0) or 0,
            "output_tokens": getattr(usage, "completion_tokens", 0) or 0,
            "cache_read_tokens": (getattr(details, "cached_tokens", 0) or 0) if details else 0,
        }

    async def _create(self, **kwargs):
        """chat.completions.create, with account problems turned into a message the owner can act on."""
        try:
            return await self.client.chat.completions.create(**kwargs)
        except openai.NotFoundError as exc:
            raise LLMConfigError(f"The model {kwargs.get('model')} isn't available on this OpenAI account "
                                 "(it may be retired). Pick another model, or change MAIN_MODEL / "
                                 "AVAILABLE_MODELS on the server.") from exc
        except openai.AuthenticationError as exc:
            raise LLMConfigError("OpenAI rejected the API key (it may be expired or revoked). "
                                 "Set a new OPENAI_API_KEY on the server.") from exc

    async def complete(self, *, model, system, messages, tools=None, max_tokens=4096) -> LLMResponse:
        response = await self._create(**self._request(model, system, messages, tools, max_tokens))
        choice = response.choices[0]
        tool_calls = self._tool_calls([(tc.id, tc.function.name, tc.function.arguments)
                                       for tc in choice.message.tool_calls or []])
        return self._finish(choice.message.content or "", tool_calls, choice.finish_reason,
                            self._usage(response.usage))

    async def stream(self, *, model, system, messages, tools=None, max_tokens=4096):
        kwargs = self._request(model, system, messages, tools, max_tokens)
        kwargs["stream"] = True
        kwargs["stream_options"] = {"include_usage": True}
        text_parts: list[str] = []
        calls: dict[int, list[str]] = {}  # index -> [id, name, arguments]
        finish_reason = None
        usage: dict = {}
        async for chunk in await self._create(**kwargs):
            if chunk.usage:
                usage = self._usage(chunk.usage)
            if not chunk.choices:
                continue
            choice = chunk.choices[0]
            delta = choice.delta
            if delta.content:
                text_parts.append(delta.content)
                yield StreamEvent("text", text=delta.content)
            for tc in delta.tool_calls or []:
                slot = calls.setdefault(tc.index, ["", "", ""])
                if tc.id:
                    slot[0] = tc.id
                if tc.function and tc.function.name:
                    slot[1] = tc.function.name
                if tc.function and tc.function.arguments:
                    slot[2] += tc.function.arguments
            if choice.finish_reason:
                finish_reason = choice.finish_reason
        tool_calls = self._tool_calls([tuple(calls[i]) for i in sorted(calls)])
        yield StreamEvent("final", response=self._finish("".join(text_parts), tool_calls, finish_reason, usage))

    @staticmethod
    def _finish(text: str, tool_calls: list[ToolCall], finish_reason, usage: dict) -> LLMResponse:
        stop = {"length": "max_tokens", "content_filter": "refusal"}.get(finish_reason, "end_turn")
        if stop == "max_tokens":
            tool_calls = []  # arguments cut off mid-way: never run them
        return LLMResponse(text=text, tool_calls=tool_calls, raw=None,
                           stop_reason="tool_use" if tool_calls else stop, **usage)
