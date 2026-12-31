"""web_search finds links; web_fetch reads a page or PDF. No browser needed (the browser tools cover the rest)."""
from __future__ import annotations

import asyncio
import html
import io
import ipaddress
import re
import socket
from urllib.parse import parse_qs, unquote, urljoin, urlparse

import httpx
import logging

from .registry import Tool, ToolContext, ToolOutput, schema

logger = logging.getLogger(__name__)
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130 Safari/537.36"


def check_url(url: str, allow_private: bool = False) -> str:
    """Allow only http(s) to public hosts, so the agent can't reach the server's internal network."""
    parsed = urlparse(url if "://" in url else f"https://{url}")
    if parsed.scheme not in {"http", "https"}:
        raise ValueError("only http and https URLs are allowed")
    host = parsed.hostname or ""
    if not host:
        raise ValueError("URL has no host")
    if allow_private:
        return parsed.geturl()
    if host == "localhost" or host.endswith((".internal", ".local", ".localhost")):
        raise ValueError("private hosts are blocked")
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror as exc:
        raise ValueError(f"cannot resolve {host}") from exc
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            raise ValueError("private network addresses are blocked")
    return parsed.geturl()


def html_to_text(raw: str) -> str:
    raw = re.sub(r"(?is)<(script|style|noscript|svg|head)[^>]*>.*?</\1>", " ", raw)
    raw = re.sub(r"(?i)<br\s*/?>|</(p|div|li|h[1-6]|tr)>", "\n", raw)
    text = html.unescape(re.sub(r"<[^>]+>", " ", raw))
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    return re.sub(r"\n\s*\n+", "\n\n", text).strip()


class SearchError(Exception):
    """A search backend answered with nothing usable (blocked, rate limited, error)."""


EXA_MCP_URL = "https://mcp.exa.ai/mcp"


def _parse_exa(body: str) -> list[dict]:
    """Exa's MCP endpoint answers JSON-RPC, as plain JSON or as server-sent events, with text blocks
    of 'Title: / URL: / Published: / Author: / Highlights:' per result."""
    import json

    body = body.strip()
    msg = None
    if body.startswith("{"):
        msg = json.loads(body)
    else:
        for line in reversed([ln[5:].strip() for ln in body.splitlines() if ln.startswith("data:")]):
            try:
                msg = json.loads(line)
                break
            except ValueError:
                continue
    if not isinstance(msg, dict):
        raise SearchError("unreadable response")
    if msg.get("error"):
        raise SearchError(str(msg["error"].get("message", msg["error"]) if isinstance(msg["error"], dict) else msg["error"])[:200])
    result = msg.get("result") or {}
    text = "\n".join(c.get("text", "") for c in result.get("content", []) if c.get("type") == "text")
    if result.get("isError"):
        raise SearchError(text[:200] or "error")
    try:  # some Exa versions return the API's JSON as text
        data = json.loads(text)
        return [{"title": x.get("title") or "", "url": x.get("url") or "",
                 "snippet": (x.get("text") or x.get("summary") or " ".join(x.get("highlights") or []))[:500],
                 "published": (x.get("publishedDate") or "")[:10]} for x in data.get("results", [])]
    except (ValueError, AttributeError):
        pass
    out = []
    for block in re.split(r"\n(?=Title:)", "\n" + text):
        url = re.search(r"^URL:\s*(\S+)", block, re.M)
        if not url:
            continue
        title = re.search(r"^Title:\s*(.*)$", block, re.M)
        date = re.search(r"^Published(?: Date)?:\s*(\S+)", block, re.M)
        body_m = re.search(r"^(?:Highlights|Text|Summary):\s*(.*)", block, re.M | re.S)
        snippet = re.sub(r"\s+", " ", body_m.group(1)).strip() if body_m else ""
        out.append({"title": title.group(1).strip() if title else "", "url": url.group(1),
                    "snippet": snippet[:500], "published": date.group(1)[:10] if date and date.group(1)[:1].isdigit() else ""})
    return out


async def _search_exa(api_key: str, query: str) -> list[dict]:
    """Exa's hosted MCP server: works without a key (rate limited); EXA_API_KEY lifts the limit."""
    params = {"exaApiKey": api_key} if api_key else None
    payload = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
               "params": {"name": "web_search_exa", "arguments": {"query": query, "numResults": 8}}}
    async with httpx.AsyncClient(timeout=30) as client:
        r = await client.post(EXA_MCP_URL, params=params, json=payload,
                              headers={"Accept": "application/json, text/event-stream"})
    if r.status_code != 200:
        raise SearchError(f"HTTP {r.status_code}")
    return _parse_exa(r.text)


async def _search_brave(api_key: str, query: str) -> list[dict]:
    async with httpx.AsyncClient(timeout=15) as client:
        r = await client.get("https://api.search.brave.com/res/v1/web/search",
                             params={"q": query, "count": 8},
                             headers={"Accept": "application/json", "X-Subscription-Token": api_key})
    if r.status_code != 200:
        raise SearchError(f"HTTP {r.status_code}")
    return [{"title": x.get("title", ""), "url": x.get("url", ""), "snippet": html_to_text(x.get("description", ""))}
            for x in (r.json().get("web") or {}).get("results", [])[:8]]


async def _search_tavily(api_key: str, query: str) -> list[dict]:
    async with httpx.AsyncClient(timeout=20) as client:
        r = await client.post("https://api.tavily.com/search", json={"query": query, "max_results": 8},
                              headers={"Authorization": f"Bearer {api_key}"})
    if r.status_code != 200:
        raise SearchError(f"HTTP {r.status_code}")
    return [{"title": x.get("title", ""), "url": x.get("url", ""), "snippet": x.get("content", "")[:400]}
            for x in r.json().get("results", [])[:8]]


async def _search_searxng(url: str, query: str) -> list[dict]:
    async with httpx.AsyncClient(timeout=15) as client:
        r = await client.get(url, params={"q": query, "format": "json", "language": "en"})
    if r.status_code != 200:
        raise SearchError(f"HTTP {r.status_code}")
    return [{"title": x.get("title", ""), "url": x.get("url", ""), "snippet": x.get("content", "")}
            for x in r.json().get("results", [])[:8]]


def _looks_challenged(status: int, body: str) -> bool:
    return status in (202, 403, 429) or bool(re.search(r"anomaly\.js|challenge-form|captcha", body[:20000], re.I))


async def _search_duckduckgo(query: str) -> list[dict]:
    async with httpx.AsyncClient(timeout=15, headers={"User-Agent": UA}, follow_redirects=True) as client:
        r = await client.post("https://html.duckduckgo.com/html/", data={"q": query})
    results = []
    for block in re.findall(r'(?s)<div class="result results_links.*?</div>\s*</div>', r.text)[:8]:
        link = re.search(r'class="result__a" href="([^"]+)"[^>]*>(.*?)</a>', block, re.S)
        snippet = re.search(r'class="result__snippet"[^>]*>(.*?)</a>', block, re.S)
        if not link:
            continue
        href = link.group(1)
        if "uddg=" in href:
            href = unquote(parse_qs(urlparse(href).query).get("uddg", [href])[0])
        results.append({"title": html_to_text(link.group(2)), "url": href,
                        "snippet": html_to_text(snippet.group(1)) if snippet else ""})
    if not results and _looks_challenged(r.status_code, r.text):
        raise SearchError(f"bot check (HTTP {r.status_code})")
    return results


def _bing_target(url: str) -> str:
    """Bing wraps results in bing.com/ck/a?...&u=a1<base64url>; return the real address."""
    if "bing.com/ck/a" not in url:
        return url
    import base64
    from urllib.parse import parse_qs, urlparse

    u = (parse_qs(urlparse(url).query).get("u") or [""])[0]
    if u.startswith("a1"):
        b64 = u[2:]
        try:
            target = base64.urlsafe_b64decode(b64 + "=" * (-len(b64) % 4)).decode()
            if target.startswith(("http://", "https://")):
                return target
        except Exception:
            pass
    return url


async def _search_bing(query: str) -> list[dict]:
    headers = {"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"}
    async with httpx.AsyncClient(timeout=15, headers=headers, follow_redirects=True) as client:
        r = await client.get("https://www.bing.com/search", params={"q": query, "setlang": "en"})
    results = []
    for block in re.findall(r'(?s)<li class="b_algo".*?</li>', r.text)[:8]:
        link = re.search(r'<h2[^>]*>\s*<a[^>]+href="(https?://[^"]+)"[^>]*>(.*?)</a>', block, re.S)
        snippet = re.search(r'<p[^>]*>(.*?)</p>', block, re.S)
        if link:
            results.append({"title": html_to_text(link.group(2)), "url": _bing_target(html.unescape(link.group(1))),
                            "snippet": html_to_text(snippet.group(1)) if snippet else ""})
    if not results and _looks_challenged(r.status_code, r.text):
        raise SearchError(f"bot check (HTTP {r.status_code})")
    return results


def search_backends(searxng_url: str = "", brave_key: str = "", tavily_key: str = "",
                    exa_key: str = "") -> list[tuple[str, object]]:
    """Backends in the order tried: Exa (keyless) first, SearXNG as the fallback, then any keyed
    providers, then Bing as a last resort. DuckDuckGo is left out: it answers servers with a bot check."""
    # Looked up at call time so tests can replace them.
    chain: list[tuple[str, object]] = [("exa", lambda q: _search_exa(exa_key, q))]
    if searxng_url:
        chain.append(("searxng", lambda q: _search_searxng(searxng_url, q)))
    if brave_key:
        chain.append(("brave", lambda q: _search_brave(brave_key, q)))
    if tavily_key:
        chain.append(("tavily", lambda q: _search_tavily(tavily_key, q)))
    chain.append(("bing", lambda q: _search_bing(q)))
    return chain


MAX_DOWNLOAD = 20 * 1024 * 1024  # 20 MB
MAX_PDF_PAGES = 150


def html_title(raw: str) -> str:
    match = re.search(r"(?is)<title[^>]*>(.*?)</title>", raw)
    return html_to_text(match.group(1))[:200] if match else ""


def pdf_to_text(data: bytes) -> tuple[str, str, int]:
    """Return (title, text, page count) of a PDF."""
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    title = ""
    try:
        title = (reader.metadata.title or "") if reader.metadata else ""
    except Exception:
        pass
    pages = []
    for i, page in enumerate(reader.pages[:MAX_PDF_PAGES], 1):
        try:
            pages.append(f"[page {i}]\n{page.extract_text() or ''}")
        except Exception:
            pages.append(f"[page {i}] (could not extract text)")
    text = "\n\n".join(pages)
    if len(reader.pages) > MAX_PDF_PAGES:
        text += f"\n\n[... {len(reader.pages) - MAX_PDF_PAGES} more pages not read ...]"
    return title, text, len(reader.pages)


# ---- bot checks and blocked sites ----------------------------------------------------------
# Titles that only bot-check / block pages have.
BLOCK_TITLES = re.compile(
    r"just a moment|attention required|access denied|are you a (robot|human)|verify(ing)? you are (a )?human|"
    r"security check|captcha|bot (check|detection)|request blocked|pardon our interruption|"
    r"confirm you are (a )?human|please verify|human verification", re.I)
# Phrases that give a block page away when the page is short or the status says so.
BLOCK_PHRASES = re.compile(
    r"confirm (that )?you are (a )?human|verify (that )?you are (a )?human|are you a robot|not a robot|"
    r"captcha|unusual traffic|automated (queries|requests|access)|enable javascript and cookies to continue|"
    r"checking your browser|access to this page has been denied|request (was )?blocked|bot protection", re.I)
BLOCK_STATUSES = {401, 403, 429, 503}


def detect_block(status: int, title: str, text: str) -> str | None:
    """Return why a fetched page looks like a CAPTCHA / bot wall, or None if it looks like real content."""
    title = (title or "").strip()
    if BLOCK_TITLES.search(title):
        return f'bot check page ("{title[:80]}")'
    sample = (text or "")[:4000]
    if BLOCK_PHRASES.search(sample) and (status in BLOCK_STATUSES or len((text or "").strip()) < 2500):
        return "bot check / CAPTCHA page"
    if status == 429:
        return "rate limited (HTTP 429)"
    return None


_BLOCKED: dict[str, set[str]] = {}


def host_of(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def mark_blocked(session_id: str, url: str) -> None:
    if len(_BLOCKED) > 500:
        _BLOCKED.clear()
    _BLOCKED.setdefault(session_id, set()).add(host_of(url))


def is_blocked(session_id: str, url: str) -> bool:
    return host_of(url) in _BLOCKED.get(session_id, set())


def blocked_message(url: str, reason: str) -> str:
    host = host_of(url)
    return (f"{host} did not return its content: {reason}. Don't retry {host}, don't open it in the browser, "
            "and never try to get past a CAPTCHA. Read another result from your search instead (official sites, "
            "reputable news, Wikipedia, or a public API / RSS feed), or search again with different words. "
            "This page is not a source.")


async def download(url: str, allow_private: bool) -> tuple[str, int, str, bytes]:
    """GET with every redirect hop checked against private hosts. Returns (final url, status, type, body)."""
    async with httpx.AsyncClient(timeout=30, headers={"User-Agent": UA}) as client:
        for _ in range(6):
            url = await asyncio.to_thread(check_url, url, allow_private)
            async with client.stream("GET", url) as r:
                if r.is_redirect and r.headers.get("location"):
                    url = urljoin(url, r.headers["location"])
                    continue
                body = bytearray()
                async for chunk in r.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > MAX_DOWNLOAD:
                        raise ValueError("file is larger than 20 MB")
                return str(r.url), r.status_code, r.headers.get("content-type", ""), bytes(body)
    raise ValueError("too many redirects")


def make_web_tools(searxng_url: str = "", allow_private: bool = False, brave_key: str = "",
                   tavily_key: str = "", exa_key: str = "") -> list[Tool]:
    backends = search_backends(searxng_url, brave_key, tavily_key, exa_key)

    async def web_search(ctx: ToolContext, query: str, max_results: int = 6) -> str | ToolOutput:
        results: list[dict] = []
        failures: list[str] = []
        for name, backend in backends:
            try:
                results = await backend(query)
            except (SearchError, httpx.HTTPError, ValueError) as exc:
                failures.append(f"{name}: {exc or type(exc).__name__}")
                continue
            if results:
                break
            failures.append(f"{name}: no results")
        results = [r for r in results if r.get("url")][: max(1, min(int(max_results), 10))]
        if not results:
            logger.warning("web_search found nothing for %r (%s)", query, "; ".join(failures))
            return ToolOutput(
                f"Web search returned no results ({'; '.join(failures)}). This is a search problem, not proof "
                "that the information doesn't exist. Try a shorter or different query once, then read likely "
                "sources directly with web_fetch: a Wikipedia article (https://en.wikipedia.org/wiki/Topic_name), "
                "an official site, or a news RSS feed. Don't tell the owner you found nothing until you have "
                "tried to read at least one or two pages.", is_error=True)
        for r in results:
            ctx.add_source("search", r["url"], r["title"])
        return "\n\n".join(f"{i}. {r['title']}" + (f" ({r['published']})" if r.get('published') else "") + f"\n{r['url']}\n{r['snippet']}" for i, r in enumerate(results, 1))

    async def web_fetch(ctx: ToolContext, url: str) -> str | ToolOutput:
        if is_blocked(ctx.session_id, url):
            return ToolOutput(blocked_message(url, "it blocked an earlier request in this chat"), is_error=True)
        final_url, status, ctype, body = await download(url, allow_private)
        is_pdf = "pdf" in ctype.lower() or body[:5] == b"%PDF-"
        if is_pdf:
            title, text, pages = await asyncio.to_thread(pdf_to_text, body)
            title = title or final_url.rsplit("/", 1)[-1]
            ctx.add_source("pdf", final_url, title)
            return f"PDF: {title}\nURL: {final_url}\nPages: {pages}\n\n{text}"
        raw = body.decode("utf-8", errors="replace")
        if "html" in ctype.lower() or "<html" in raw[:1000].lower():
            title, text = html_title(raw), html_to_text(raw)
        else:
            title, text = "", raw
        reason = detect_block(status, title, text)
        if reason:
            mark_blocked(ctx.session_id, url)
            mark_blocked(ctx.session_id, final_url)
            return ToolOutput(blocked_message(final_url, reason), is_error=True)
        if status >= 400:
            return ToolOutput(f"URL: {final_url}\nStatus: {status}: the page could not be read. Try another "
                              f"result instead.\n\n{text[:1000]}", is_error=True)
        if not text.strip():
            return ToolOutput(f"{final_url} returned no readable text (it may need JavaScript). Try another "
                              "result first; use the browser only if this exact page is essential.", is_error=True)
        ctx.add_source("web", final_url, title)
        return f"Title: {title}\nURL: {final_url}\nStatus: {status}\n\n{text}"

    return [
        Tool("web_search", "Search the web and get back a list of links (title, URL, snippet). The first step for "
             "any lookup: news, releases, prices, schedules, docs, or facts you are not sure of. Then read the "
             "best one to three results with web_fetch. Snippets alone are often not enough to answer.",
             schema({"query": {"type": "string"},
                     "max_results": {"type": "integer", "minimum": 1, "maximum": 10}}, ["query"]), web_search),
        Tool("web_fetch", "Read a web page, PDF, JSON API or RSS/Atom feed by URL with a plain HTTP request (fast, "
             "no JavaScript). Use it for all reading: links from web_search, links the owner sends, public APIs "
             "and feeds. If a site blocks it or shows a bot check, move on to another result; don't switch "
             "to the browser for that site.",
             schema({"url": {"type": "string"}}, ["url"]), web_fetch),
    ]
