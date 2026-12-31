"""Telegram channel: webhook on Railway, long polling for local runs.

Only the user IDs in TELEGRAM_ALLOWED_USER_IDS can talk to the assistant. Anyone else gets
their numeric ID back (so the owner can find theirs with /whoami) and nothing more.
Each Telegram chat maps to a session; /new starts a fresh one. Sessions show up in the web
UI too, and permanent memory is shared between both channels.
"""
from __future__ import annotations

import asyncio
import base64
import logging
import os
import re

import httpx

from .config import Settings
import time

from .harness.agent import Agent, format_footer

logger = logging.getLogger(__name__)

HELP = (
    "I'm your personal assistant. Just message me.\n\n"
    "/new - start a fresh conversation (temporary memory reset)\n"
    "/memories - list what I remember permanently\n"
    "/forget <number> - delete a permanent memory\n"
    "/whoami - show your Telegram user ID"
)
MAX_MESSAGE = 4000  # Telegram's limit is 4096 characters


def split_message(text: str, limit: int = MAX_MESSAGE) -> list[str]:
    chunks: list[str] = []
    while len(text) > limit:
        cut = text.rfind("\n", 0, limit)
        if cut < limit // 2:
            cut = limit
        chunks.append(text[:cut])
        text = text[cut:].lstrip("\n")
    if text:
        chunks.append(text)
    return chunks or ["(empty)"]


class TelegramBot:
    def __init__(self, settings: Settings, agent: Agent):
        self.settings = settings
        self.agent = agent
        self.token = settings.telegram_bot_token
        self.api = f"https://api.telegram.org/bot{self.token}"
        self.http = httpx.AsyncClient(timeout=httpx.Timeout(30, read=60))
        self._poller: asyncio.Task | None = None
        self._tasks: set[asyncio.Task] = set()

    @property
    def enabled(self) -> bool:
        return bool(self.token)

    def mode(self) -> str:
        if self.settings.telegram_mode in {"webhook", "polling"}:
            return self.settings.telegram_mode
        return "webhook" if self.settings.public_base_url else "polling"

    # ---- lifecycle -------------------------------------------------------
    async def start(self) -> None:
        if not self.enabled:
            logger.info("Telegram disabled (no TELEGRAM_BOT_TOKEN)")
            return
        if not self.settings.telegram_allowed_user_ids:
            logger.warning("TELEGRAM_ALLOWED_USER_IDS is empty: the bot will answer nobody. "
                           "Message it /whoami and add your ID.")
        await self.call("setMyCommands", json={"commands": [
            {"command": "new", "description": "Start a fresh conversation"},
            {"command": "memories", "description": "What I remember about you"},
            {"command": "forget", "description": "Forget a memory: /forget 12"},
            {"command": "whoami", "description": "Show your Telegram user ID"},
        ]})
        if self.mode() == "webhook":
            url = f"{self.settings.public_base_url}/telegram/webhook"
            payload = {"url": url, "allowed_updates": ["message"], "drop_pending_updates": False}
            if self.settings.telegram_webhook_secret:
                payload["secret_token"] = self.settings.telegram_webhook_secret
            await self.call("setWebhook", json=payload)
            logger.info("Telegram webhook set to %s", url)
        else:
            await self.call("deleteWebhook", json={"drop_pending_updates": False})
            self._poller = asyncio.create_task(self._poll())
            logger.info("Telegram long polling started")

    async def stop(self) -> None:
        if self._poller:
            self._poller.cancel()
        await self.http.aclose()

    async def call(self, method: str, **kwargs) -> dict:
        r = await self.http.post(f"{self.api}/{method}", **kwargs)
        data = r.json()
        if not data.get("ok"):
            logger.warning("Telegram %s failed: %s", method, data.get("description"))
        return data

    async def _poll(self) -> None:
        offset = 0
        while True:
            try:
                data = await self.call("getUpdates", json={"offset": offset, "timeout": 50,
                                                           "allowed_updates": ["message"]},
                                       timeout=httpx.Timeout(70))
                for update in data.get("result", []):
                    offset = update["update_id"] + 1
                    self.dispatch(update)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Telegram polling error; retrying")
                await asyncio.sleep(5)

    # ---- updates -----------------------------------------------------------
    def check_secret(self, header_value: str | None) -> bool:
        secret = self.settings.telegram_webhook_secret
        return not secret or header_value == secret

    def dispatch(self, update: dict) -> None:
        """Handle an update in the background so the webhook returns to Telegram at once."""
        task = asyncio.create_task(self._handle(update))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _handle(self, update: dict) -> None:
        msg = update.get("message") or {}
        chat_id = msg.get("chat", {}).get("id")
        user_id = str(msg.get("from", {}).get("id", ""))
        if chat_id is None:
            return
        text = (msg.get("text") or msg.get("caption") or "").strip()

        if text.startswith("/whoami"):
            await self.send(chat_id, f"Your Telegram user ID is {user_id}.")
            return
        if user_id not in self.settings.telegram_allowed_user_ids:
            logger.warning("Ignored Telegram message from unauthorised user %s", user_id)
            await self.send(chat_id, f"Sorry, this is a private assistant. (Your ID: {user_id})")
            return

        try:
            if msg.get("voice") or msg.get("audio"):
                text = await self._transcribe(msg.get("voice") or msg.get("audio"))
                if not text:
                    await self.send(chat_id, "I couldn't transcribe that voice note. Voice needs OPENAI_API_KEY.")
                    return
            if not text:
                await self.send(chat_id, "I can read text and voice notes for now.")
                return
            if text.startswith("/start") or text.startswith("/help"):
                await self.send(chat_id, HELP)
                return
            if text.startswith("/new"):
                state = self.agent.short_term.create_session(channel="telegram", external_id=str(chat_id))
                await self.send(chat_id, "Fresh conversation started. Permanent memories are kept.")
                logger.info("New Telegram session %s", state.session_id)
                return
            if text.startswith("/memories"):
                mems = self.agent.long_term.all(limit=50)
                body = "\n".join(f"#{m.id} {m.content}" for m in mems) or "I don't remember anything yet."
                await self.send(chat_id, body)
                return
            if text.startswith("/forget"):
                match = re.search(r"\d+", text)
                ok = bool(match) and self.agent.long_term.forget(int(match.group(0)))
                await self.send(chat_id, "Forgotten." if ok else "Usage: /forget <memory number>")
                return

            session_id = self.agent.short_term.latest_session_for("telegram", str(chat_id))
            if session_id is None:
                session_id = self.agent.short_term.create_session(
                    topic="Telegram", channel="telegram", external_id=str(chat_id)).session_id

            await self._stream_reply(chat_id, session_id, text)
        except Exception:
            logger.exception("Telegram handling failed")
            await self.send(chat_id, "Something went wrong on my side. Please try again.")

    async def _stream_reply(self, chat_id, session_id: str, text: str) -> None:
        """Stream the answer into one Telegram message by editing it as text arrives."""
        typing = asyncio.create_task(self._keep_typing(chat_id))
        message_id = None
        shown = ""
        buffer = ""
        status = ""
        last_edit = 0.0
        result = None

        async def show(body: str) -> None:
            nonlocal message_id, shown, last_edit
            body = body[-MAX_MESSAGE:] if len(body) > MAX_MESSAGE else body
            if not body.strip() or body == shown:
                return
            if message_id is None:
                data = await self.call("sendMessage", json={"chat_id": chat_id, "text": body,
                                                            "link_preview_options": {"is_disabled": True}})
                message_id = (data.get("result") or {}).get("message_id")
            else:
                await self.call("editMessageText", json={"chat_id": chat_id, "message_id": message_id,
                                                         "text": body,
                                                         "link_preview_options": {"is_disabled": True}})
            shown, last_edit = body, time.monotonic()

        try:
            async for event in self.agent.stream_turn(session_id, text, channel="telegram"):
                if event["type"] == "text":
                    buffer += event["delta"]
                    status = ""
                elif event["type"] == "reset":
                    buffer = ""
                elif event["type"] == "status":
                    status = "⏳ " + event["text"]
                elif event["type"] == "done":
                    result = event["result"]
                    continue
                # Telegram allows about one edit per second per chat.
                if time.monotonic() - last_edit > 1.2:
                    await show(buffer + ("\n\n" + status if status else "") if buffer else status)
        finally:
            typing.cancel()
        if result is None:
            return

        for img in result.images[:5]:
            await self.send_photo(chat_id, img)
        for f in result.files[:5]:
            await self.send_file(chat_id, f["id"])
        footer = format_footer(result.sources, result.usage.to_dict())
        chunks = split_message(f"{result.reply}\n\n{footer}")
        if message_id is not None:
            ok = await self.call("editMessageText", json={"chat_id": chat_id, "message_id": message_id,
                                                          "text": chunks[0], "parse_mode": "Markdown",
                                                          "link_preview_options": {"is_disabled": True}})
            if not ok.get("ok"):  # Markdown rejected: plain text
                await self.call("editMessageText", json={"chat_id": chat_id, "message_id": message_id,
                                                         "text": chunks[0],
                                                         "link_preview_options": {"is_disabled": True}})
            rest = chunks[1:]
        else:
            rest = chunks
        for chunk in rest:
            await self.send(chat_id, chunk)

    async def _keep_typing(self, chat_id) -> None:
        while True:
            await self.call("sendChatAction", json={"chat_id": chat_id, "action": "typing"})
            await asyncio.sleep(4.5)

    async def send(self, chat_id, text: str) -> None:
        # Try Markdown first; fall back to plain text if Telegram rejects the formatting.
        data = await self.call("sendMessage", json={"chat_id": chat_id, "text": text, "parse_mode": "Markdown",
                                                    "link_preview_options": {"is_disabled": True}})
        if not data.get("ok"):
            await self.call("sendMessage", json={"chat_id": chat_id, "text": text})

    async def send_photo(self, chat_id, b64_png: str) -> None:
        await self.call("sendPhoto", data={"chat_id": str(chat_id)},
                        files={"photo": ("screenshot.png", base64.b64decode(b64_png), "image/png")})

    async def send_result(self, chat_id, header: str, result) -> bool:
        """Post a finished turn (a scheduled task's reply) with its images, files and sources."""
        footer = format_footer(result.sources, result.usage.to_dict())
        ok = True
        for i, chunk in enumerate(split_message(f"{header}\n\n{result.reply}\n\n{footer}")):
            data = await self.call("sendMessage", json={"chat_id": chat_id, "text": chunk, "parse_mode": "Markdown",
                                                        "link_preview_options": {"is_disabled": True}})
            if not data.get("ok"):
                data = await self.call("sendMessage", json={"chat_id": chat_id, "text": chunk})
            ok = ok and bool(data.get("ok"))
            if not ok:
                logger.warning("Telegram refused a scheduled message for %s: %s", chat_id,
                               str(data.get("description", ""))[:200])
                return False
        for img in result.images[:5]:
            await self.send_photo(chat_id, img)
        for f in result.files[:5]:
            await self.send_file(chat_id, f["id"])
        return ok

    async def send_file(self, chat_id, file_id: str) -> None:
        f = self.agent.files.get(file_id) if getattr(self.agent, "files", None) else None
        if f is not None:
            await self.call("sendDocument", data={"chat_id": str(chat_id)}, files={"document": (f.name, f.data, f.mime)})

    async def _transcribe(self, media: dict) -> str:
        if not os.getenv("OPENAI_API_KEY"):
            return ""
        info = await self.call("getFile", json={"file_id": media["file_id"]})
        path = info.get("result", {}).get("file_path")
        if not path:
            return ""
        audio = await self.http.get(f"https://api.telegram.org/file/bot{self.token}/{path}")
        from openai import AsyncOpenAI

        result = await AsyncOpenAI().audio.transcriptions.create(
            model=os.getenv("TRANSCRIBE_MODEL", "whisper-1"), file=("voice.ogg", audio.content))
        return (result.text or "").strip()
