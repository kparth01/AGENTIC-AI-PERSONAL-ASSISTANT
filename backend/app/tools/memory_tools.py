from __future__ import annotations

from ..harness.memory import CATEGORIES, LongTermMemory, ShortTermMemory
from .registry import Tool, ToolContext, schema


def make_memory_tools(long_term: LongTermMemory, short_term: ShortTermMemory) -> list[Tool]:
    def remember(ctx: ToolContext, content: str, category: str = "fact", importance: int = 3) -> str:
        mem_id, created = long_term.add(content, category, importance, source_session=ctx.session_id)
        return f"{'Saved' if created else 'Already known'} as memory #{mem_id}."

    def recall(ctx: ToolContext, query: str) -> str:
        found = long_term.search(query, limit=10)
        if not found:
            return "Nothing in permanent memory matches that."
        return "\n".join(f"#{m.id} [{m.category}, importance {m.importance}] {m.content}" for m in found)

    def forget_memory(ctx: ToolContext, memory_id: int) -> str:
        return f"Forgot memory #{memory_id}." if long_term.forget(int(memory_id)) else f"No memory #{memory_id}."

    def scratchpad_write(ctx: ToolContext, key: str, value: str) -> str:
        return short_term.note_write(ctx.session_id, key, value)

    def scratchpad_read(ctx: ToolContext) -> str:
        notes = short_term.notes(ctx.session_id)
        return "\n".join(f"{k}: {v}" for k, v in notes.items()) if notes else "Scratchpad is empty."

    return [
        Tool("remember", "Save a durable fact about the owner to PERMANENT memory (kept across all chats, web and "
             "Telegram): preferences, personal details, people, ongoing projects, or anything they ask you "
             "to remember. Write it as a standalone sentence. Never store passwords or card numbers.",
             schema({"content": {"type": "string"},
                     "category": {"type": "string", "enum": sorted(CATEGORIES)},
                     "importance": {"type": "integer", "minimum": 1, "maximum": 5,
                                    "description": "5 = core fact to always keep in mind"}},
                    ["content"]), remember),
        Tool("recall", "Search PERMANENT memory for facts about the owner.",
             schema({"query": {"type": "string"}}, ["query"]), recall),
        Tool("forget_memory", "Delete a permanent memory by its number, when the owner asks or it is wrong.",
             schema({"memory_id": {"type": "integer"}}, ["memory_id"]), forget_memory),
        Tool("scratchpad_write", "Save a TEMPORARY working note for this chat only (task progress, interim "
             "results, IDs to reuse). Notes expire automatically.",
             schema({"key": {"type": "string"}, "value": {"type": "string"}}, ["key", "value"]),
             scratchpad_write),
        Tool("scratchpad_read", "Read this chat's temporary working notes.", schema(), scratchpad_read),
    ]
