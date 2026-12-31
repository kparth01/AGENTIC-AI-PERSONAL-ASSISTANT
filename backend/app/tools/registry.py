from __future__ import annotations

import inspect
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable


@dataclass
class ToolContext:
    session_id: str
    channel: str
    # Screenshots and other images the tools produced this turn; sent back to the user.
    images: list[str] = field(default_factory=list)
    # Web pages / PDFs a tool read, or search results it found: {"kind", "title", "url"}.
    # kind is "web", "pdf" or "browser" for pages read, "search" for search results.
    sources: list[dict] = field(default_factory=list)
    # Files made for download this turn (e.g. a zip of generated code): {"id", "name", "mime", "size"}.
    files: list[dict] = field(default_factory=list)

    def add_source(self, kind: str, url: str, title: str = "") -> None:
        self.sources.append({"kind": kind, "url": url, "title": (title or url).strip()[:200]})


@dataclass
class ToolOutput:
    text: str
    images: list[str] = field(default_factory=list)  # base64 PNGs shown to the model and the user
    is_error: bool = False


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict
    fn: Callable[..., Any | Awaitable[Any]]

    def spec(self) -> dict:
        return {"name": self.name, "description": self.description, "parameters": self.parameters}


def schema(properties: dict | None = None, required: list[str] | None = None) -> dict:
    return {"type": "object", "properties": properties or {}, "required": required or []}


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> None:
        self._tools[tool.name] = tool

    def extend(self, tools: list[Tool]) -> None:
        for t in tools:
            self.register(t)

    def specs(self) -> list[dict]:
        # Sorted, so the tool list (part of the cached prompt prefix) is byte-stable.
        return [self._tools[n].spec() for n in sorted(self._tools)]

    def names(self) -> list[str]:
        return sorted(self._tools)

    async def run(self, name: str, args: dict, ctx: ToolContext) -> ToolOutput:
        tool = self._tools.get(name)
        if tool is None:
            return ToolOutput(f"Unknown tool '{name}'. Available: {', '.join(self.names())}", is_error=True)
        if "_invalid_json" in args:
            return ToolOutput("The tool arguments were not valid JSON. Call the tool again.", is_error=True)
        allowed = set(tool.parameters.get("properties", {}))
        missing = [r for r in tool.parameters.get("required", []) if r not in args]
        if missing:
            return ToolOutput(f"Missing required argument(s): {', '.join(missing)}", is_error=True)
        clean = {k: v for k, v in args.items() if k in allowed}
        try:
            result = tool.fn(ctx, **clean)
            if inspect.isawaitable(result):
                result = await result
        except Exception as exc:  # tool errors go back to the model, not up the stack
            return ToolOutput(f"Tool '{name}' failed: {type(exc).__name__}: {exc}", is_error=True)
        if isinstance(result, ToolOutput):
            return result
        return ToolOutput(result if isinstance(result, str) else str(result))
