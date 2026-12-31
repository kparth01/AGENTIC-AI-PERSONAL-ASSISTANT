"""v8: Exa first, SearXNG fallback; search survives blocked engines, an empty search is a failure, and the agent reads before giving up."""
import httpx
import pytest

import app.tools.web as web
from app.harness.agent import READ_FIRST_NOTE
from app.llm.base import LLMResponse
from app.tools.registry import ToolContext, ToolRegistry
from conftest import FakeLLM, tool_call
from test_harness import make_agent

DDG_CHALLENGE = ('<html><body><form id="challenge-form"></form>'
                 '<script src="/anomaly.js?sv=html&cc=sre"></script></body></html>')
BING_PAGE = ('<html><body><ol><li class="b_algo"><h2><a href="https://en.wikipedia.org/wiki/2027_in_film">'
             '2027 in film - Wikipedia</a></h2><p>Films scheduled for release in 2027.</p></li>'
             '<li class="b_algo"><h2><a href="https://news.example/upcoming">Upcoming movies</a></h2>'
             '<p>The biggest releases coming soon.</p></li></ol></body></html>')

# Shape of a real reply from mcp.exa.ai/mcp (server-sent events, text blocks per result).
EXA_SSE = ('event: message\ndata: {"result":{"content":[{"type":"text","text":"Title: 2027 Movies: Release Dates\\n'
           'URL: https://deadline.com/lists/2027-movies/\\nPublished: 2026-12-30T18:30:00.000Z\\nAuthor: D. Gomez\\n'
           'Highlights:\\nChildren of Blood and Bone opens January 15.\\n\\nTitle: 2027 in film\\n'
           'URL: https://en.wikipedia.org/wiki/2027_in_film\\nPublished: N/A\\nHighlights:\\nFilms due in 2027."}]},'
           '"jsonrpc":"2.0","id":1}\n\n')
EXA_EMPTY = 'event: message\ndata: {"result":{"content":[{"type":"text","text":""}]},"jsonrpc":"2.0","id":1}\n\n'


def transport(routes):
    def handler(request: httpx.Request):
        for host, (status, body) in routes.items():
            if request.url.host == host:
                return httpx.Response(status, text=body)
        return httpx.Response(404, text="")
    return httpx.MockTransport(handler)


@pytest.fixture
def mock_http(monkeypatch):
    """Point every httpx.AsyncClient made by the search code at a fake network."""
    routes = {}
    real = httpx.AsyncClient

    def client(*args, **kwargs):
        kwargs.pop("follow_redirects", None)
        return real(*args, transport=transport(routes), **kwargs)

    monkeypatch.setattr(web.httpx, "AsyncClient", client)
    return routes


async def test_duckduckgo_bot_check_is_an_error(mock_http):
    mock_http["html.duckduckgo.com"] = (202, DDG_CHALLENGE)
    with pytest.raises(web.SearchError, match="bot check"):
        await web._search_duckduckgo("upcoming movies")


async def test_exa_is_tried_first_and_parsed(mock_http):
    mock_http["mcp.exa.ai"] = (200, EXA_SSE)
    reg = ToolRegistry()
    reg.extend(web.make_web_tools(searxng_url="https://searx.example/search"))
    ctx = ToolContext("s0", "web")
    out = await reg.run("web_search", {"query": "upcoming movies"}, ctx)
    assert not out.is_error
    assert "2027 Movies: Release Dates (2026-12-30)" in out.text and "January 15" in out.text
    assert [s["url"] for s in ctx.sources] == ["https://deadline.com/lists/2027-movies/",
                                               "https://en.wikipedia.org/wiki/2027_in_film"]


async def test_searxng_is_the_fallback_when_exa_fails(mock_http):
    mock_http["mcp.exa.ai"] = (429, "rate limited")
    mock_http["searx.example"] = (200, '{"results": [{"title": "Searx hit", "url": "https://s.example/", '
                                       '"content": "from searxng"}]}')
    reg = ToolRegistry()
    reg.extend(web.make_web_tools(searxng_url="https://searx.example/search"))
    out = await reg.run("web_search", {"query": "q"}, ToolContext("s5", "web"))
    assert not out.is_error and "Searx hit" in out.text


def test_exa_json_rpc_error_is_a_search_error():
    with pytest.raises(web.SearchError, match="limit"):
        web._parse_exa('{"jsonrpc":"2.0","id":1,"error":{"code":-32000,"message":"Rate limit exceeded"}}')


async def test_falls_back_to_bing_when_exa_is_blocked(mock_http):
    mock_http["mcp.exa.ai"] = (403, "forbidden")
    mock_http["www.bing.com"] = (200, BING_PAGE)
    reg = ToolRegistry()
    reg.extend(web.make_web_tools())
    ctx = ToolContext("s1", "web")
    out = await reg.run("web_search", {"query": "upcoming movies"}, ctx)
    assert not out.is_error and "2027 in film - Wikipedia" in out.text
    assert [s["url"] for s in ctx.sources][0] == "https://en.wikipedia.org/wiki/2027_in_film"


async def test_keyed_provider_used_when_exa_is_empty(mock_http):
    mock_http["mcp.exa.ai"] = (200, EXA_EMPTY)
    mock_http["api.search.brave.com"] = (200, '{"web": {"results": [{"title": "Brave hit", '
                                              '"url": "https://a.example/", "description": "<b>x</b>"}]}}')
    reg = ToolRegistry()
    reg.extend(web.make_web_tools(brave_key="k"))
    out = await reg.run("web_search", {"query": "q"}, ToolContext("s2", "web"))
    assert "Brave hit" in out.text


async def test_all_backends_empty_is_a_failure_with_next_steps(mock_http):
    mock_http["mcp.exa.ai"] = (429, "rate limited")
    mock_http["www.bing.com"] = (200, "<html><body>No results</body></html>")
    reg = ToolRegistry()
    reg.extend(web.make_web_tools())
    ctx = ToolContext("s3", "web")
    out = await reg.run("web_search", {"query": "upcoming movies"}, ctx)
    assert out.is_error and ctx.sources == []
    assert "exa: HTTP 429" in out.text and "bing: no results" in out.text
    assert "wikipedia.org/wiki" in out.text and "web_fetch" in out.text


async def test_agent_reads_a_page_before_saying_it_found_nothing(monkeypatch):
    async def empty(query):
        return []

    pages = {"https://en.wikipedia.org/wiki/2027_in_film": b"<html><head><title>2027 in film</title></head>"
                                                          b"<body>Avengers: Secret Wars opens in May 2027.</body></html>"}

    async def fake_download(url, allow_private):
        return url, 200, "text/html", pages[url]

    async def empty_exa(key, query):
        return []

    monkeypatch.setattr(web, "_search_exa", empty_exa)
    monkeypatch.setattr(web, "_search_bing", empty)
    monkeypatch.setattr(web, "download", fake_download)
    llm = FakeLLM([
        tool_call("web_search", query="upcoming movies 2027"),
        LLMResponse(text="I couldn't find current info on upcoming movies. Check IMDb.", input_tokens=300),
        tool_call("web_fetch", url="https://en.wikipedia.org/wiki/2027_in_film"),
        LLMResponse(text="Avengers: Secret Wars opens in May 2027.", input_tokens=500),
    ])
    agent = make_agent(llm)
    agent.tools.extend(web.make_web_tools())
    state = agent.short_term.create_session()
    events = [e async for e in agent.stream_turn(state.session_id, "Which new movies are coming up?")]
    result = events[-1]["result"]
    assert result.reply == "Avengers: Secret Wars opens in May 2027."
    assert [s["url"] for s in result.sources] == ["https://en.wikipedia.org/wiki/2027_in_film"]
    # The give-up answer was replaced: a reset went to the UI and the model got the read-first note.
    assert any(e["type"] == "reset" for e in events)
    third = [c for c in llm.calls if c["tools"] is not None][2]
    assert third["messages"][-1]["content"] == READ_FIRST_NOTE
    # The search failure was reported as an error, not "ok".
    search_result = next(m for m in third["messages"] if m["role"] == "tool")
    assert search_result["is_error"]


async def test_no_nudge_when_a_page_was_read_or_no_search(monkeypatch):
    llm = FakeLLM([LLMResponse(text="Hello!")])
    agent = make_agent(llm)
    state = agent.short_term.create_session()
    result = await agent.run_turn(state.session_id, "hi")
    assert result.reply == "Hello!" and len([c for c in llm.calls if c["tools"] is not None]) == 1


def test_bing_redirect_links_are_decoded():
    wrapped = ("https://www.bing.com/ck/a?!&&p=abc&ptn=3&ver=2&hsh=4"
               "&u=a1aHR0cHM6Ly9lbi53aWtpcGVkaWEub3JnL3dpa2kvMjAyN19pbl9maWxt&ntb=1")
    assert web._bing_target(wrapped) == "https://en.wikipedia.org/wiki/2027_in_film"
    assert web._bing_target("https://example.com/x") == "https://example.com/x"
