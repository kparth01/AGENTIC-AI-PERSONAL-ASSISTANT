"""A real headless Chromium (Playwright) the agent can drive: open, read, click, type, screenshot.

One browser process is shared; each chat session gets its own context (cookies, tabs).
The browser starts on first use and shuts down after BROWSER_IDLE_SECONDS without use,
so it costs no memory while idle. Navigation to private or internal hosts is blocked.
"""
from __future__ import annotations

import asyncio
import base64
import logging
import time

from .registry import Tool, ToolContext, ToolOutput, schema
from .web import blocked_message, check_url, detect_block, is_blocked, mark_blocked

logger = logging.getLogger(__name__)

SNAPSHOT_JS = r"""
() => {
  document.querySelectorAll('[data-pa-id]').forEach(e => e.removeAttribute('data-pa-id'));
  const sel = 'a[href], button, input, textarea, select, [role=button], [role=link], [role=tab], [onclick]';
  const out = [];
  let n = 0;
  for (const el of document.querySelectorAll(sel)) {
    const r = el.getBoundingClientRect();
    const st = getComputedStyle(el);
    if (r.width === 0 || r.height === 0 || st.visibility === 'hidden' || st.display === 'none') continue;
    if (el.type === 'hidden') continue;
    n += 1;
    el.setAttribute('data-pa-id', String(n));
    const label = (el.innerText || el.value || el.getAttribute('aria-label') || el.getAttribute('placeholder')
      || el.getAttribute('name') || el.getAttribute('title') || '').trim().replace(/\s+/g, ' ').slice(0, 80);
    out.push({id: n, tag: el.tagName.toLowerCase(), type: el.getAttribute('type') || '', label,
              href: (el.getAttribute('href') || '').slice(0, 120)});
    if (n >= 150) break;
  }
  const text = document.body ? document.body.innerText.replace(/\n{3,}/g, '\n\n') : '';
  return {title: document.title, url: location.href, text, elements: out};
}
"""

MAX_PAGE_TEXT = 12_000


class _Session:
    def __init__(self, context, page):
        self.context = context
        self.page = page
        self.last_used = time.time()


class BrowserManager:
    def __init__(self, idle_seconds: int = 300, allow_private: bool = False):
        self.idle_seconds = idle_seconds
        self.allow_private = allow_private
        self._pw = None
        self._browser = None
        self._sessions: dict[str, _Session] = {}
        self._lock = asyncio.Lock()
        self._reaper: asyncio.Task | None = None

    async def _ensure_browser(self):
        if self._browser is not None and self._browser.is_connected():
            return self._browser
        from playwright.async_api import async_playwright  # imported lazily: heavy

        self._pw = await async_playwright().start()
        self._browser = await self._pw.chromium.launch(
            headless=True,
            args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu"],
        )
        if self._reaper is None or self._reaper.done():
            self._reaper = asyncio.create_task(self._reap())
        logger.info("Browser started")
        return self._browser

    async def page(self, session_id: str):
        async with self._lock:
            sess = self._sessions.get(session_id)
            if sess is None or sess.page.is_closed():
                browser = await self._ensure_browser()
                context = await browser.new_context(
                    viewport={"width": 1280, "height": 900},
                    user_agent="Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
                               "Chrome/130 Safari/537.36",
                )
                await context.route("**/*", self._guard)
                sess = _Session(context, await context.new_page())
                self._sessions[session_id] = sess
            sess.last_used = time.time()
            return sess.page

    async def _guard(self, route):
        request = route.request
        if request.is_navigation_request():
            try:
                await asyncio.to_thread(check_url, request.url, self.allow_private)
            except ValueError as exc:
                logger.warning("Blocked navigation to %s: %s", request.url, exc)
                await route.abort("blockedbyclient")
                return
        await route.continue_()

    async def close_session(self, session_id: str) -> None:
        sess = self._sessions.pop(session_id, None)
        if sess:
            await sess.context.close()

    async def shutdown(self) -> None:
        for sid in list(self._sessions):
            await self.close_session(sid)
        if self._browser is not None:
            await self._browser.close()
            self._browser = None
        if self._pw is not None:
            await self._pw.stop()
            self._pw = None

    async def _reap(self) -> None:
        while True:
            await asyncio.sleep(30)
            now = time.time()
            for sid, sess in list(self._sessions.items()):
                if now - sess.last_used > self.idle_seconds:
                    await self.close_session(sid)
            if not self._sessions and self._browser is not None:
                await self.shutdown()
                logger.info("Browser stopped after idling")
                return


def _format_snapshot(snap: dict) -> str:
    text = snap.get("text", "")
    if len(text) > MAX_PAGE_TEXT:
        text = text[:MAX_PAGE_TEXT] + "\n[... page text cut; scroll or use browser_find for more ...]"
    elements = "\n".join(
        f"[{e['id']}] {e['tag']}{'(' + e['type'] + ')' if e['type'] else ''} {e['label']}"
        + (f" -> {e['href']}" if e["href"] and e["tag"] == "a" else "")
        for e in snap.get("elements", [])
    )
    return (f"Title: {snap.get('title')}\nURL: {snap.get('url')}\n\n--- Page text ---\n{text}\n\n"
            f"--- Interactive elements (use the number with browser_click / browser_type) ---\n{elements}")


def make_browser_tools(manager: BrowserManager) -> list[Tool]:
    async def snapshot(page, ctx: ToolContext | None = None, session_id: str | None = None) -> str | ToolOutput:
        await page.wait_for_load_state("domcontentloaded")
        snap = await page.evaluate(SNAPSHOT_JS)
        reason = detect_block(200, snap.get("title", ""), snap.get("text", ""))
        if reason:  # a CAPTCHA / bot wall is neither content nor a source
            sid = session_id or (ctx.session_id if ctx else None)
            if sid:
                mark_blocked(sid, snap.get("url", ""))
            return ToolOutput(blocked_message(snap.get("url", ""), reason), is_error=True)
        if ctx is not None:  # a page reached by navigating counts as a source read
            ctx.add_source("browser", snap.get("url", ""), snap.get("title", ""))
        return _format_snapshot(snap)

    async def browser_open(ctx: ToolContext, url: str) -> str | ToolOutput:
        if is_blocked(ctx.session_id, url):
            return ToolOutput(blocked_message(url, "it already blocked this chat with a bot check"), is_error=True)
        url = await asyncio.to_thread(check_url, url, manager.allow_private)
        page = await manager.page(ctx.session_id)
        await page.goto(url, wait_until="domcontentloaded", timeout=30_000)
        try:
            await page.wait_for_load_state("networkidle", timeout=5_000)
        except Exception:
            pass  # busy pages never go idle; what has loaded is enough
        return await snapshot(page, ctx)

    async def browser_read(ctx: ToolContext) -> str:
        return await snapshot(await manager.page(ctx.session_id))

    async def browser_click(ctx: ToolContext, element_id: int) -> str:
        page = await manager.page(ctx.session_id)
        before = page.url
        await page.locator(f'[data-pa-id="{int(element_id)}"]').first.click(timeout=10_000)
        try:
            await page.wait_for_load_state("networkidle", timeout=5_000)
        except Exception:
            pass
        return await snapshot(page, ctx if page.url != before else None)

    async def browser_type(ctx: ToolContext, element_id: int, text: str, press_enter: bool = False) -> str:
        page = await manager.page(ctx.session_id)
        before = page.url
        field = page.locator(f'[data-pa-id="{int(element_id)}"]').first
        await field.fill(text, timeout=10_000)
        if press_enter:
            await field.press("Enter")
            try:
                await page.wait_for_load_state("networkidle", timeout=8_000)
            except Exception:
                pass
        return await snapshot(page, ctx if page.url != before else None)

    async def browser_scroll(ctx: ToolContext, direction: str = "down") -> str:
        page = await manager.page(ctx.session_id)
        await page.mouse.wheel(0, -800 if direction == "up" else 800)
        await page.wait_for_timeout(400)
        return await snapshot(page)

    async def browser_back(ctx: ToolContext) -> str:
        page = await manager.page(ctx.session_id)
        await page.go_back(wait_until="domcontentloaded")
        return await snapshot(page, ctx)

    async def browser_find(ctx: ToolContext, text: str) -> str:
        page = await manager.page(ctx.session_id)
        body = await page.evaluate("() => document.body ? document.body.innerText : ''")
        lines = body.splitlines()
        hits = [i for i, line in enumerate(lines) if text.lower() in line.lower()][:10]
        if not hits:
            return f"'{text}' not found on the page."
        return "\n---\n".join("\n".join(lines[max(0, i - 3): i + 4]) for i in hits)

    async def browser_screenshot(ctx: ToolContext, full_page: bool = False) -> ToolOutput:
        page = await manager.page(ctx.session_id)
        png = await page.screenshot(full_page=full_page, type="png")
        b64 = base64.b64encode(png).decode()
        ctx.images.append(b64)
        return ToolOutput(f"Screenshot of {page.url} taken; the owner will see it with your reply.", images=[b64])

    async def browser_close(ctx: ToolContext) -> str:
        await manager.close_session(ctx.session_id)
        return "Browser session closed."

    id_param = {"element_id": {"type": "integer", "description": "Number shown in [brackets] in the last page view"}}
    return [
        Tool("browser_open", "Open a URL in a headless Chrome browser and return the page text and its numbered "
             "interactive elements. Only for tasks that need interaction (filling a form, clicking through a "
             "multi-step flow, a screenshot) or when the owner asks for the browser. Not for looking things "
             "up or reading pages: use web_search and web_fetch for that. Never use it to get around a "
             "site that blocked web_fetch, and never try to solve a CAPTCHA.",
             schema({"url": {"type": "string"}}, ["url"]), browser_open),
        Tool("browser_read", "Re-read the current browser page.", schema(), browser_read),
        Tool("browser_click", "Click an element on the current page by its number.",
             schema(id_param, ["element_id"]), browser_click),
        Tool("browser_type", "Type into an input on the current page by its number; set press_enter to submit.",
             schema({**id_param, "text": {"type": "string"}, "press_enter": {"type": "boolean"}},
                    ["element_id", "text"]), browser_type),
        Tool("browser_scroll", "Scroll the current page up or down.",
             schema({"direction": {"type": "string", "enum": ["up", "down"]}}), browser_scroll),
        Tool("browser_back", "Go back to the previous page.", schema(), browser_back),
        Tool("browser_find", "Find text on the current page and return the surrounding lines.",
             schema({"text": {"type": "string"}}, ["text"]), browser_find),
        Tool("browser_screenshot", "Take a screenshot of the current page. The owner sees it with your reply.",
             schema({"full_page": {"type": "boolean"}}), browser_screenshot),
        Tool("browser_close", "Close this chat's browser session when the task is done.", schema(), browser_close),
    ]
