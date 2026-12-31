"""FastAPI entry point: the web UI's API (same routes as JARVIS) plus Telegram and memory routes."""
from __future__ import annotations

import base64
import binascii
import json
import logging
import re
import asyncio
import secrets
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from .config import settings
from .db import init_db
from .harness.agent import Agent
from .harness.memory import LongTermMemory, ShortTermMemory
from .harness.model_registry import get_spec
from .library import AttachmentError, Attachments, Projects, UISettings
from .llm import make_llm
from .scheduler import Schedules
from .rag import DocumentStore, FileStore, OpenAIEmbedder, RagError, purge_daily
from .telegram_bot import TelegramBot
from .tools.basic import make_basic_tools
from .tools.browser import BrowserManager, make_browser_tools
from .tools.memory_tools import make_memory_tools
from .tools.rag_tools import make_rag_tools
from .tools.schedule_tools import make_schedule_tools
from .tools.registry import ToolRegistry
from .tools.web import make_web_tools

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
# httpx logs every request URL at INFO, and Telegram's URLs carry the bot token.
for noisy in ("httpx", "httpcore", "httpx2"):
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
    tools.extend(make_web_tools(settings.searxng_url, settings.browser_allow_private_hosts,
                                brave_key=settings.brave_search_api_key, tavily_key=settings.tavily_api_key,
                                exa_key=settings.exa_api_key))
    tools.extend(make_memory_tools(long_term, short_term))
    documents = DocumentStore(OpenAIEmbedder(settings.embedding_model, settings.embedding_dimensions),
                              settings.rag_retention_days)
    files = FileStore()
    tools.extend(make_rag_tools(documents, files))
    schedules = Schedules(settings.owner_timezone)
    tools.extend(make_schedule_tools(schedules, lambda title: short_term.create_session(
        topic=f"Scheduled: {title}"[:255]).session_id))
    browser = None
    if settings.browser_enabled:
        browser = BrowserManager(settings.browser_idle_seconds, settings.browser_allow_private_hosts)
        tools.extend(make_browser_tools(browser))
    ui_settings = UISettings({"owner_name": settings.owner_name, "default_model": settings.main_model})
    agent = Agent(settings, make_llm(settings), tools, short_term, long_term, ui_settings=ui_settings,
                  projects=Projects(), attachments=Attachments(settings.max_upload_mb * 1024 * 1024))
    agent.documents, agent.files, agent.schedules = documents, files, schedules
    return agent, browser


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
    purger = asyncio.create_task(purge_daily(agent.documents))  # also purges right away
    ticker = asyncio.create_task(schedule_loop(app))
    yield
    purger.cancel()
    ticker.cancel()
    await telegram.stop()
    if browser:
        await browser.shutdown()


# ---- scheduled tasks ----------------------------------------------------------------------
_running: set[asyncio.Task] = set()


async def run_schedule(app: FastAPI, s: dict) -> str:
    """Run one occurrence: the agent does the task in the schedule's chat; the reply goes to Telegram."""
    agent: Agent = app.state.agent
    telegram: TelegramBot = app.state.telegram
    session_id = s["sessionId"]
    if not agent.short_term.exists(session_id):  # its chat was deleted: start a new one
        session_id = agent.short_term.create_session(topic=f"Scheduled: {s['title']}"[:255]).session_id
        from .db import Schedule, SessionLocal
        with SessionLocal() as db:
            row = db.query(Schedule).filter(Schedule.schedule_id == s["scheduleId"]).one_or_none()
            if row is not None:
                row.session_id = session_id
                db.commit()
    text = (f"[Scheduled task \"{s['title']}\" ({s['when']}, {s['timezone']}) is running now. Do it and reply "
            f"with the result for {agent._ui('owner_name') or 'the owner'}; nobody is here to answer questions, so "
            f"don't ask any.]\n\n{s['prompt']}")
    result = await agent.run_turn(session_id, text, channel="schedule", disabled_tools=["schedules"])
    target = s["deliverTo"] or (settings.telegram_allowed_user_ids[0] if settings.telegram_allowed_user_ids else "")
    if not telegram.enabled or not target:
        return "done; saved in the web chat (Telegram isn't set up: set TELEGRAM_ALLOWED_USER_IDS)"
    sent = await telegram.send_result(target, f"⏰ {s['title']}", result)
    return f"sent to Telegram {target}" if sent else f"done, but Telegram refused the message to {target}"


async def run_due(app: FastAPI) -> int:
    agent: Agent = app.state.agent
    started = 0
    for s, run_now in agent.schedules.claim_due():
        if not run_now:
            continue

        async def one(s=s):
            try:
                status = await run_schedule(app, s)
            except Exception as exc:  # noqa: BLE001 - recorded on the schedule
                logger.exception("Scheduled task %s failed", s["scheduleId"])
                status = f"failed: {type(exc).__name__}"
            agent.schedules.record(s["scheduleId"], status)
            logger.info("Scheduled task %s: %s", s["scheduleId"], status)

        task = asyncio.create_task(one())
        _running.add(task)
        task.add_done_callback(_running.discard)
        started += 1
    return started


async def schedule_loop(app: FastAPI) -> None:
    """While the API is awake, check for due schedules every minute (the cron job covers sleep)."""
    while True:
        try:
            await run_due(app)
        except Exception:  # noqa: BLE001 - keep the loop alive
            logger.exception("Schedule check failed")
        await asyncio.sleep(60)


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
    model: str | None = None
    project_id: str | None = Field(None, alias="projectId")
    attachments: list[str] = Field(default_factory=list)
    disabled_tools: list[str] = Field(default_factory=list, alias="disabledTools")


class DeleteChatRequest(BaseModel):
    chat_id: str


class NewChatIn(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    project_id: str | None = Field(None, alias="projectId")
    model: str | None = None


class ChatPatch(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    topic: str | None = None
    project_id: str | None = Field(None, alias="projectId")  # "" moves the chat out of its project
    model: str | None = None


class ProjectIn(BaseModel):
    name: str
    instructions: str = ""


class ProjectPatch(BaseModel):
    name: str | None = None
    instructions: str | None = None


class SettingsIn(BaseModel):
    owner_name: str | None = None
    custom_instructions: str | None = None
    default_model: str | None = None


class AttachmentIn(BaseModel):
    name: str
    mime: str = ""
    data: str  # base64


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


@app.post("/cron/tick")
async def cron_tick(request: Request):
    """Called by the Railway cron job when a schedule is due. Takes no input and only starts schedules that
    are due (each occurrence once), so it needs no key."""
    return {"started": await run_due(request.app)}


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
        "files": result.files,
        "usage": result.usage.to_dict(),
    }


def _session_for(message: UserMessage, request: Request) -> tuple[Agent, str]:
    if not message.content.strip() and not message.attachments:
        raise HTTPException(status_code=400, detail="Empty message")
    agent = agent_of(request)
    if message.project_id and not agent.projects.get(message.project_id):
        raise HTTPException(status_code=404, detail="Project not found")
    return agent, message.session_id or agent.short_term.create_session(
        project_id=message.project_id, model=message.model).session_id


def _turn_options(message: UserMessage) -> dict:
    return {"model": message.model, "attachment_ids": message.attachments[:10],
            "disabled_tools": message.disabled_tools}


def _text_of(message: UserMessage) -> str:
    return message.content.strip() or "Please look at the attached file(s)."


@app.post("/chat", dependencies=[Depends(require_key)])
async def chat(message: UserMessage, request: Request):
    """Whole reply at once (kept for scripts and the old UI)."""
    agent, session_id = _session_for(message, request)
    result = await agent.run_turn(session_id, _text_of(message), channel="web", **_turn_options(message))
    return result_payload(result, session_id)


@app.post("/chat/stream", dependencies=[Depends(require_key)])
async def chat_stream(message: UserMessage, request: Request):
    """Server-sent events: status / text / reset while working, then done with sources and token usage."""
    agent, session_id = _session_for(message, request)

    async def events():
        yield f"data: {json.dumps({'type': 'session', 'sessionId': session_id})}\n\n"
        async for event in agent.stream_turn(session_id, _text_of(message), channel="web",
                                             **_turn_options(message)):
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


# ---- chats, projects, search (v6 UI) ----------------------------------------------------
@app.get("/chats", dependencies=[Depends(require_key)])
async def list_chats(request: Request, project_id: str | None = None, limit: int = 200):
    return {"chats": agent_of(request).short_term.list_sessions(project_id=project_id, limit=min(limit, 500))}


@app.post("/chats", dependencies=[Depends(require_key)])
async def create_chat(body: NewChatIn, request: Request):
    agent = agent_of(request)
    if body.project_id and not agent.projects.get(body.project_id):
        raise HTTPException(status_code=404, detail="Project not found")
    model = body.model if body.model in settings.available_models else None
    state = agent.short_term.create_session(project_id=body.project_id, model=model)
    return {"sessionId": state.session_id, "topic": state.topic, "projectId": state.project_id, "model": model}


@app.get("/chats/search", dependencies=[Depends(require_key)])
async def search_chats(q: str, request: Request):
    return {"results": agent_of(request).short_term.search(q)}


@app.get("/chats/{session_id}", dependencies=[Depends(require_key)])
async def get_chat(session_id: str, request: Request):
    agent = agent_of(request)
    if not agent.short_term.exists(session_id):
        raise HTTPException(status_code=404, detail="Chat not found")
    state = agent.short_term.load(session_id)
    messages = [{k: v for k, v in m.items() if k != "model_content"} for m in state.transcript]
    return {"sessionId": state.session_id, "topic": state.topic, "projectId": state.project_id,
            "model": state.model, "channel": state.channel, "messages": messages}


@app.patch("/chats/{session_id}", dependencies=[Depends(require_key)])
async def patch_chat(session_id: str, body: ChatPatch, request: Request):
    agent = agent_of(request)
    if body.project_id and not agent.projects.get(body.project_id):
        raise HTTPException(status_code=404, detail="Project not found")
    if body.model and body.model not in settings.available_models:
        raise HTTPException(status_code=400, detail="Unknown model")
    updated = agent.short_term.update_session(session_id, topic=body.topic, project_id=body.project_id or None,
                                              clear_project=body.project_id == "", model=body.model)
    if updated is None:
        raise HTTPException(status_code=404, detail="Chat not found")
    return updated


@app.delete("/chats/{session_id}", dependencies=[Depends(require_key)])
async def remove_chat(session_id: str, request: Request):
    return await delete_chat(DeleteChatRequest(chat_id=session_id), request)


@app.get("/projects", dependencies=[Depends(require_key)])
async def list_projects(request: Request):
    return {"projects": agent_of(request).projects.list()}


@app.post("/projects", dependencies=[Depends(require_key)])
async def create_project(body: ProjectIn, request: Request):
    return agent_of(request).projects.create(body.name, body.instructions)


@app.patch("/projects/{project_id}", dependencies=[Depends(require_key)])
async def patch_project(project_id: str, body: ProjectPatch, request: Request):
    updated = agent_of(request).projects.update(project_id, body.name, body.instructions)
    if updated is None:
        raise HTTPException(status_code=404, detail="Project not found")
    return updated


@app.delete("/projects/{project_id}", dependencies=[Depends(require_key)])
async def delete_project(project_id: str, request: Request):
    """Deletes the project; its chats are kept and move to the main chat list."""
    agent = agent_of(request)
    if not agent.projects.delete(project_id):
        raise HTTPException(status_code=404, detail="Project not found")
    agent.short_term.detach_project(project_id)
    return {"deleted": True}


# ---- models, settings, attachments ------------------------------------------------------
def _model_info(model: str) -> dict:
    spec = get_spec(model)
    return {"id": model, "contextWindow": spec.context_window, "vision": spec.vision}


@app.get("/models", dependencies=[Depends(require_key)])
async def list_models(request: Request):
    return {"provider": settings.llm_provider, "default": agent_of(request).default_model(),
            "models": [_model_info(m) for m in settings.available_models]}


@app.get("/settings", dependencies=[Depends(require_key)])
async def get_settings(request: Request):
    return agent_of(request).ui_settings.all()


@app.put("/settings", dependencies=[Depends(require_key)])
async def put_settings(body: SettingsIn, request: Request):
    if body.default_model and body.default_model not in settings.available_models:
        raise HTTPException(status_code=400, detail="Unknown model")
    return agent_of(request).ui_settings.update(body.model_dump())


@app.post("/attachments", dependencies=[Depends(require_key)])
async def upload_attachment(body: AttachmentIn, request: Request):
    try:
        data = base64.b64decode(body.data.split(",", 1)[-1], validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(status_code=400, detail="The file data isn't valid base64") from None
    agent = agent_of(request)
    try:
        att = agent.attachments.add(body.name, body.mime, data)
    except AttachmentError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    if att["kind"] == "text":  # index it so later chats can search it (RAG)
        stored = agent.attachments.get_many([att["id"]])[0]
        try:
            doc = await agent.documents.add(stored.name, stored.text, attachment_id=stored.attachment_id)
            att["documentId"] = doc["documentId"]
        except RagError as exc:
            att["indexError"] = str(exc)
        except Exception:  # noqa: BLE001 - the upload itself still worked
            logger.exception("Indexing %s failed", stored.name)
            att["indexError"] = "Indexing failed; the file can still be used in this chat."
    return att


# ---- documents (RAG) and generated files ---------------------------------------------------
@app.get("/documents", dependencies=[Depends(require_key)])
async def list_documents(request: Request):
    agent = agent_of(request)
    agent.documents.purge_expired()
    return {"documents": agent.documents.list(), "retentionDays": settings.rag_retention_days}


@app.delete("/documents/{document_id}", dependencies=[Depends(require_key)])
async def delete_document(document_id: str, request: Request):
    if not agent_of(request).documents.delete(document_id):
        raise HTTPException(status_code=404, detail="Document not found")
    return {"deleted": True}


class SchedulePatch(BaseModel):
    enabled: bool


@app.get("/schedules", dependencies=[Depends(require_key)])
async def list_schedules(request: Request):
    return {"schedules": agent_of(request).schedules.list(), "timezone": settings.owner_timezone,
            "telegramTarget": bool(settings.telegram_allowed_user_ids) and request.app.state.telegram.enabled}


@app.patch("/schedules/{schedule_id}", dependencies=[Depends(require_key)])
async def patch_schedule(schedule_id: str, body: SchedulePatch, request: Request):
    updated = agent_of(request).schedules.set_enabled(schedule_id, body.enabled)
    if updated is None:
        raise HTTPException(status_code=404, detail="Schedule not found")
    return updated


@app.delete("/schedules/{schedule_id}", dependencies=[Depends(require_key)])
async def delete_schedule(schedule_id: str, request: Request):
    if not agent_of(request).schedules.delete(schedule_id):
        raise HTTPException(status_code=404, detail="Schedule not found")
    return {"deleted": True}


@app.get("/files/{file_id}", dependencies=[Depends(require_key)])
async def download_file(file_id: str, request: Request):
    f = agent_of(request).files.get(file_id)
    if f is None:
        raise HTTPException(status_code=404, detail="File not found")
    safe = re.sub(r'[^A-Za-z0-9._-]', "_", f.name)
    return Response(f.data, media_type=f.mime, headers={"Content-Disposition": f'attachment; filename="{safe}"'})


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
    return {"provider": settings.llm_provider, "model": agent.default_model(), "small_model": settings.small_model,
            "models": settings.available_models, "owner": agent.ui_settings.get("owner_name"),
            "context_window": agent.spec.context_window, "input_ceiling": settings.context_max_input_tokens,
            "tools": agent.tools.names(), "telegram": request.app.state.telegram.mode()
            if request.app.state.telegram.enabled else "off"}
