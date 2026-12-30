"""Web search and page fetch without a browser (cheap and fast; the browser tools cover the rest)."""
from __future__ import annotations

import html
import ipaddress
import re
import socket
from urllib.parse import parse_qs, unquote, urlparse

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


def make_web_tools(searxng_url: str = "", allow_private: bool = False) -> list[Tool]:
    async def web_search(ctx: ToolContext, query: str) -> str:
        results = await (_search_searxng(searxng_url, query) if searxng_url else _search_duckduckgo(query))
        if not results:
            return "No results. Try different words, or open a site with browser_open."
        return "\n\n".join(f"{i}. {r['title']}\n{r['url']}\n{r['snippet']}" for i, r in enumerate(results, 1))

    async def fetch_url(ctx: ToolContext, url: str) -> str:
        url = check_url(url, allow_private)
        async with httpx.AsyncClient(timeout=20, headers={"User-Agent": UA}, follow_redirects=True) as client:
            r = await client.get(url)
        check_url(str(r.url), allow_private)  # the redirect target must be public too
        body = r.text
        text = html_to_text(body) if "html" in r.headers.get("content-type", "") or "<html" in body[:500].lower() else body
        return f"URL: {r.url}\nStatus: {r.status_code}\n\n{text}"

    return [
        Tool("web_search", "Search the web. Use for current events, prices, facts you are not sure of. "
             "Returns titles, URLs and snippets; open a result with fetch_url or browser_open.",
             schema({"query": {"type": "string"}}, ["query"]), web_search),
        Tool("fetch_url", "Download a web page as plain text (fast, no JavaScript). "
             "If the page needs JavaScript, logins or clicks, use the browser tools instead.",
             schema({"url": {"type": "string"}}, ["url"]), fetch_url),
    ]
