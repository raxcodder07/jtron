"""JARVIS's own dedicated persistent Playwright Chromium browser (Pilot-style web control)."""

from __future__ import annotations

import asyncio
import os
import re
import time
from pathlib import Path
from typing import Any

import httpx

from jarvis.config import DATA_DIR, ensure_dirs
from jarvis.tools.browser import _validate_http_url

BROWSER_PROFILE_DIR = DATA_DIR / "browser_profile"
BROWSER_DOWNLOADS_DIR = Path.home() / "Downloads" / "jarvis"
BROWSER_SCREENSHOTS_DIR = DATA_DIR / "browser_screenshots"

_SENSITIVE_FIELD_RE = re.compile(r"(password|passwd|cvv|cvc|card.?number|credit.?card|ssn|pin|otp|token)", re.IGNORECASE)


class JarvisBrowser:
    """Dedicated persistent Chromium session separate from the user's personal browser."""

    def __init__(self) -> None:
        self._pw: Any = None
        self._context: Any = None
        self._page: Any = None
        self._headless: bool = True
        self._lock = asyncio.Lock()

    @property
    def is_open(self) -> bool:
        return self._page is not None and not self._page.is_closed()

    async def _ensure_page(self, *, headless: bool = True) -> Any:
        if self._context is not None and self._headless != headless:
            await self.close()
        if self.is_open:
            return self._page
        ensure_dirs()
        BROWSER_PROFILE_DIR.mkdir(parents=True, exist_ok=True)
        BROWSER_DOWNLOADS_DIR.mkdir(parents=True, exist_ok=True)
        BROWSER_SCREENSHOTS_DIR.mkdir(parents=True, exist_ok=True)

        from playwright.async_api import async_playwright

        self._pw = await async_playwright().start()
        self._headless = headless
        launch_args = ["--no-first-run", "--disable-blink-features=AutomationControlled"]
        self._context = await self._pw.chromium.launch_persistent_context(
            user_data_dir=str(BROWSER_PROFILE_DIR),
            headless=headless,
            accept_downloads=True,
            downloads_path=str(BROWSER_DOWNLOADS_DIR),
            args=launch_args,
            viewport={"width": 1280, "height": 800},
        )
        pages = self._context.pages
        self._page = pages[0] if pages else await self._context.new_page()
        return self._page

    async def open(self, url: str, *, headless: bool = True) -> tuple[bool, str]:
        ok, clean = _validate_http_url(url)
        if not ok:
            return False, clean
        async with self._lock:
            try:
                page = await self._ensure_page(headless=headless)
                await page.goto(clean, wait_until="domcontentloaded", timeout=25000)
                await page.wait_for_timeout(600)
                title = await page.title()
                mode = "headless" if headless else "visible window"
                return True, f"JARVIS Browser ({mode}) opened: {title or 'Untitled'}\nURL: {page.url}"
            except Exception as exc:
                return False, f"Browser open error: {type(exc).__name__}: {exc}"

    async def read(self, max_chars: int = 3500) -> tuple[bool, str]:
        if not self.is_open:
            return False, "JARVIS Browser is not open. Use /browser open <url>"
        async with self._lock:
            try:
                title = await self._page.title()
                url = self._page.url
                body = await self._page.evaluate("() => document.body ? document.body.innerText : ''")
                excerpt = re.sub(r"\n{3,}", "\n\n", str(body)).strip()[:max_chars]
                warning = ""
                try:
                    from jarvis.oj_bridge import publish_event, scan_prompt_injection

                    flagged, detail = scan_prompt_injection(excerpt)
                    if flagged:
                        warning = f"Security notice: {detail}\n"
                        publish_event("SECURITY_ALERT", {"source": url, "detail": detail})
                except Exception:
                    pass
                return (
                    True,
                    f"[UNTRUSTED WEB CONTENT (JARVIS Browser) — {url}]\n{warning}Title: {title}\n---\n{excerpt}",
                )
            except Exception as exc:
                return False, f"Browser read error: {exc}"

    async def list_elements(self, limit: int = 25) -> tuple[bool, str]:
        """Pilot-style element discovery: list clickable links, buttons, and inputs by name."""
        if not self.is_open:
            return False, "JARVIS Browser is not open. Use /browser open <url>"
        async with self._lock:
            try:
                items = await self._page.evaluate(
                    """(maxN) => {
                        const out = [];
                        const els = document.querySelectorAll('a, button, input, [role="button"]');
                        for (const el of els) {
                            const rect = el.getBoundingClientRect();
                            if (rect.width === 0 || rect.height === 0) continue;
                            const tag = el.tagName.toLowerCase();
                            const label = (el.innerText || el.getAttribute('aria-label') || el.getAttribute('placeholder') || el.getAttribute('name') || '').trim().replace(/\\s+/g, ' ').slice(0, 60);
                            if (!label && tag !== 'input') continue;
                            const href = tag === 'a' ? (el.getAttribute('href') || '').slice(0, 80) : '';
                            const type = tag === 'input' ? (el.getAttribute('type') || 'text') : '';
                            out.push({tag, label, href, type});
                            if (out.length >= maxN) break;
                        }
                        return out;
                    }""",
                    limit,
                )
                if not items:
                    return True, "No visible interactive elements found."
                lines = [f"Interactive elements on {self._page.url}:"]
                for i, it in enumerate(items, 1):
                    extra = f" ({it['type']})" if it["type"] else (f" -> {it['href']}" if it["href"] else "")
                    lines.append(f"  {i:>2}. [{it['tag']}] {it['label']}{extra}")
                return True, "\n".join(lines)
            except Exception as exc:
                return False, f"Element inspection error: {exc}"

    async def click(self, target: str) -> tuple[bool, str]:
        """Click an element by visible text or CSS selector."""
        if not self.is_open:
            return False, "JARVIS Browser is not open. Use /browser open <url>"
        clean = target.strip()
        if not clean:
            return False, "Provide text or a CSS selector to click."
        async with self._lock:
            try:
                loc = self._page.get_by_text(clean, exact=False).first
                if await loc.count() == 0:
                    loc = self._page.locator(clean).first
                await loc.click(timeout=8000)
                await self._page.wait_for_timeout(600)
                return True, f"Clicked '{clean}'. Now on: {self._page.url}"
            except Exception as exc:
                return False, f"Click failed for '{clean}': {exc}"

    async def type_text(self, selector: str, text: str) -> tuple[bool, str]:
        """Fill an input field (refuses password/card/OTP fields like OpenUltron)."""
        if not self.is_open:
            return False, "JARVIS Browser is not open. Use /browser open <url>"
        if _SENSITIVE_FIELD_RE.search(selector):
            return False, "Refused by security policy: JARVIS never types into password, card, or OTP fields."
        async with self._lock:
            try:
                loc = self._page.locator(selector).first
                if await loc.count() == 0:
                    loc = self._page.get_by_placeholder(selector, exact=False).first
                input_type = (await loc.get_attribute("type") or "").lower()
                name_attr = (await loc.get_attribute("name") or "") + " " + (await loc.get_attribute("aria-label") or "")
                if input_type == "password" or _SENSITIVE_FIELD_RE.search(name_attr):
                    return False, "Refused by security policy: target appears to be a sensitive password/card field."
                await loc.fill(text, timeout=8000)
                return True, f"Filled '{selector}'."
            except Exception as exc:
                return False, f"Type failed for '{selector}': {exc}"

    async def screenshot(self) -> tuple[bool, str]:
        if not self.is_open:
            return False, "JARVIS Browser is not open. Use /browser open <url>"
        async with self._lock:
            try:
                BROWSER_SCREENSHOTS_DIR.mkdir(parents=True, exist_ok=True)
                out = BROWSER_SCREENSHOTS_DIR / f"shot_{int(time.time())}.png"
                await self._page.screenshot(path=str(out), full_page=False)
                return True, f"Saved screenshot to {out}"
            except Exception as exc:
                return False, f"Screenshot failed: {exc}"

    async def back(self) -> tuple[bool, str]:
        if not self.is_open:
            return False, "JARVIS Browser is not open."
        async with self._lock:
            try:
                await self._page.go_back(timeout=10000)
                return True, f"Went back to: {self._page.url}"
            except Exception as exc:
                return False, f"Back navigation failed: {exc}"

    async def download_file(self, url: str) -> tuple[bool, str]:
        """Download a file into JARVIS's isolated ~/Downloads/jarvis folder (SSRF-checked)."""
        ok, clean = _validate_http_url(url)
        if not ok:
            return False, clean
        BROWSER_DOWNLOADS_DIR.mkdir(parents=True, exist_ok=True)
        fname = os.path.basename(clean.split("?", 1)[0]) or f"download_{int(time.time())}"
        fname = re.sub(r"[^A-Za-z0-9._-]", "_", fname)[:120]
        dest = BROWSER_DOWNLOADS_DIR / fname
        try:
            async with httpx.AsyncClient(follow_redirects=True, timeout=60.0) as client:
                async with client.stream("GET", clean, headers={"User-Agent": "JARVIS-Downloader/1.0"}) as resp:
                    if resp.status_code >= 400:
                        return False, f"Download HTTP {resp.status_code}"
                    total = 0
                    with dest.open("wb") as fh:
                        async for chunk in resp.aiter_bytes():
                            total += len(chunk)
                            if total > 500 * 1024 * 1024:
                                fh.close()
                                dest.unlink(missing_ok=True)
                                return False, "Download exceeded 500 MB safety cap."
                            fh.write(chunk)
            return True, f"Downloaded {total / 1024:.1f} KiB to {dest}"
        except Exception as exc:
            dest.unlink(missing_ok=True)
            return False, f"Download failed: {exc}"

    async def close(self) -> None:
        try:
            if self._context is not None:
                await self._context.close()
        except Exception:
            pass
        try:
            if self._pw is not None:
                await self._pw.stop()
        except Exception:
            pass
        self._page = None
        self._context = None
        self._pw = None
