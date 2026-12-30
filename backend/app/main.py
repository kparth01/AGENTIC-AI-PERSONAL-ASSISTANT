"""FastAPI entry point: the web UI's API (same routes as JARVIS) plus Telegram and memory routes."""
from __future__ import annotations

import json
import logging
import re
import secrets
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from .config import settings
from .db import init_db
from .harness.agent import Agent
from .harness.memory import LongTermMemory, ShortTermMemory
from .llm import make_llm
from .telegram_bot import TelegramBot
from .tools.basic import make_basic_tools
from .tools.browser import BrowserManager, make_browser_tools
from .tools.memory_tools import make_memory_tools
from .tools.registry import ToolRegistry
from .tools.web import make_web_tools

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
# httpx logs every request URL at INFO, and Telegram's URLs carry the bot token.
for noisy in ("httpx", "httpcore"):
    logging.getLogger(noisy).setLevel(logging.WARNING)


class _RedactBotToken(logging.Filter):
    """Belt and braces: mask a Telegram bot token wherever it shows up (e.g. in an error's URL)."""
    pattern = re.compile(r"bot\d+:[A-Za-z0-9_-]{30,}")

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        if self.pattern.search(message):
            record.msg, record.args = self.pattern.sub("bot<redacted>", message), None
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = self.pattern.sub("bot<redacted>", record.exc_text)
        return True


for handler in logging.getLogger().handlers:
    handler.addFilter(_RedactBotToken())
logger = logging.getLogger("assistant")


def build_agent() -> tuple[Agent, BrowserManager | None]:
    short_term = ShortTermMemory(settings.scratchpad_ttl_hours, settings.session_idle_minutes)
    long_term = LongTermMemory()
    tools = ToolRegistry()
    tools.extend(make_basic_tools(settings.workspace_dir, settings.owner_timezone))
    tools.extend(make_web_tools(settings.searxng_url, settings.browser_allow_private_hosts))
    tools.extend(make_memory_tools(long_term, short_term))
    browser = None
    if settings.browser_enabled:
        browser = BrowserManager(settings.browser_idle_seconds, settings.browser_allow_private_hosts)
        tools.extend(make_browser_tools(browser))
    return Agent(settings, make_llm(settings), tools, short_term, long_term), browser


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    agent, browser = build_agent()
    telegram = TelegramBot(settings, agent)
    app.state.agent, app.state.browser, app.state.telegram = agent, browser, telegram
    if not settings.app_access_key:
        logger.warning("APP_ACCESS_KEY is not set: %s", "the web API refuses all requests until it is"
                       if settings.on_railway else "the web API is open to anyone who can reach it")
    logger.info("Model %s (%s), context window %s, input ceiling %s", settings.main_model,
                settings.llm_provider, agent.spec.context_window, settings.context_max_input_tokens)
    await telegram.start()
    yield
    await telegram.stop()
    if browser:
        await browser.shutdown()


app = FastAPI(title="Agentic AI Personal Assistant", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=settings.allowed_origins, allow_methods=["*"],
                   allow_headers=["*"])


def require_key(x_access_key: str | None = Header(default=None)) -> None:
    if not settings.app_access_key and settings.on_railway:
        raise HTTPException(status_code=503, detail="Set APP_ACCESS_KEY on the Railway service to enable the API")
    if settings.app_access_key and not secrets.compare_digest(x_access_key or "", settings.app_access_key):
        raise HTTPException(status_code=401, detail="Invalid or missing access key")


def agent_of(request: Request) -> Agent:
    return request.app.state.agent


class UserMessage(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    role: str = "user"
    content: str = ""
    timestamp: float | None = None
    session_id: str | None = Field(None, alias="sessionId")


class DeleteChatRequest(BaseModel):
    chat_id: str


class MemoryIn(BaseModel):
    content: str
    category: str = "fact"
    importance: int = 3


# ---- public --------------------------------------------------------------------
@app.get("/health")
async def health():
    return {"status": "ok"}


@app.post("/telegram/webhook")
async def telegram_webhook(request: Request,
                           x_telegram_bot_api_secret_token: str | None = Header(default=None)):
    bot: TelegramBot = request.app.state.telegram
    if not bot.enabled or not bot.check_secret(x_telegram_bot_api_secret_token):
        raise HTTPException(status_code=403)
    bot.dispatch(await request.json())
    return {"ok": True}


# ---- web UI API (same routes the JARVIS UI uses) ------------------------------------
@app.get("/auth/check", dependencies=[Depends(require_key)])
async def auth_check():
    return {"ok": True}


def result_payload(result, session_id: str) -> dict:
    return {
        "role": "assistant",
        "reply": result.reply,
        "topic": result.topic,
        "sessionId": session_id,
        "images": [f"data:image/png;base64,{i}" for i in result.images],
        "toolsUsed": result.tools_used,
        "sources": result.sources,
        "usage": result.usage.to_dict(),
    }


def _session_for(message: UserMessage, request: Request) -> tuple[Agent, str]:
    if not message.content.strip():
        raise HTTPException(status_code=400, detail="Empty message")
    agent = agent_of(request)
    return agent, message.session_id or agent.short_term.create_session().session_id


@app.post("/chat", dependencies=[Depends(require_key)])
async def chat(message: UserMessage, request: Request):
    """Whole reply at once (kept for scripts and the old UI)."""
    agent, session_id = _session_for(message, request)
    result = await agent.run_turn(session_id, message.content, channel="web")
    return result_payload(result, session_id)


@app.post("/chat/stream", dependencies=[Depends(require_key)])
async def chat_stream(message: UserMessage, request: Request):
    """Server-sent events: status / text / reset while working, then done with sources and token usage."""
    agent, session_id = _session_for(message, request)

    async def events():
        async for event in agent.stream_turn(session_id, message.content, channel="web"):
            if event["type"] == "done":
                payload = {"type": "done", **result_payload(event["result"], session_id)}
                if event.get("failed"):
                    payload["failed"] = True
            else:
                payload = event
            yield f"data: {json.dumps(payload)}\n\n"

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.post("/add-new", dependencies=[Depends(require_key)])
async def add_new(request: Request):
    state = agent_of(request).short_term.create_session(topic="New Chat")
    return {"topic": state.topic, "sessionId": state.session_id, "messages": []}


@app.post("/delete-chat", dependencies=[Depends(require_key)])
async def delete_chat(body: DeleteChatRequest, request: Request):
    agent = agent_of(request)
    if not agent.short_term.delete_session(body.chat_id):
        raise HTTPException(status_code=404, detail="Chat not found")
    if request.app.state.browser:
        await request.app.state.browser.close_session(body.chat_id)
    return {"deleted": True}


@app.delete("/context", dependencies=[Depends(require_key)])
async def reset_context(request: Request, session_id: str | None = None):
    """Drop cached temporary memory. With session_id, also clears that chat's scratchpad."""
    agent = agent_of(request)
    if session_id:
        agent.short_term.clear_working_context(session_id)
    return {"status": "context cleared"}


@app.get("/chat-history", dependencies=[Depends(require_key)])
async def chat_history(request: Request):
    return {"history": agent_of(request).short_term.list_sessions()}


@app.post("/chat-history-messages", dependencies=[Depends(require_key)])
async def chat_history_messages(message: UserMessage, request: Request):
    if not message.session_id:
        return {"topic": None, "messages": [], "sessionId": None}
    state = agent_of(request).short_term.load(message.session_id)
    return {"topic": state.topic, "messages": state.transcript, "sessionId": state.session_id}


# ---- permanent memory -------------------------------------------------------------
@app.get("/memories", dependencies=[Depends(require_key)])
async def list_memories(request: Request):
    mems = agent_of(request).long_term.all()
    return {"memories": [{"id": m.id, "content": m.content, "category": m.category,
                          "importance": m.importance} for m in mems]}


@app.post("/memories", dependencies=[Depends(require_key)])
async def add_memory(body: MemoryIn, request: Request):
    mem_id, created = agent_of(request).long_term.add(body.content, body.category, body.importance)
    return {"id": mem_id, "created": created}


@app.delete("/memories/{memory_id}", dependencies=[Depends(require_key)])
async def delete_memory(memory_id: int, request: Request):
    if not agent_of(request).long_term.forget(memory_id):
        raise HTTPException(status_code=404, detail="Memory not found")
    return {"deleted": True}


@app.get("/status", dependencies=[Depends(require_key)])
async def status(request: Request):
    agent = agent_of(request)
    return {"provider": settings.llm_provider, "model": settings.main_model, "small_model": settings.small_model,
            "context_window": agent.spec.context_window, "input_ceiling": settings.context_max_input_tokens,
            "tools": agent.tools.names(), "telegram": request.app.state.telegram.mode()
            if request.app.state.telegram.enabled else "off"}
