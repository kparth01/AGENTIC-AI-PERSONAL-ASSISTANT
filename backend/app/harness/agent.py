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
from datetime import datetime
from zoneinfo import ZoneInfo

from ..config import Settings
from ..llm.base import LLMClient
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
- web_search / fetch_url for quick look-ups; browser_* tools for real browsing: JavaScript sites, clicking
  through pages, filling search forms, screenshots. Browse step by step: open, read the numbered elements,
  click or type, read again. Don't enter passwords or payment details, and don't submit purchases,
  bookings or messages on {owner}'s behalf without an explicit go-ahead in this conversation.
- calculate for any arithmetic; current_time for dates and times.
- write_file / read_file / list_files / delete_file work in your private workspace only.

Memory:
- Each message from {owner} arrives with a <context> block holding the current time, the permanent memories
  that look relevant, a summary of older parts of this chat, and your scratchpad notes. Use them silently;
  don't recite them.
- PERMANENT memory (remember / recall / forget_memory) persists across every chat on web and Telegram. Save
  durable facts and preferences when {owner} shares them or asks you to remember something.
- TEMPORARY memory (scratchpad_write / scratchpad_read) is for this chat's working notes during multi-step
  tasks; it expires on its own.
"""


@dataclass
class TurnResult:
    reply: str
    topic: str | None
    images: list[str] = field(default_factory=list)
    tools_used: list[str] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0


class Agent:
    def __init__(self, settings: Settings, llm: LLMClient, tools: ToolRegistry,
                 short_term: ShortTermMemory, long_term: LongTermMemory):
        self.settings = settings
        self.llm = llm
        self.tools = tools
        self.short_term = short_term
        self.long_term = long_term
        self.spec = get_spec(settings.main_model)
        self.small_spec = get_spec(settings.small_model)
        self.context = ContextManager(self.spec, settings.context_max_input_tokens)
        self.system_prompt = build_system_prompt(settings.owner_name)
        self._locks: dict[str, asyncio.Lock] = {}
        self._background: set[asyncio.Task] = set()

    # ------------------------------------------------------------------
    async def run_turn(self, session_id: str, user_text: str, channel: str = "web") -> TurnResult:
        lock = self._locks.setdefault(session_id, asyncio.Lock())
        async with lock:  # one turn at a time per chat
            state = self.short_term.load(session_id, channel=channel)
            try:
                result = await self._run(state, user_text, channel)
            except Exception:
                logger.exception("Turn failed for session %s", session_id)
                result = TurnResult(reply="Something went wrong on my side while answering. Please try again.",
                                    topic=state.topic)
                return result  # don't save a failed exchange
            transcript_reply = result.reply
            if result.images:
                transcript_reply += f"\n\n[{len(result.images)} screenshot(s) sent]"
            self.short_term.append_exchange(state, user_text, transcript_reply)
            if not state.topic or state.topic == "New Chat":
                state.topic = await self.generate_topic(user_text)
                self.short_term.save(state)
            result.topic = state.topic
            if self.settings.memory_auto_extract:
                self._spawn(self._extract_memories(session_id, user_text, result.reply))
            return result

    async def _run(self, state: SessionState, user_text: str, channel: str) -> TurnResult:
        tool_specs = self.tools.specs()
        budget = self.context.budget(self.system_prompt, tool_specs)

        recent, summary, upto = await self.context.fit_history(
            state.transcript, state.summary, state.summarized_upto, budget, self._summarize)
        if upto != state.summarized_upto:
            state.summary, state.summarized_upto = summary, upto
            self.short_term.save(state)

        memories = self.long_term.relevant(user_text, budget.memory, self.context.estimate)
        notes = self.short_term.notes(state.session_id)
        messages: list[dict] = [dict(m) for m in recent]
        messages.append({"role": "user", "content": self._compose_user_turn(user_text, channel, memories,
                                                                            summary, notes)})

        ctx = ToolContext(session_id=state.session_id, channel=channel)
        tools_used: list[str] = []
        turn_start = len(messages) - 1
        total_in = total_out = 0
        reply = ""

        for step in range(self.settings.max_agent_steps):
            estimated = budget.fixed + self.context.estimate_messages(messages)
            resp = await self.llm.complete(model=self.settings.main_model, system=self.system_prompt,
                                           messages=messages, tools=tool_specs,
                                           max_tokens=self.spec.max_output)
            self.context.observe(estimated, resp.input_tokens)
            total_in += resp.input_tokens
            total_out += resp.output_tokens

            if not resp.tool_calls:
                reply = resp.text.strip()
                if resp.stop_reason == "max_tokens":
                    reply += "\n\n(I hit my reply length limit; ask me to continue.)"
                elif resp.stop_reason == "refusal" and not reply:
                    reply = "I can't help with that one."
                break

            messages.append({"role": "assistant", "content": resp.text, "tool_calls": resp.tool_calls,
                             "raw": resp.raw})
            outputs = await asyncio.gather(*[self.tools.run(tc.name, tc.arguments, ctx) for tc in resp.tool_calls])
            for tc, out in zip(resp.tool_calls, outputs):
                tools_used.append(tc.name)
                logger.info("tool %s -> %s", tc.name, "error" if out.is_error else "ok")
                messages.append({"role": "tool", "tool_call_id": tc.id, "name": tc.name,
                                 "content": self.context.clip_tool_result(out.text, budget),
                                 "images": out.images if self.spec.vision else [],
                                 "is_error": out.is_error})

            # Out of steps or out of room for this turn: ask for an answer with what we have.
            turn_tokens = self.context.estimate_messages(messages[turn_start:])
            if step == self.settings.max_agent_steps - 2 or turn_tokens > budget.turn_workspace:
                messages[-1]["content"] += ("\n\n[Harness note: the step or context budget for this task is "
                                            "nearly used up. Don't call more tools; answer now with what you "
                                            "have and say what is left undone.]")
        else:
            reply = reply or "I ran out of steps before finishing. Tell me to continue and I'll pick it up."

        return TurnResult(reply=reply or "(no reply)", topic=state.topic, images=ctx.images,
                          tools_used=tools_used, input_tokens=total_in, output_tokens=total_out)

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
    async def _summarize(self, old_summary: str, folded: list[dict], cap_tokens: int) -> str:
        convo = "\n".join(f"{m['role'].upper()}: {m.get('content', '')}" for m in folded)
        max_chars = int(cap_tokens * self.small_spec.chars_per_token)
        convo = convo[-max_chars * 4:]
        prompt = (f"Update the running summary of a conversation between {self.settings.owner_name} and their "
                  f"assistant. Keep decisions, facts, open tasks, names, numbers and links; drop small talk. "
                  f"Stay under {cap_tokens} tokens.\n\nCurrent summary:\n{old_summary or '(none)'}\n\n"
                  f"New messages to fold in:\n{convo}\n\nReply with the updated summary only.")
        try:
            text = await self.llm.simple(model=self.settings.small_model, prompt=prompt,
                                         max_tokens=min(cap_tokens + 200, self.small_spec.max_output))
        except Exception:
            logger.exception("Summary failed; keeping a plain excerpt instead")
            text = (old_summary + "\n" + convo)[-max_chars:]
        return text[: max_chars + 200]

    async def generate_topic(self, text: str) -> str:
        try:
            topic = await self.llm.simple(
                model=self.settings.small_model, max_tokens=30,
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
