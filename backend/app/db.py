"""Database models. Postgres on Railway, SQLite for local runs and tests."""
from __future__ import annotations

import os
from datetime import datetime, timezone

from sqlalchemy import DateTime, Integer, String, Text, create_engine, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

from .config import settings


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


class Chat(Base):
    """One conversation (web UI chat or Telegram thread). Holds the short-term memory."""

    __tablename__ = "chats"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    topic: Mapped[str | None] = mapped_column(String(255))
    channel: Mapped[str] = mapped_column(String(32), default="web")  # web | telegram
    external_id: Mapped[str | None] = mapped_column(String(64), index=True)  # Telegram chat id
    # Full transcript as JSON [{role, content}], shown in the UI.
    messages: Mapped[str] = mapped_column(Text, default="[]")
    # Rolling summary of the turns that no longer fit the model's context.
    summary: Mapped[str] = mapped_column(Text, default="")
    # Number of transcript messages already folded into `summary`.
    summarized_upto: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class ScratchNote(Base):
    """Temporary working memory for one session; expires after SCRATCHPAD_TTL_HOURS."""

    __tablename__ = "scratch_notes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[str] = mapped_column(String(255), index=True)
    key: Mapped[str] = mapped_column(String(255))
    value: Mapped[str] = mapped_column(Text)
    expires_at: Mapped[datetime] = mapped_column(DateTime, index=True)


class Memory(Base):
    """Permanent memory: durable facts about the owner, kept across every chat and channel."""

    __tablename__ = "memories"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    content: Mapped[str] = mapped_column(Text)
    normalized: Mapped[str] = mapped_column(Text, index=False)
    category: Mapped[str] = mapped_column(String(32), default="fact")
    importance: Mapped[int] = mapped_column(Integer, default=3)  # 1 (trivia) .. 5 (core)
    source_session: Mapped[str | None] = mapped_column(String(255))
    access_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    last_accessed: Mapped[datetime | None] = mapped_column(DateTime)


def _make_engine(url: str):
    if url.startswith("sqlite"):
        path = url.split("///", 1)[-1]
        if path and path != ":memory:":
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        return create_engine(url, connect_args={"check_same_thread": False})
    return create_engine(url, pool_pre_ping=True, pool_size=5, max_overflow=5)


engine = _make_engine(settings.database_url)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


def init_db() -> None:
    Base.metadata.create_all(engine)
