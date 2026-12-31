"""v7: look things up over plain HTTP, skip bot walls, keep them out of sources, keep the browser for interaction."""
import pytest

import app.tools.web as web
from app.harness.agent import build_system_prompt
from app.llm.base import LLMResponse
from app.tools.browser import make_browser_tools
from app.tools.registry import ToolContext, ToolRegistry
from conftest import FakeLLM, tool_call
from test_harness import make_agent

CAPTCHA = (b"<html><head><title>IMDb</title></head><body><h1>Let's confirm you are human</h1>"
           b"<p>Complete the security check before continuing.</p></body></html>")
ARTICLE = ("<html><head><title>New movies this week</title></head><body>"
           + "<p>Dune Part Three opens Friday. Reviewers praise it.</p>" * 80
           + "<p>Side note: the ticket site added a captcha last year.</p></body></html>").encode()


@pytest.fixture
def sites(monkeypatch):
    web._BLOCKED.clear()
    calls = []
    pages = {
        "https://www.imdb.com/calendar/": (200, CAPTCHA),
        "https://news.example/movies": (200, ARTICLE),
        "https://api.example/limited": (429, b"Too many requests"),
        "https://cf.example/": (403, b"<html><head><title>Just a moment...</title></head><body>Checking your browser"
                                     b"</body></html>"),
    }

    async def fake_download(url, allow_private):
        calls.append(url)
        status, body = pages[url]
        return url, status, "text/html", body

    async def fake_search(query):
        return [{"title": "Release calendar", "url": "https://www.imdb.com/calendar/", "snippet": "upcoming"},
                {"title": "New movies this week", "url": "https://news.example/movies", "snippet": "this week"}]

    monkeypatch.setattr(web, "download", fake_download)
    monkeypatch.setattr(web, "_search_exa", lambda key, query: fake_search(query))
    reg = ToolRegistry()
    reg.extend(web.make_web_tools())
    return reg, calls


def test_detect_block():
    assert web.detect_block(200, "IMDb", "Let's confirm you are human. Security check.")
    assert web.detect_block(403, "Just a moment...", "")
    assert web.detect_block(429, "", "slow down")
    assert web.detect_block(200, "Attention Required! | Cloudflare", "")
    long_article = "Movies open Friday. " * 300 + "The site added a captcha."
    assert web.detect_block(200, "New movies this week", long_article) is None
    assert web.detect_block(200, "Python docs", "Normal page") is None


async def test_captcha_page_is_an_error_not_a_source_and_host_is_skipped_afterwards(sites):
    reg, calls = sites
    ctx = ToolContext("chat-1", "web")
    out = await reg.run("web_fetch", {"url": "https://www.imdb.com/calendar/"}, ctx)
    assert out.is_error and "imdb.com did not return its content" in out.text
    assert "Read another result" in out.text and "browser" in out.text
    assert ctx.sources == []
    # Same host again in this chat: refused without another request.
    again = await reg.run("web_fetch", {"url": "https://imdb.com/title/tt123/"}, ToolContext("chat-1", "web"))
    assert again.is_error and calls == ["https://www.imdb.com/calendar/"]
    # Another chat may still try.
    other = await reg.run("web_fetch", {"url": "https://www.imdb.com/calendar/"}, ToolContext("chat-2", "web"))
    assert other.is_error and len(calls) == 2


async def test_rate_limits_and_cloudflare_walls_are_blocks(sites):
    reg, _ = sites
    for url in ("https://api.example/limited", "https://cf.example/"):
        ctx = ToolContext("chat-3", "web")
        out = await reg.run("web_fetch", {"url": url}, ctx)
        assert out.is_error and "not a source" in out.text and ctx.sources == []


async def test_real_article_mentioning_captcha_is_read(sites):
    reg, _ = sites
    ctx = ToolContext("chat-4", "web")
    out = await reg.run("web_fetch", {"url": "https://news.example/movies"}, ctx)
    assert not out.is_error and "Dune Part Three" in out.text
    assert [s["url"] for s in ctx.sources] == ["https://news.example/movies"]


async def test_turn_moves_on_from_a_blocked_site_and_lists_only_real_sources(sites):
    llm = FakeLLM([
        tool_call("web_search", query="movie releases last week"),
        tool_call("web_fetch", url="https://www.imdb.com/calendar/"),
        tool_call("web_fetch", url="https://news.example/movies"),
        LLMResponse(text="Dune Part Three opened on Friday.", input_tokens=500),
    ])
    agent = make_agent(llm)
    agent.tools.extend(web.make_web_tools())
    state = agent.short_term.create_session()
    result = await agent.run_turn(state.session_id, "latest movie releases last week")
    assert [s["url"] for s in result.sources] == ["https://news.example/movies"]
    tool_msgs = [m for m in llm.calls[2]["messages"] if m["role"] == "tool"]
    assert tool_msgs[-1]["is_error"] and "Read another result" in tool_msgs[-1]["content"]


class FakePage:
    def __init__(self, snap):
        self.snap, self.url, self.opened = snap, "about:blank", []

    async def goto(self, url, **kw):
        self.opened.append(url)
        self.url = url

    async def wait_for_load_state(self, *a, **kw):
        return None

    async def evaluate(self, js):
        return self.snap


class FakeManager:
    allow_private = False

    def __init__(self, page):
        self._page = page

    async def page(self, session_id):
        return self._page


@pytest.fixture
def no_dns(monkeypatch):
    import app.tools.browser as browser
    monkeypatch.setattr(browser, "check_url", lambda url, allow_private: url)
    web._BLOCKED.clear()


async def test_browser_treats_captcha_as_block_and_refuses_blocked_hosts(no_dns):
    page = FakePage({"title": "IMDb", "url": "https://www.imdb.com/calendar/",
                     "text": "Let's confirm you are human", "elements": []})
    reg = ToolRegistry()
    reg.extend(make_browser_tools(FakeManager(page)))
    ctx = ToolContext("chat-5", "web")
    out = await reg.run("browser_open", {"url": "https://www.imdb.com/calendar/"}, ctx)
    assert out.is_error and "never try to get past a CAPTCHA" in out.text and ctx.sources == []
    again = await reg.run("browser_open", {"url": "https://www.imdb.com/"}, ToolContext("chat-5", "web"))
    assert again.is_error and page.opened == ["https://www.imdb.com/calendar/"]


async def test_browser_refuses_a_site_that_blocked_web_fetch(sites, no_dns):
    reg, _ = sites
    await reg.run("web_fetch", {"url": "https://www.imdb.com/calendar/"}, ToolContext("chat-6", "web"))
    page = FakePage({"title": "x", "url": "", "text": "", "elements": []})
    breg = ToolRegistry()
    breg.extend(make_browser_tools(FakeManager(page)))
    out = await breg.run("browser_open", {"url": "https://www.imdb.com/calendar/"}, ToolContext("chat-6", "web"))
    assert out.is_error and page.opened == []


def test_prompt_and_tool_descriptions_route_lookups_away_from_the_browser():
    prompt = build_system_prompt("Parth")
    assert "Look things up programmatically" in prompt and "Never try to get past a CAPTCHA" in prompt
    assert "Never use them just to read or look" in prompt
    browser_open = next(t for t in make_browser_tools(FakeManager(None)) if t.name == "browser_open")
    assert "Not for looking things up" in browser_open.description
    fetch = next(t for t in web.make_web_tools() if t.name == "web_fetch")
    assert "RSS" in fetch.description and "don't switch to the browser" in fetch.description
