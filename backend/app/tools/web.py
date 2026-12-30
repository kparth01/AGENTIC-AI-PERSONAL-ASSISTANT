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

from .registry import Tool, ToolContext, schema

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


async def _search_searxng(url: str, query: str) -> list[dict]:
    async with httpx.AsyncClient(timeout=15) as client:
        r = await client.get(url, params={"q": query, "format": "json", "language": "en"})
        r.raise_for_status()
        return [{"title": x.get("title", ""), "url": x.get("url", ""), "snippet": x.get("content", "")}
                for x in r.json().get("results", [])[:8]]


async def _search_duckduckgo(query: str) -> list[dict]:
    async with httpx.AsyncClient(timeout=15, headers={"User-Agent": UA}, follow_redirects=True) as client:
        r = await client.post("https://html.duckduckgo.com/html/", data={"q": query})
        r.raise_for_status()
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
    return results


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


def make_web_tools(searxng_url: str = "", allow_private: bool = False) -> list[Tool]:
    async def web_search(ctx: ToolContext, query: str, max_results: int = 6) -> str:
        results = await (_search_searxng(searxng_url, query) if searxng_url else _search_duckduckgo(query))
        results = results[: max(1, min(int(max_results), 10))]
        if not results:
            return "No results. Try different words, or open a site with browser_open."
        for r in results:
            ctx.add_source("search", r["url"], r["title"])
        return "\n\n".join(f"{i}. {r['title']}\n{r['url']}\n{r['snippet']}" for i, r in enumerate(results, 1))

    async def web_fetch(ctx: ToolContext, url: str) -> str:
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
        if status >= 400:
            return f"URL: {final_url}\nStatus: {status} (the page could not be read)\n\n{text[:2000]}"
        ctx.add_source("web", final_url, title)
        return f"Title: {title}\nURL: {final_url}\nStatus: {status}\n\n{text}"

    return [
        Tool("web_search", "Search the web and get back a list of links (title, URL, snippet). Use it to find "
             "pages for current events, prices, docs, or facts you are not sure of; then read the best "
             "results with web_fetch. Snippets alone are often not enough to answer.",
             schema({"query": {"type": "string"},
                     "max_results": {"type": "integer", "minimum": 1, "maximum": 10}}, ["query"]), web_search),
        Tool("web_fetch", "Get the full text of a web page or a PDF from its URL (fast, no JavaScript). "
             "Use it on links from web_search or that the owner sends. For pages that need JavaScript, "
             "logins or clicks, use the browser tools instead.",
             schema({"url": {"type": "string"}}, ["url"]), web_fetch),
    ]
