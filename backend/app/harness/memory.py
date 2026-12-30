"""Two memory tiers.

Temporary (ShortTermMemory), scoped to one chat session:
  - the conversation transcript plus a rolling summary of turns that no longer fit
  - a scratchpad of key/value notes the agent writes mid-task; notes expire after
    SCRATCHPAD_TTL_HOURS and are cleared with the session
  - an in-process cache of active sessions, evicted after SESSION_IDLE_MINUTES

Permanent (LongTermMemory), shared by every session and channel:
  - durable facts, preferences, people and ongoing tasks about the owner
  - written by the `remember` tool or extracted automatically after a turn
  - the most relevant ones are retrieved into the context on every turn
"""
from __future__ import annotations

import json
import re
import time
import uuid
from dataclasses import dataclass, field
from datetime import timedelta

from sqlalchemy import delete, or_, select

from ..db import Chat, Memory, ScratchNote, SessionLocal, utcnow

CATEGORIES = {"fact", "preference", "person", "task", "event", "other"}
_STOPWORDS = set(
    "a an the and or but if then so to of in on at for with from by about as is are was were be been "
    "i me my mine you your we our it its this that these those what which who whom how when where why "
    "do does did can could should would will shall may might have has had not no yes please tell".split()
)


def normalize(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", text.lower())).strip()


def keywords(text: str) -> list[str]:
    words = [w for w in normalize(text).split() if len(w) > 2 and w not in _STOPWORDS]
    return list(dict.fromkeys(words))[:12]


# ---------------------------------------------------------------------------
# Temporary memory
# ---------------------------------------------------------------------------
@dataclass
class SessionState:
    session_id: str
    topic: str | None
    channel: str
    transcript: list[dict] = field(default_factory=list)
    summary: str = ""
    summarized_upto: int = 0
    last_access: float = field(default_factory=time.time)


class ShortTermMemory:
    def __init__(self, ttl_hours: int = 24, idle_minutes: int = 60):
        self.ttl = timedelta(hours=ttl_hours)
        self.idle_seconds = idle_minutes * 60
        self._cache: dict[str, SessionState] = {}

    # ---- sessions --------------------------------------------------------
    def create_session(self, topic: str = "New Chat", channel: str = "web", external_id: str | None = None,
                       session_id: str | None = None) -> SessionState:
        session_id = session_id or str(uuid.uuid4())
        with SessionLocal() as db:
            db.add(Chat(session_id=session_id, topic=topic, channel=channel, external_id=external_id,
                        messages="[]", summary="", summarized_upto=0))
            db.commit()
        state = SessionState(session_id=session_id, topic=topic, channel=channel)
        self._cache[session_id] = state
        return state

    def load(self, session_id: str, channel: str = "web") -> SessionState:
        self._evict_idle()
        state = self._cache.get(session_id)
        if state is None:
            with SessionLocal() as db:
                chat = db.scalar(select(Chat).where(Chat.session_id == session_id))
            if chat is None:
                state = self.create_session(topic="New Chat", channel=channel, session_id=session_id)
            else:
                state = SessionState(
                    session_id=chat.session_id,
                    topic=chat.topic,
                    channel=chat.channel,
                    transcript=json.loads(chat.messages or "[]"),
                    summary=chat.summary or "",
                    summarized_upto=chat.summarized_upto or 0,
                )
            self._cache[session_id] = state
        state.last_access = time.time()
        return state

    def save(self, state: SessionState) -> None:
        with SessionLocal() as db:
            chat = db.scalar(select(Chat).where(Chat.session_id == state.session_id))
            if chat is None:
                chat = Chat(session_id=state.session_id, channel=state.channel)
                db.add(chat)
            chat.topic = state.topic
            chat.messages = json.dumps(state.transcript)
            chat.summary = state.summary
            chat.summarized_upto = state.summarized_upto
            db.commit()

    def append_exchange(self, state: SessionState, user_text: str, reply: str, meta: dict | None = None) -> None:
        """meta (token usage, sources) is stored with the reply for the UI; it never goes to the model."""
        state.transcript.append({"role": "user", "content": user_text})
        state.transcript.append({"role": "assistant", "content": reply, **(meta or {})})
        self.save(state)

    def clear_working_context(self, session_id: str) -> None:
        """Forget the cached state and scratchpad; the saved transcript stays for the UI."""
        self._cache.pop(session_id, None)
        with SessionLocal() as db:
            db.execute(delete(ScratchNote).where(ScratchNote.session_id == session_id))
            db.commit()

    def delete_session(self, session_id: str) -> bool:
        self.clear_working_context(session_id)
        with SessionLocal() as db:
            chat = db.scalar(select(Chat).where(Chat.session_id == session_id))
            if chat is None:
                return False
            db.delete(chat)
            db.commit()
        return True

    def list_sessions(self) -> list[dict]:
        with SessionLocal() as db:
            chats = db.scalars(select(Chat).order_by(Chat.updated_at.desc(), Chat.id.desc())).all()
        return [{"topic": c.topic, "sessionId": c.session_id, "channel": c.channel} for c in chats]

    def latest_session_for(self, channel: str, external_id: str) -> str | None:
        with SessionLocal() as db:
            chat = db.scalar(
                select(Chat).where(Chat.channel == channel, Chat.external_id == external_id)
                .order_by(Chat.id.desc()).limit(1)
            )
        return chat.session_id if chat else None

    def _evict_idle(self) -> None:
        now = time.time()
        for sid in [s for s, st in self._cache.items() if now - st.last_access > self.idle_seconds]:
            self._cache.pop(sid, None)

    # ---- scratchpad ------------------------------------------------------
    def note_write(self, session_id: str, key: str, value: str) -> str:
        with SessionLocal() as db:
            db.execute(delete(ScratchNote).where(ScratchNote.session_id == session_id, ScratchNote.key == key))
            db.add(ScratchNote(session_id=session_id, key=key, value=value, expires_at=utcnow() + self.ttl))
            db.commit()
        return f"Saved note '{key}' (expires in {int(self.ttl.total_seconds() // 3600)}h)."

    def notes(self, session_id: str) -> dict[str, str]:
        with SessionLocal() as db:
            db.execute(delete(ScratchNote).where(ScratchNote.expires_at < utcnow()))
            db.commit()
            rows = db.scalars(select(ScratchNote).where(ScratchNote.session_id == session_id)
                              .order_by(ScratchNote.id)).all()
        return {r.key: r.value for r in rows}


# ---------------------------------------------------------------------------
# Permanent memory
# ---------------------------------------------------------------------------
class LongTermMemory:
    def add(self, content: str, category: str = "fact", importance: int = 3,
            source_session: str | None = None) -> tuple[int, bool]:
        """Store a memory. Returns (id, created); an existing near-duplicate is reused."""
        content = content.strip()
        norm = normalize(content)
        category = category if category in CATEGORIES else "other"
        importance = max(1, min(5, int(importance)))
        with SessionLocal() as db:
            existing = db.scalar(select(Memory).where(Memory.normalized == norm))
            if existing:
                existing.importance = max(existing.importance, importance)
                db.commit()
                return existing.id, False
            mem = Memory(content=content, normalized=norm, category=category, importance=importance,
                         source_session=source_session)
            db.add(mem)
            db.commit()
            return mem.id, True

    def forget(self, memory_id: int) -> bool:
        with SessionLocal() as db:
            mem = db.get(Memory, memory_id)
            if mem is None:
                return False
            db.delete(mem)
            db.commit()
            return True

    def all(self, limit: int = 200) -> list[Memory]:
        with SessionLocal() as db:
            return list(db.scalars(select(Memory).order_by(Memory.importance.desc(), Memory.id.desc())
                                   .limit(limit)).all())

    def search(self, query: str, limit: int = 8) -> list[Memory]:
        words = keywords(query)
        with SessionLocal() as db:
            stmt = select(Memory)
            if words:
                stmt = stmt.where(or_(*[Memory.normalized.contains(w) for w in words]))
            candidates = db.scalars(stmt.limit(300)).all()
            scored = []
            for m in candidates:
                hits = sum(1 for w in words if w in m.normalized)
                scored.append((hits * 2 + m.importance * 0.5, m))
            scored.sort(key=lambda x: x[0], reverse=True)
            found = [m for score, m in scored[:limit] if score > 0]
            for m in found:
                m.access_count = (m.access_count or 0) + 1
                m.last_accessed = utcnow()
            db.commit()
            return found

    def relevant(self, query: str, token_budget: int, estimate) -> list[Memory]:
        """Core memories (importance >= 4) first, then the best matches, within the token budget."""
        with SessionLocal() as db:
            core = list(db.scalars(select(Memory).where(Memory.importance >= 4)
                                   .order_by(Memory.importance.desc(), Memory.id.desc()).limit(20)).all())
        picked: list[Memory] = []
        seen: set[int] = set()
        used = 0
        for m in core + self.search(query, limit=12):
            if m.id in seen:
                continue
            cost = estimate(m.content) + 6
            if used + cost > token_budget:
                break
            picked.append(m)
            seen.add(m.id)
            used += cost
        return picked


EXTRACT_PROMPT = """You maintain the long-term memory of a personal assistant for {owner}.
Read the exchange below and list only durable facts worth remembering for months:
{owner}'s preferences, personal details, people in their life, recurring plans, ongoing projects,
and explicit "remember this" requests. Ignore small talk, one-off questions, and anything
already in the known memories. Never store passwords, card numbers, or other secrets.

Known memories:
{known}

Exchange:
USER: {user}
ASSISTANT: {assistant}

Reply with JSON only: {{"memories": [{{"content": "...", "category": "fact|preference|person|task|event|other", "importance": 1-5}}]}}
Return {{"memories": []}} if nothing qualifies."""


def parse_extraction(text: str) -> list[dict]:
    match = re.search(r"\{.*\}", text, re.S)
    if not match:
        return []
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        return []
    items = data.get("memories") if isinstance(data, dict) else None
    out = []
    for item in items or []:
        if isinstance(item, dict) and isinstance(item.get("content"), str) and item["content"].strip():
            try:
                importance = int(item.get("importance", 3))
            except (TypeError, ValueError):
                importance = 3
            out.append({"content": item["content"].strip()[:500],
                        "category": str(item.get("category", "fact")),
                        "importance": importance})
    return out[:5]
