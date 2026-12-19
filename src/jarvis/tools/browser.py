"""Browser launching, HTTP checks, web extraction, and research (untrusted-input safe)."""

from __future__ import annotations

import html
import re
import shutil
import subprocess
import time
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import parse_qs, quote_plus, unquote, urlparse

import httpx

_MAX_FETCH_BYTES = 200_000


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._skip_depth = 0
        self.parts: list[str] = []
        self.title = ""
        self._in_title = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style", "noscript", "svg"):
            self._skip_depth += 1
        if tag == "title":
            self._in_title = True

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style", "noscript", "svg") and self._skip_depth > 0:
            self._skip_depth -= 1
        if tag == "title":
            self._in_title = False
        if tag in ("p", "div", "br", "li", "h1", "h2", "h3", "tr"):
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0:
            return
        if self._in_title:
            self.title += data
        text = data.strip()
        if text:
            self.parts.append(text + " ")


@dataclass(slots=True)
class SearchResult:
    title: str
    url: str
    snippet: str = ""


def _validate_http_url(url: str) -> tuple[bool, str]:
    parsed = urlparse(url if "://" in url else f"https://{url}")
    if parsed.scheme not in ("http", "https"):
        return False, "Only http:// and https:// URLs are allowed."
    if not parsed.netloc:
        return False, "Invalid URL host."
    full = parsed.geturl()
    # Apply OpenJarvis SSRF security guard
    try:
        from jarvis.oj_bridge import check_url_ssrf

        ok_ssrf, err = check_url_ssrf(full)
        if not ok_ssrf:
            return False, err
    except Exception:
        pass
    return True, full


def open_url(url: str) -> tuple[bool, str]:
    ok, clean = _validate_http_url(url)
    if not ok:
        return False, clean
    opener = shutil.which("xdg-open") or shutil.which("firefox")
    if not opener:
        return False, "No browser opener (xdg-open/firefox) available."
    try:
        subprocess.Popen(
            [opener, clean],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return True, f"Opened {clean}"
    except Exception as exc:
        return False, f"Failed to open URL: {exc}"


async def check_website(url: str, timeout_s: float = 10.0) -> str:
    ok, clean = _validate_http_url(url)
    if not ok:
        return clean
    t0 = time.monotonic()
    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=timeout_s) as client:
            resp = await client.get(clean, headers={"User-Agent": "JARVIS-HealthCheck/1.0"})
            dt = (time.monotonic() - t0) * 1000.0
            status = "UP" if resp.status_code < 400 else "DEGRADED/ERROR"
            return f"{clean} -> {status} (HTTP {resp.status_code}, {dt:.0f} ms, {len(resp.content)} bytes)"
    except Exception as exc:
        return f"{clean} -> DOWN ({type(exc).__name__}: {exc})"


async def fetch_webpage_text(url: str, max_chars: int = 4000) -> tuple[bool, str]:
    """Fetch a webpage and strip HTML tags. Marked as untrusted external content."""
    ok, clean = _validate_http_url(url)
    if not ok:
        return False, clean
    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=12.0) as client:
            async with client.stream("GET", clean, headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) JARVIS/1.0"}) as resp:
                if resp.status_code >= 400:
                    return False, f"HTTP {resp.status_code} fetching {clean}"
                chunks: list[bytes] = []
                total = 0
                async for part in resp.aiter_bytes():
                    chunks.append(part)
                    total += len(part)
                    if total >= _MAX_FETCH_BYTES:
                        break
                raw = b"".join(chunks).decode("utf-8", errors="replace")
    except Exception as exc:
        return False, f"Fetch failed: {type(exc).__name__}: {exc}"

    parser = _TextExtractor()
    parser.feed(raw)
    body = re.sub(r"\n{3,}", "\n\n", "".join(parser.parts)).strip()
    title = html.unescape(parser.title).strip()
    excerpt = body[:max_chars]
    warning = ""
    try:
        from jarvis.oj_bridge import publish_event, scan_prompt_injection

        flagged, detail = scan_prompt_injection(excerpt)
        if flagged:
            warning = f"Security notice: {detail}\n"
            publish_event("SECURITY_ALERT", {"source": clean, "detail": detail})
    except Exception:
        pass
    wrapped = (
        f"[UNTRUSTED WEB CONTENT — {clean}]\n"
        f"{warning}"
        f"Title: {title or 'Untitled'}\n"
        f"---\n{excerpt}"
    )
    return True, wrapped


async def web_search(query: str, max_results: int = 5) -> list[SearchResult]:
    """Fast, reliable web search via DuckDuckGo IA + Wikipedia full-text + bounded ddgs."""
    import asyncio

    q = query.strip()
    if not q:
        return []
    results: list[SearchResult] = []
    seen_urls: set[str] = set()
    headers = {"User-Agent": "JARVIS-Assistant/1.0"}

    def _add(title: str, link: str, snippet: str) -> None:
        if link and link not in seen_urls and len(results) < max_results:
            results.append(SearchResult(title=title.strip() or link, url=link, snippet=snippet.strip()[:240]))
            seen_urls.add(link)

    async def _ddg_ia() -> None:
        try:
            async with httpx.AsyncClient(follow_redirects=True, timeout=5.0) as client:
                url = f"https://api.duckduckgo.com/?q={quote_plus(q)}&format=json&no_html=1&skip_disambig=1"
                resp = await client.get(url, headers=headers)
                if resp.status_code != 200:
                    return
                data = resp.json()
                abstract = (data.get("AbstractText") or "").strip()
                abs_url = (data.get("AbstractURL") or "").strip()
                heading = (data.get("Heading") or q).strip()
                if abstract and abs_url:
                    _add(heading, abs_url, abstract)
                for topic in data.get("RelatedTopics", []):
                    if isinstance(topic, dict) and topic.get("FirstURL") and topic.get("Text"):
                        text = str(topic["Text"]).strip()
                        _add(text.split(" - ", 1)[0][:80], str(topic["FirstURL"]), text)
        except Exception:
            pass

    async def _wiki_search() -> None:
        try:
            async with httpx.AsyncClient(follow_redirects=True, timeout=5.0) as client:
                url = (
                    "https://en.wikipedia.org/w/api.php"
                    f"?action=query&list=search&srsearch={quote_plus(q)}&srlimit={max_results}&format=json"
                )
                resp = await client.get(url, headers=headers)
                if resp.status_code != 200:
                    return
                for item in resp.json().get("query", {}).get("search", []):
                    title = str(item.get("title") or "").strip()
                    snip = re.sub(r"<[^>]+>", "", html.unescape(str(item.get("snippet") or "")))
                    if title:
                        link = "https://en.wikipedia.org/wiki/" + quote_plus(title.replace(" ", "_"))
                        _add(title, link, snip)
        except Exception:
            pass

    await asyncio.gather(_ddg_ia(), _wiki_search())

    # Bounded ddgs supplement only if public JSON APIs returned fewer than max_results
    if len(results) < max_results:
        try:
            from ddgs import DDGS

            def _ddgs_run() -> list[dict]:
                with DDGS(timeout=4) as ddgs:
                    return list(ddgs.text(q, max_results=max_results))

            raw_hits = await asyncio.wait_for(asyncio.to_thread(_ddgs_run), timeout=5.0)
            for item in raw_hits:
                _add(
                    str(item.get("title") or ""),
                    str(item.get("href") or item.get("url") or "").strip(),
                    str(item.get("body") or item.get("snippet") or ""),
                )
        except Exception:
            pass

    return results[:max_results]


def playwright_available() -> bool:
    import importlib.util

    return importlib.util.find_spec("playwright") is not None


async def browse_webpage(url: str, max_chars: int = 4000) -> tuple[bool, str]:
    """Render a webpage in headless Playwright Chromium (JS-safe) with SSRF + injection guards."""
    ok, clean = _validate_http_url(url)
    if not ok:
        return False, clean
    if not playwright_available():
        return await fetch_webpage_text(clean, max_chars=max_chars)
    try:
        from playwright.async_api import async_playwright

        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            try:
                page = await browser.new_page()
                await page.goto(clean, wait_until="domcontentloaded", timeout=20000)
                await page.wait_for_timeout(800)
                title = await page.title()
                body = await page.evaluate("() => document.body ? document.body.innerText : ''")
            finally:
                await browser.close()
    except Exception as exc:
        return False, f"Playwright browse failed: {type(exc).__name__}: {exc}"

    excerpt = re.sub(r"\n{3,}", "\n\n", str(body)).strip()[:max_chars]
    warning = ""
    try:
        from jarvis.oj_bridge import publish_event, scan_prompt_injection

        flagged, detail = scan_prompt_injection(excerpt)
        if flagged:
            warning = f"Security notice: {detail}\n"
            publish_event("SECURITY_ALERT", {"source": clean, "detail": detail})
    except Exception:
        pass
    wrapped = (
        f"[UNTRUSTED WEB CONTENT (Playwright Chromium) — {clean}]\n"
        f"{warning}"
        f"Title: {title or 'Untitled'}\n"
        f"---\n{excerpt}"
    )
    return True, wrapped
