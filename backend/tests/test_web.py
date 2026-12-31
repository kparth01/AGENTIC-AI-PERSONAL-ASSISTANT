import pytest

import app.tools.web as web
from app.harness.agent import collect_references, format_footer
from app.llm.base import LLMResponse
from app.tools.registry import ToolContext, ToolRegistry
from conftest import FakeLLM, tool_call
from test_harness import make_agent


def make_pdf(text: str) -> bytes:
    """A minimal one-page PDF with a line of text (correct xref offsets)."""
    stream = f"BT /F1 18 Tf 72 720 Td ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, obj in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode()
    return bytes(out)


@pytest.fixture
def fake_web(monkeypatch):
    pages = {
        "https://example.com/guide": ("text/html", b"<html><head><title>Guide Page</title></head>"
                                                   b"<body><p>Visa rules: 30 days.</p><script>x()</script></body></html>"),
        "https://example.com/report.pdf": ("application/pdf", make_pdf("Revenue grew 12 percent")),
        "https://example.com/missing": ("text/html", b"<html>Not found</html>"),
    }

    async def fake_download(url, allow_private):
        ctype, body = pages[url]
        return url, 404 if url.endswith("missing") else 200, ctype, body

    async def fake_search(query):
        return [{"title": "Guide Page", "url": "https://example.com/guide", "snippet": "visa info"},
                {"title": "Report", "url": "https://example.com/report.pdf", "snippet": "annual report"}]

    monkeypatch.setattr(web, "download", fake_download)
    monkeypatch.setattr(web, "_search_exa", lambda key, query: fake_search(query))
    reg = ToolRegistry()
    reg.extend(web.make_web_tools())
    return reg


async def test_web_search_returns_links_and_records_them(fake_web):
    ctx = ToolContext("s", "web")
    out = await fake_web.run("web_search", {"query": "visa rules"}, ctx)
    assert "https://example.com/guide" in out.text and "1. Guide Page" in out.text
    assert [s["kind"] for s in ctx.sources] == ["search", "search"]


async def test_web_fetch_reads_html_and_pdf(fake_web):
    ctx = ToolContext("s", "web")
    page = await fake_web.run("web_fetch", {"url": "https://example.com/guide"}, ctx)
    assert "Title: Guide Page" in page.text and "Visa rules: 30 days." in page.text and "x()" not in page.text
    pdf = await fake_web.run("web_fetch", {"url": "https://example.com/report.pdf"}, ctx)
    assert "Revenue grew 12 percent" in pdf.text and "Pages: 1" in pdf.text
    assert [s["kind"] for s in ctx.sources] == ["web", "pdf"]
    missing = await fake_web.run("web_fetch", {"url": "https://example.com/missing"}, ctx)
    assert "404" in missing.text and len(ctx.sources) == 2  # failed pages are not sources


async def test_web_fetch_blocks_private_hosts():
    reg = ToolRegistry()
    reg.extend(web.make_web_tools())
    out = await reg.run("web_fetch", {"url": "http://localhost:8000/status"}, ToolContext("s", "web"))
    assert out.is_error and "blocked" in out.text


async def test_turn_reports_sources_and_token_usage(fake_web, monkeypatch):
    llm = FakeLLM([
        tool_call("web_search", query="visa rules"),
        tool_call("web_fetch", url="https://example.com/guide"),
        tool_call("web_fetch", url="https://example.com/report.pdf"),
        LLMResponse(text="Stay is 30 days; revenue grew 12%.", input_tokens=900, output_tokens=40,
                    cache_read_tokens=600),
    ])
    agent = make_agent(llm)
    agent.tools.extend(web.make_web_tools())  # uses the faked download/search
    state = agent.short_term.create_session()
    events = [e async for e in agent.stream_turn(state.session_id, "what are the visa rules and revenue?")]
    statuses = [e["text"] for e in events if e["type"] == "status"]
    assert statuses[0] == "Searching the web: visa rules" and statuses[1].startswith("Reading https://")
    result = events[-1]["result"]
    assert [s["kind"] for s in result.sources] == ["web", "pdf"]
    assert result.sources[1]["title"] == "report.pdf" and result.sources[0]["tokens"] > 0
    u = result.usage
    assert u.web_searches == 1 and u.search_result_tokens > 0
    assert u.pages_read == 2 and u.page_tokens > 0
    assert u.model_calls == 5  # 4 main calls + chat title
    assert u.input_tokens == 200 + 200 + 200 + 900 and u.cache_read_tokens == 600
    footer = format_footer(result.sources, u.to_dict())
    assert "Sources:" in footer and "[PDF]" in footer and "1 search" in footer and "2 pages read" in footer


def test_references_fall_back_to_search_results():
    found = [{"kind": "search", "url": f"https://x.test/{i}", "title": str(i)} for i in range(8)]
    refs = collect_references(found)
    assert len(refs) == 5 and refs[0]["url"] == "https://x.test/0"
    found.append({"kind": "web", "url": "https://x.test/3", "title": "3", "tokens": 50})
    found.append({"kind": "web", "url": "https://x.test/3", "title": "3", "tokens": 25})
    assert collect_references(found) == [{"kind": "web", "url": "https://x.test/3", "title": "3", "tokens": 75}]
    assert "Search results:" in format_footer(collect_references(found[:2]), {"input_tokens": 10})


async def test_streamed_preamble_before_tool_call_is_reset():
    class Streamy(FakeLLM):
        async def stream(self, **kw):
            async for ev in super().stream(**kw):
                yield ev

    llm = Streamy([LLMResponse(text="Let me check.", tool_calls=tool_call("current_time").tool_calls,
                               stop_reason="tool_use"),
                   LLMResponse(text="It is noon.")])
    agent = make_agent(llm)
    state = agent.short_term.create_session()
    kinds = [e["type"] for e in [e async for e in agent.stream_turn(state.session_id, "what time is it")]]
    assert kinds == ["text", "reset", "status", "text", "done"]
