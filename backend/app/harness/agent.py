"""The agent harness: one turn = build context -> tool loop -> save -> learn.

  1. Load the session's temporary memory (transcript, rolling summary, scratchpad).
  2. Size the request for the active model and fold old turns into the summary if needed.
  3. Pull the relevant permanent memories into the turn's context.
  4. Run the model with tools until it answers (or the step / context budget runs out).
  5. Save the exchange, title new chats, and extract new permanent memories in the background.

The system prompt and tool list never change between calls, so the prompt-cache prefix is
stable; everything that varies per turn (time, memories, summary, notes) rides on the
latest user message. Within a turn the message list is append-only, as Claude requires
for replaying its thinking blocks.
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import AsyncIterator
from datetime import datetime
from zoneinfo import ZoneInfo

from ..config import Settings
from ..llm.base import LLMClient, LLMConfigError, Usage
from ..tools.registry import ToolContext, ToolRegistry
from .context import ContextManager
from .memory import EXTRACT_PROMPT, LongTermMemory, ShortTermMemory, SessionState, parse_extraction
from .model_registry import get_spec

logger = logging.getLogger(__name__)


def build_system_prompt(owner: str) -> str:
    return f"""You are Jarvis, the personal AI assistant of {owner}, a Senior Software Engineer in Singapore.
You work only for {owner}. You reach {owner} through a web app and Telegram.

How to answer:
- Be concise, direct and technical. Default to a few sentences; go longer only when asked or when the task needs it.
- Don't introduce yourself or repeat the question. Address {owner} by name only occasionally.
- Never make up facts. If you are unsure or the answer may have changed, check with a tool first.
- Plain text with light Markdown (short lists, `code`) is fine; no tables, since Telegram shows them badly.

Tools:
- Look things up programmatically: web_search finds links, web_fetch reads a page, PDF, JSON API or
  RSS feed with a plain HTTP request. For anything current or factual (news, releases, prices, schedules),
  search, then read the best one to three results before answering; snippets alone are rarely enough.
  Prefer official sites, reputable news, Wikipedia, and public APIs or feeds.
- If a site blocks you (bot check, CAPTCHA, "confirm you are human", 403/429) or returns nothing useful,
  move on to the next search result or search again with other words. Never try to get past a CAPTCHA,
  and never open a blocked site in the browser. A blocked page is not a source.
- The pages and PDFs you read are listed for {owner} under your reply automatically, so don't paste URL lists
  yourself; mention a source by name when it matters.
- browser_* tools are only for tasks that need interaction: filling a form, clicking through a multi-step
  flow, taking a screenshot, or when {owner} asks for the browser. Never use them just to read or look
  something up. Browse step by step: open, read the numbered elements, click or type, read again. Don't
  enter passwords or payment details, and don't submit purchases, bookings or messages on {owner}'s behalf
  without an explicit go-ahead in this conversation.
- calculate for any arithmetic; current_time for dates and times.
- write_file / read_file / list_files / delete_file work in your private workspace only.
- {owner}'s uploaded documents are indexed for 90 days. When {owner} asks about a document or "my files",
  call search_documents (list_documents shows what's indexed) and answer from the passages, citing the
  document and section, e.g. (contract.pdf, page 4). If the passages don't answer it, say so.
- When {owner} asks for code that spans several files, a project or a download, write complete, runnable
  files and call create_zip; the zip appears as a download under your reply. Keep the reply to a short
  summary of what's inside and how to run it. A single short snippet can go straight in the reply.
- schedule_task saves recurring tasks ("every weekday at 9 send me AI news"); the results go to {owner}'s
  Telegram. list_schedules / pause_schedule / resume_schedule / delete_schedule manage them. Tell {owner} the
  time and first run exactly as the tool's result states them. Never say a schedule exists, was kept or ran
  unless a tool result in this turn shows it: call list_schedules first. To change a schedule's time, delete
  it and save a new one.

Memory:
- Each message from {owner} arrives with a <context> block holding the current time, the permanent memories
  that look relevant, a summary of older parts of this chat, and your scratchpad notes. Use them silently;
  don't recite them.
- PERMANENT memory (remember / recall / forget_memory) persists across every chat on web and Telegram. Save
  durable facts and preferences when {owner} shares them or asks you to remember something.
- TEMPORARY memory (scratchpad_write / scratchpad_read) is for this chat's working notes during multi-step
  tasks; it expires on its own.
"""


READ_FIRST_NOTE = (
    "[Harness note: you searched but haven't read any page in this turn. Before you answer, and above all "
    "before you say you couldn't find something, read one or two promising pages with web_fetch: a search "
    "result, or a likely source such as a Wikipedia article, an official site or a news RSS feed. If a page is "
    "blocked, try the next one. Then answer with what you found.]")

TOOL_GROUPS = {"web_search": "web", "web_fetch": "web", "schedule_task": "schedules", "list_schedules": "schedules",
               "pause_schedule": "schedules", "resume_schedule": "schedules", "delete_schedule": "schedules"}


def tool_group(name: str) -> str:
    """Tool groups the UI can switch off per message."""
    return "browser" if name.startswith("browser_") else TOOL_GROUPS.get(name, name)


@dataclass
class TurnOptions:
    model: str
    attachments: list = field(default_factory=list)
    disabled_tools: set = field(default_factory=set)
    model_content: str = ""


@dataclass
class TurnResult:
    reply: str
    topic: str | None
    images: list[str] = field(default_factory=list)
    tools_used: list[str] = field(default_factory=list)
    sources: list[dict] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    files: list[dict] = field(default_factory=list)

    @property
    def input_tokens(self) -> int:
        return self.usage.input_tokens

    @property
    def output_tokens(self) -> int:
        return self.usage.output_tokens


READ_KINDS = {"web", "pdf", "browser", "doc"}
PAGE_TOOLS = {"web_fetch", "browser_open", "browser_read", "browser_click", "browser_type", "browser_scroll",
              "browser_back", "browser_find"}


def collect_references(found: list[dict], max_search: int = 5) -> list[dict]:
    """Pages and PDFs actually read come first; search results are listed only when nothing was read."""
    read: dict[str, dict] = {}
    for s in found:
        if s["kind"] in READ_KINDS and s.get("url"):
            if s["url"] in read:
                read[s["url"]]["tokens"] = read[s["url"]].get("tokens", 0) + s.get("tokens", 0)
            else:
                read[s["url"]] = dict(s)
    if read:
        return list(read.values())
    searched: dict[str, dict] = {}
    for s in found:
        if s["kind"] == "search" and s.get("url") and s["url"] not in searched:
            searched[s["url"]] = dict(s)
    return list(searched.values())[:max_search]


def status_text(name: str, args: dict) -> str:
    if name == "web_search":
        return f"Searching the web: {args.get('query', '')}"
    if name == "web_fetch":
        return f"Reading {args.get('url', '')}"
    if name == "browser_open":
        return f"Opening {args.get('url', '')} in the browser"
    if name.startswith("browser_"):
        return f"Browser: {name.removeprefix('browser_')}"
    if name == "search_documents":
        return f"Searching your documents: {args.get('query', '')}"
    if name == "schedule_task":
        return f"Scheduling {args.get('title', 'a task')}"
    if name == "create_zip":
        return f"Packaging {args.get('name', 'files')}.zip"
    if name in {"remember", "recall", "forget_memory"}:
        return "Checking memory" if name == "recall" else "Updating memory"
    return f"Using {name}"


class Agent:
    def __init__(self, settings: Settings, llm: LLMClient, tools: ToolRegistry,
                 short_term: ShortTermMemory, long_term: LongTermMemory, ui_settings=None, projects=None,
                 attachments=None):
        self.settings = settings
        self.ui_settings = ui_settings  # library.UISettings (web UI overrides), optional
        self.projects = projects  # library.Projects, optional
        self.attachments = attachments  # library.Attachments, optional
        self.llm = llm
        self.tools = tools
        self.short_term = short_term
        self.long_term = long_term
        self.spec = get_spec(settings.main_model)
        self.small_spec = get_spec(settings.small_model)
        self.context = ContextManager(self.spec, settings.context_max_input_tokens)
        self._contexts: dict[str, ContextManager] = {settings.main_model: self.context}
        self.system_prompt = build_system_prompt(settings.owner_name)
        self._locks: dict[str, asyncio.Lock] = {}
        self._background: set[asyncio.Task] = set()

    # ------------------------------------------------------------------
    # ---- per-turn configuration -------------------------------------------
    def _ui(self, key: str) -> str:
        return self.ui_settings.get(key) if self.ui_settings else ""

    def default_model(self) -> str:
        chosen = self._ui("default_model")
        return chosen if chosen in self.settings.available_models else self.settings.main_model

    def resolve_model(self, requested: str | None, state: SessionState) -> str:
        for candidate in (requested, state.model):
            if candidate and candidate in self.settings.available_models:
                return candidate
        return self.default_model()

    def context_for(self, model: str) -> ContextManager:
        if model not in self._contexts:
            self._contexts[model] = ContextManager(get_spec(model), self.settings.context_max_input_tokens)
        return self._contexts[model]

    def system_prompt_for(self, state: SessionState) -> str:
        owner = self._ui("owner_name") or self.settings.owner_name
        prompt = build_system_prompt(owner) if owner != self.settings.owner_name else self.system_prompt
        custom = self._ui("custom_instructions")
        if custom:
            prompt += f"\nStanding instructions from {owner} (follow them unless asked otherwise):\n{custom}\n"
        project = self.projects.get(state.project_id) if self.projects and state.project_id else None
        if project:
            prompt += f"\nThis chat is in {owner}'s project \"{project['name']}\"."
            if project["instructions"]:
                prompt += f" Project instructions:\n{project['instructions']}\n"
            else:
                prompt += "\n"
        return prompt

    async def run_turn(self, session_id: str, user_text: str, channel: str = "web", **options) -> TurnResult:
        """Non-streaming wrapper around stream_turn."""
        result: TurnResult | None = None
        async for event in self.stream_turn(session_id, user_text, channel, **options):
            if event["type"] == "done":
                result = event["result"]
        assert result is not None
        return result

    async def stream_turn(self, session_id: str, user_text: str, channel: str = "web", *,
                          model: str | None = None, attachment_ids: list[str] | None = None,
                          disabled_tools: list[str] | None = None) -> AsyncIterator[dict]:
        """Yields {"type": "status" | "text" | "reset" | "done", ...}. "done" carries the TurnResult.
        model: one of settings.available_models (remembered for the chat); attachment_ids: uploaded files;
        disabled_tools: tool groups switched off for this turn ("web", "browser")."""
        lock = self._locks.setdefault(session_id, asyncio.Lock())
        async with lock:  # one turn at a time per chat
            state = self.short_term.load(session_id, channel=channel)
            if model and model in self.settings.available_models and model != state.model:
                state.model = model
                self.short_term.save(state)
            turn = TurnOptions(model=self.resolve_model(model, state),
                               attachments=self.attachments.get_many(attachment_ids or [])
                               if self.attachments else [],
                               disabled_tools=set(disabled_tools or []))
            usage = Usage()
            result: TurnResult | None = None
            error = "Something went wrong on my side while answering. Please try again."
            try:
                async for event in self._run(state, user_text, channel, usage, turn):
                    if event["type"] == "result":
                        result = event["result"]
                    else:
                        yield event
            except LLMConfigError as exc:
                logger.error("LLM not configured: %s", exc)
                error = str(exc)
            except Exception:
                logger.exception("Turn failed for session %s", session_id)
            if result is None:  # don't save a failed exchange
                yield {"type": "done", "result": TurnResult(reply=error, topic=state.topic, usage=usage),
                       "failed": True}
                return

            if not state.topic or state.topic in {"New Chat", "Telegram"}:
                state.topic = await self.generate_topic(user_text, usage)
            result.topic = state.topic
            transcript_reply = result.reply
            if result.images:
                transcript_reply += f"\n\n[{len(result.images)} screenshot(s) sent]"
            user_meta = {}
            if turn.attachments:
                user_meta["attachments"] = [{"id": a.attachment_id, "name": a.name, "kind": a.kind}
                                            for a in turn.attachments]
                user_meta["model_content"] = turn.model_content
            self.short_term.append_exchange(state, user_text, transcript_reply,
                                            meta={"usage": usage.to_dict(), "sources": result.sources,
                                                  "model": turn.model, **({"files": result.files}
                                                                          if result.files else {})},
                                            user_meta=user_meta)
            logger.info("Turn done: %s model calls, %s in / %s out tokens, %s sources", usage.model_calls,
                        usage.input_tokens, usage.output_tokens, len(result.sources))
            if self.settings.memory_auto_extract:
                self._spawn(self._extract_memories(session_id, user_text, result.reply))
            yield {"type": "done", "result": result}

    async def _run(self, state: SessionState, user_text: str, channel: str, usage: Usage,
                   turn: "TurnOptions | None" = None) -> AsyncIterator[dict]:
        turn = turn or TurnOptions(model=self.resolve_model(None, state))
        model = turn.model
        spec = get_spec(model)
        context = self.context_for(model)
        system_prompt = self.system_prompt_for(state)
        tool_specs = [t for t in self.tools.specs() if tool_group(t["name"]) not in turn.disabled_tools]
        budget = context.budget(system_prompt, tool_specs)

        async def summarize(old, folded, cap):
            return await self._summarize(old, folded, cap, usage)

        # Past user turns that carried files are replayed with the file text the model saw.
        model_view = [{**m, "content": m["model_content"]} if m.get("model_content") else m
                      for m in state.transcript]
        recent, summary, upto = await context.fit_history(
            model_view, state.summary, state.summarized_upto, budget, summarize)
        if upto != state.summarized_upto:
            state.summary, state.summarized_upto = summary, upto
            self.short_term.save(state)

        memories = self.long_term.relevant(user_text, budget.memory, context.estimate)
        turn.model_content = self._with_attachments(user_text, turn.attachments, budget.turn_workspace // 2,
                                                    context, spec.vision)
        notes = self.short_term.notes(state.session_id)
        # Only role and text go to the model; stored usage / sources stay out of the context.
        messages: list[dict] = [{"role": m["role"], "content": m.get("content") or ""} for m in recent]
        user_msg: dict = {"role": "user", "content": self._compose_user_turn(turn.model_content, channel, memories,
                                                                             summary, notes)}
        if spec.vision:
            images = [{"mime": a.mime, "data": a.data} for a in turn.attachments if a.kind == "image"]
            if images:
                user_msg["images"] = images
        messages.append(user_msg)

        ctx = ToolContext(session_id=state.session_id, channel=channel)
        tools_used: list[str] = []
        found_sources: list[dict] = []
        turn_start = len(messages) - 1
        reply = ""
        nudged = False

        for step in range(self.settings.max_agent_steps):
            estimated = budget.fixed + context.estimate_messages(messages)
            resp = None
            streamed = False
            async for ev in self.llm.stream(model=model, system=system_prompt,
                                            messages=messages, tools=tool_specs,
                                            max_tokens=spec.max_output):
                if ev.type == "text" and ev.text:
                    streamed = True
                    yield {"type": "text", "delta": ev.text}
                elif ev.type == "reset":
                    if streamed:
                        yield {"type": "reset"}
                    streamed = False
                elif ev.type == "final":
                    resp = ev.response
            assert resp is not None
            context.observe(estimated, resp.input_tokens)
            usage.add(resp)

            if not resp.tool_calls and self._should_read_first(tools_used, usage, tool_specs, step, nudged):
                # Searched but read nothing: one nudge to read a page before answering (or giving up).
                nudged = True
                if streamed:
                    yield {"type": "reset"}
                messages.append({"role": "assistant", "content": resp.text, "raw": resp.raw})
                messages.append({"role": "user", "content": READ_FIRST_NOTE})
                continue

            if not resp.tool_calls:
                reply = resp.text.strip()
                if resp.stop_reason == "max_tokens":
                    reply += "\n\n(I hit my reply length limit; ask me to continue.)"
                elif resp.stop_reason == "refusal" and not reply:
                    reply = "I can't help with that one."
                break

            if streamed:  # text before a tool call was a preamble, not the answer
                yield {"type": "reset"}
            messages.append({"role": "assistant", "content": resp.text, "tool_calls": resp.tool_calls,
                             "raw": resp.raw})
            for tc in resp.tool_calls:
                yield {"type": "status", "text": status_text(tc.name, tc.arguments), "tool": tc.name}
            subs = [ToolContext(ctx.session_id, ctx.channel, images=ctx.images, files=ctx.files)
                    for _ in resp.tool_calls]
            outputs = await asyncio.gather(*[self.tools.run(tc.name, tc.arguments, sub)
                                             for tc, sub in zip(resp.tool_calls, subs)])
            for tc, out, sub in zip(resp.tool_calls, outputs, subs):
                tools_used.append(tc.name)
                logger.info("tool %s -> %s", tc.name, "error" if out.is_error else "ok")
                clipped = context.clip_tool_result(out.text, budget)
                self._account(tc.name, clipped, out.is_error, sub.sources, usage, context)
                found_sources.extend(sub.sources)
                messages.append({"role": "tool", "tool_call_id": tc.id, "name": tc.name,
                                 "content": clipped,
                                 "images": out.images if spec.vision else [],
                                 "is_error": out.is_error})

            # Out of steps or out of room for this turn: ask for an answer with what we have.
            turn_tokens = context.estimate_messages(messages[turn_start:])
            if step == self.settings.max_agent_steps - 2 or turn_tokens > budget.turn_workspace:
                messages[-1]["content"] += ("\n\n[Harness note: the step or context budget for this task is "
                                            "nearly used up. Don't call more tools; answer now with what you "
                                            "have and say what is left undone.]")
        else:
            reply = reply or "I ran out of steps before finishing. Tell me to continue and I'll pick it up."

        yield {"type": "result", "result": TurnResult(
            reply=reply or "(no reply)", topic=state.topic, images=ctx.images, tools_used=tools_used,
            sources=collect_references(found_sources), usage=usage, files=ctx.files)}

    def _should_read_first(self, tools_used: list[str], usage: Usage, tool_specs: list[dict], step: int,
                           nudged: bool) -> bool:
        can_fetch = any(t["name"] == "web_fetch" for t in tool_specs)
        return (not nudged and can_fetch and "web_search" in tools_used and usage.pages_read == 0
                and step < self.settings.max_agent_steps - 2)

    def _account(self, tool: str, text: str, is_error: bool, sources: list[dict], usage: Usage,
                 context: ContextManager | None = None) -> None:
        """Attribute the tokens a web tool added to the context (they are billed as input on later calls)."""
        tokens = (context or self.context).estimate(text)
        if tool == "web_search":
            usage.web_searches += 1
            usage.search_result_tokens += tokens
            for s in sources:
                s["tokens"] = 0
        elif tool in PAGE_TOOLS and not is_error:
            usage.page_tokens += tokens
            read = [s for s in sources if s["kind"] in READ_KINDS]
            usage.pages_read += len(read)
            for s in read:
                s["tokens"] = tokens // len(read)

    @staticmethod
    def _with_attachments(user_text: str, attachments: list, token_budget: int, context: ContextManager,
                          vision: bool) -> str:
        """The user's text plus the text of their files, clipped to share token_budget."""
        if not attachments:
            return user_text
        parts = [user_text]
        texts = [a for a in attachments if a.kind == "text"]
        share = max(500, token_budget // max(1, len(texts)))
        for a in attachments:
            if a.kind == "image":
                note = "attached below" if vision else "attached, but this model can't view images"
                parts.append(f"[Image {a.name}: {note}]")
                continue
            body = a.text
            if context.estimate(body) > share:
                keep = int(len(body) * share / max(1, context.estimate(body)))
                body = body[:keep] + f"\n[... file clipped: showing about {share} tokens of it]"
            parts.append(f'<file name="{a.name}">\n{body}\n</file>')
        return "\n\n".join(parts)

    def _compose_user_turn(self, user_text: str, channel: str, memories, summary: str,
                           notes: dict[str, str]) -> str:
        now = datetime.now(ZoneInfo(self.settings.owner_timezone)).strftime("%A %d %B %Y, %H:%M %Z")
        parts = [f"Current time: {now}", f"Channel: {channel}"]
        if memories:
            parts.append("Permanent memories:\n" + "\n".join(f"- #{m.id} {m.content}" for m in memories))
        if summary:
            parts.append("Summary of the earlier part of this chat:\n" + summary)
        if notes:
            parts.append("Scratchpad notes (temporary):\n" + "\n".join(f"- {k}: {v}" for k, v in notes.items()))
        return "<context>\n" + "\n\n".join(parts) + "\n</context>\n\n" + user_text

    # ---- housekeeping with the small model ------------------------------
    async def _summarize(self, old_summary: str, folded: list[dict], cap_tokens: int,
                         usage: Usage | None = None) -> str:
        convo = "\n".join(f"{m['role'].upper()}: {m.get('content', '')}" for m in folded)
        max_chars = int(cap_tokens * self.small_spec.chars_per_token)
        convo = convo[-max_chars * 4:]
        prompt = (f"Update the running summary of a conversation between {self.settings.owner_name} and their "
                  f"assistant. Keep decisions, facts, open tasks, names, numbers and links; drop small talk. "
                  f"Stay under {cap_tokens} tokens.\n\nCurrent summary:\n{old_summary or '(none)'}\n\n"
                  f"New messages to fold in:\n{convo}\n\nReply with the updated summary only.")
        try:
            text = await self.llm.simple(model=self.settings.small_model, prompt=prompt,
                                         max_tokens=min(cap_tokens + 200, self.small_spec.max_output),
                                         usage=usage)
        except Exception:
            logger.exception("Summary failed; keeping a plain excerpt instead")
            text = (old_summary + "\n" + convo)[-max_chars:]
        return text[: max_chars + 200]

    async def generate_topic(self, text: str, usage: Usage | None = None) -> str:
        try:
            topic = await self.llm.simple(
                model=self.settings.small_model, max_tokens=30, usage=usage,
                prompt=f"Give a 3-5 word title for a chat that starts with this message. Reply with the title "
                       f"only, no quotes or punctuation.\n\nMessage: {text[:1000]}")
            return topic.strip().strip('"').splitlines()[0][:80] or "New Chat"
        except Exception:
            logger.exception("Topic generation failed")
            return text[:40] or "New Chat"

    async def _extract_memories(self, session_id: str, user_text: str, reply: str) -> None:
        if len(user_text) < 15:
            return
        try:
            known = self.long_term.search(user_text, limit=10)
            prompt = EXTRACT_PROMPT.format(
                owner=self.settings.owner_name,
                known="\n".join(f"- {m.content}" for m in known) or "(none)",
                user=user_text[:4000], assistant=reply[:2000])
            raw = await self.llm.simple(model=self.settings.small_model, prompt=prompt, max_tokens=600)
            for item in parse_extraction(raw):
                self.long_term.add(item["content"], item["category"], item["importance"], source_session=session_id)
        except Exception:
            logger.exception("Memory extraction failed")

    def _spawn(self, coro) -> None:
        task = asyncio.create_task(coro)
        self._background.add(task)
        task.add_done_callback(self._background.discard)


def _k(n: int) -> str:
    return f"{n / 1000:.1f}k" if n >= 1000 else str(n)


def format_usage_line(usage: dict) -> str:
    """One-line token summary, e.g. 'Tokens: 12.3k in (9.0k cached) · 456 out · 3 model calls · web: ...'."""
    parts = [f"{_k(usage.get('input_tokens', 0))} in"
             + (f" ({_k(usage['cache_read_tokens'])} cached)" if usage.get("cache_read_tokens") else ""),
             f"{_k(usage.get('output_tokens', 0))} out",
             f"{usage.get('model_calls', 0)} model call{'s' if usage.get('model_calls', 0) != 1 else ''}"]
    web = []
    if usage.get("web_searches"):
        web.append(f"{usage['web_searches']} search{'es' if usage['web_searches'] != 1 else ''} "
                   f"(~{_k(usage.get('search_result_tokens', 0))} tokens)")
    if usage.get("pages_read"):
        web.append(f"{usage['pages_read']} page{'s' if usage['pages_read'] != 1 else ''} read "
                   f"(~{_k(usage.get('page_tokens', 0))} tokens)")
    line = "Tokens: " + " · ".join(parts)
    return line + (" · web: " + ", ".join(web) if web else "")


def format_footer(sources: list[dict], usage: dict) -> str:
    lines = []
    if sources:
        label = "Sources" if any(s["kind"] != "search" for s in sources) else "Search results"
        lines.append(f"{label}:")
        for i, s in enumerate(sources, 1):
            if s["kind"] == "doc":
                lines.append(f"{i}. {s.get('title')} [your document]")
                continue
            tag = " [PDF]" if s["kind"] == "pdf" else ""
            title = s.get("title") or s["url"]
            lines.append(f"{i}. {title}{tag}\n   {s['url']}" if title != s["url"] else f"{i}. {s['url']}{tag}")
    lines.append(format_usage_line(usage))
    return "\n".join(lines)
