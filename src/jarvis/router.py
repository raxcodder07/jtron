"""Performance-first 4-layer intelligent request router (Part 2 & Part 3).

Layers:
  1. INSTANT  — Deterministic local Linux execution (<5 ms, zero LLM).
  2. LOCAL    — Lightweight Ollama model (qwen3.5:0.8b) for simple/offline chat.
  3. CLOUD    — NVIDIA NIM / fallback for reasoning, coding, analysis.
  4. AGENT    — Autonomous multi-step agents (coding, research, browser, AT-SPI2 Pilot).
  5. CLARIFY  — Ambiguous destructive/underspecified request asks user before acting.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import time
import webbrowser
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any

from jarvis.safety import PermissionCheck, PermissionLevel, evaluate_permission, redact
from jarvis.tools.desktop import (
    clipboard_copy,
    clipboard_paste,
    get_time_date,
    lock_screen,
    media_control,
    safe_calculate,
    volume_control,
)
from jarvis.tools.productivity import ProductivityStore
from jarvis.tools.reminders import ReminderStore, parse_reminder_text
from jarvis.tools.system import get_system_snapshot

APP_ALIASES: dict[str, list[str]] = {
    "brave": ["brave-browser", "brave"],
    "brave browser": ["brave-browser", "brave"],
    "firefox": ["firefox"],
    "browser": ["brave-browser", "firefox", "chromium"],
    "chromium": ["chromium", "chromium-browser"],
    "chrome": ["google-chrome", "chromium"],
    "google chrome": ["google-chrome", "chromium"],
    "vs code": ["code"],
    "vscode": ["code"],
    "code": ["code"],
    "files": ["nautilus", "thunar", "dolphin", "explorer"],
    "file manager": ["nautilus", "thunar", "dolphin", "explorer"],
    "explorer": ["explorer"],
    "nautilus": ["nautilus"],
    "terminal": ["ptyxis", "gnome-terminal", "x-terminal-emulator", "wt", "cmd"],
    "cmd": ["cmd"],
    "powershell": ["pwsh", "powershell"],
    "edge": ["msedge"],
    "microsoft edge": ["msedge"],
    "notepad": ["notepad"],
    "calculator": ["gnome-calculator", "qalculate-gtk", "calc"],
    "calc": ["gnome-calculator", "qalculate-gtk", "calc"],
    "settings": ["gnome-control-center"],
    "text editor": ["gnome-text-editor", "gedit"],
    "editor": ["gnome-text-editor", "gedit", "code"],
    "system monitor": ["gnome-system-monitor"],
    "vlc": ["vlc"],
    "spotify": ["spotify"],
    "telegram": ["telegram-desktop", "telegram"],
    "discord": ["discord"],
    "libreoffice": ["libreoffice"],
    "gimp": ["gimp"],
    "obs": ["obs", "obs-studio"],
}

SITE_ALIASES: dict[str, str] = {
    "youtube": "https://www.youtube.com",
    "google": "https://www.google.com",
    "github": "https://github.com",
    "gmail": "https://mail.google.com",
    "chatgpt": "https://chatgpt.com",
    "reddit": "https://www.reddit.com",
    "wikipedia": "https://en.wikipedia.org",
    "twitter": "https://x.com",
    "x": "https://x.com",
    "linkedin": "https://www.linkedin.com",
    "whatsapp": "https://web.whatsapp.com",
    "stackoverflow": "https://stackoverflow.com",
    "stack overflow": "https://stackoverflow.com",
}

_AMBIGUOUS_DESTRUCTIVE_RE = re.compile(
    r"^\s*(delete|remove|erase|wipe|destroy|kill|close|reset|clean)\s*(it|this|that|them|everything|all|the file|the folder)?\s*[.!?]?\s*$",
    re.IGNORECASE,
)
_EXPLICIT_DESTRUCTIVE_RE = re.compile(
    r"(?i)\b(delete|remove|rm\s+-|wipe|format|shutdown|reboot|poweroff|sudo\s+|uninstall|purge)\b"
)
_AGENT_RE = re.compile(
    r"(?i)\b(build|create\s+(?:a\s+)?(?:website|portfolio|project|app|script)|refactor|debug|"
    r"research|search\s+the\s+web|compare\s+sources|browse|pilot\s+mode|organize\s+(?:my\s+)?folders?|"
    r"analyze\s+(?:my\s+)?(?:project|codebase|repo)|fix\s+(?:its\s+|the\s+)?bugs?|find\s+all\s+\w+\s+files)\b"
)
_CODING_RE = re.compile(
    r"(?i)\b(code|python|javascript|typescript|rust|bash|sql|html|css|react|api|pytest|git|traceback|function|class|regex)\b"
)
_CLOUD_REASONING_RE = re.compile(
    r"(?i)\b(explain|compare|analyze|summarize|plan|architect|design|strategy|write\s+(?:an?\s+)?essay|translate|why\s+does|how\s+does)\b"
)
_MATH_RE = re.compile(
    r"(?i)^(?:what\s+is\s+|calculate\s+|compute\s+|eval\s+)?([0-9]+(?:\.[0-9]+)?\s*(?:[+\-*/×÷^]|plus|minus|times|multiplied\s+by|divided\s+by)\s*[0-9().\s+\-*/×÷^]+)\??$"
)


class RouteLayer(str, Enum):
    INSTANT = "INSTANT"
    LOCAL = "LOCAL"
    CLOUD = "CLOUD"
    AGENT = "AGENT"
    CLARIFY = "CLARIFY"


@dataclass(slots=True)
class RouteDecision:
    layer: RouteLayer
    intent: str
    confidence: float
    permission: PermissionCheck
    entities: dict[str, Any]
    reason: str
    instant_response: str | None = None
    latency_ms: float = 0.0


def _normalize_math(expr: str) -> str:
    s = expr.lower()
    s = re.sub(r"\bmultiplied\s+by\b|\btimes\b", "*", s)
    s = re.sub(r"\bdivided\s+by\b", "/", s)
    s = re.sub(r"\bplus\b", "+", s)
    s = re.sub(r"\bminus\b", "-", s)
    return s.strip()


def _launch_app(name: str) -> tuple[bool, str]:
    key = name.strip().lower()
    # Strip trailing filler words like "browser", "app", "application"
    short = re.sub(r"\s+(?:browser|app|application|program)$", "", key).strip()
    if key in SITE_ALIASES:
        webbrowser.open(SITE_ALIASES[key])
        return True, f"Opened {key.title()} ({SITE_ALIASES[key]})."
    if short in SITE_ALIASES:
        webbrowser.open(SITE_ALIASES[short])
        return True, f"Opened {short.title()} ({SITE_ALIASES[short]})."

    candidates = list(APP_ALIASES.get(key, []))
    if short and short in APP_ALIASES:
        candidates.extend(APP_ALIASES[short])
    if short:
        candidates.extend([short, f"{short}-browser", short.replace(" ", "-")])
    candidates.extend([key.replace(" ", "-"), f"{key.replace(' ', '-')}-browser"])

    seen: set[str] = set()
    for binary in candidates:
        if not binary or binary in seen:
            continue
        seen.add(binary)
        exe = shutil.which(binary)
        if exe:
            try:
                subprocess.Popen(
                    [exe],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
                return True, f"Opened {name.title()} ({exe})."
            except OSError as exc:
                return False, f"Failed to open {name}: {exc}"

    # On Windows, fall back to shell `start` / os.startfile for registered apps
    import sys

    if sys.platform == "win32":
        try:
            subprocess.Popen(["cmd", "/c", "start", "", short or key], shell=False)
            return True, f"Opened {name.title()} (Windows)."
        except OSError as exc:
            return False, f"Failed to open {name}: {exc}"

    # Fallback: search Ubuntu .desktop launchers and launch via gtk-launch
    if shutil.which("gtk-launch"):
        desktop_dirs = (
            Path("/usr/share/applications"),
            Path.home() / ".local/share/applications",
            Path("/var/lib/snapd/desktop/applications"),
        )
        token = (short or key).replace(" ", "")
        for d in desktop_dirs:
            if not d.is_dir():
                continue
            for entry in d.glob("*.desktop"):
                if token in entry.stem.lower():
                    try:
                        subprocess.Popen(
                            ["gtk-launch", entry.stem],
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                            start_new_session=True,
                        )
                        return True, f"Opened {name.title()} via launcher ({entry.stem})."
                    except OSError:
                        pass
    return False, f"Application '{name}' was not found on this system."


def _app_exists_locally(name: str) -> bool:
    key = name.strip().lower()
    short = re.sub(r"\s+(?:browser|app|application|program)$", "", key).strip()
    if key in APP_ALIASES or short in APP_ALIASES or key in SITE_ALIASES or short in SITE_ALIASES:
        return True
    for cand in (short, f"{short}-browser", key.replace(" ", "-")):
        if cand and shutil.which(cand):
            return True
    return False


def route_request(
    text: str,
    *,
    execute_instant: bool = False,
    reminders: ReminderStore | None = None,
    productivity: ProductivityStore | None = None,
) -> RouteDecision:
    """Classify and optionally execute Layer 1 deterministic commands with zero LLM calls."""
    t0 = time.perf_counter()
    raw = text.strip()
    low = raw.lower().rstrip(".!?")

    def _done(
        layer: RouteLayer,
        intent: str,
        conf: float,
        reason: str,
        entities: dict[str, Any] | None = None,
        instant_response: str | None = None,
        perm: PermissionCheck | None = None,
    ) -> RouteDecision:
        p = perm or evaluate_permission(intent, raw)
        return RouteDecision(
            layer=layer,
            intent=intent,
            confidence=conf,
            permission=p,
            entities=entities or {},
            reason=reason,
            instant_response=instant_response,
            latency_ms=round((time.perf_counter() - t0) * 1000, 2),
        )

    if not raw:
        return _done(RouteLayer.CLARIFY, "empty", 1.0, "Empty instruction.", instant_response="Please tell me what you'd like to do.")

    # Safety: ambiguous destructive instructions MUST clarify instead of guessing
    if _AMBIGUOUS_DESTRUCTIVE_RE.match(raw):
        return _done(
            RouteLayer.CLARIFY,
            "ambiguous_destructive",
            0.95,
            "Destructive instruction lacks a specific target.",
            instant_response="Which exact file, folder, or process do you want me to act on? I won't guess destructive actions.",
            perm=PermissionCheck(PermissionLevel.SENSITIVE, "Ambiguous destructive target", True),
        )

    # Explicit high-risk operations require approval
    if _EXPLICIT_DESTRUCTIVE_RE.search(raw):
        perm = PermissionCheck(PermissionLevel.SENSITIVE, "Sensitive/destructive action requires approval.", True)
        return _done(
            RouteLayer.AGENT if _AGENT_RE.search(raw) else RouteLayer.CLARIFY,
            "approval_required",
            0.92,
            "Sensitive operation detected; explicit user approval required.",
            instant_response=f"[APPROVAL REQUIRED] Action: {raw}\nPlease approve or deny before I execute this.",
            perm=perm,
        )

    # --- LAYER 1: INSTANT LOCAL DETERMINISTIC ---
    # Time / Date
    if re.match(r"^(what(?:'s| is)?\s+the\s+time|current\s+time|time\s+now|what\s+time\s+is\s+it|date\s+today|what(?:'s| is)?\s+today'?s?\s+date)$", low):
        resp = get_time_date() if execute_instant else None
        return _done(RouteLayer.INSTANT, "time_date", 0.99, "Direct local clock lookup.", instant_response=resp)

    # Math
    mm = _MATH_RE.match(raw)
    if mm:
        expr = _normalize_math(mm.group(1))
        ok, res = safe_calculate(expr)
        if ok:
            return _done(RouteLayer.INSTANT, "calculate", 0.98, "AST-safe local calculation.", {"expr": expr}, res if execute_instant else None)

    # System metrics (RAM / CPU / Disk / Uptime)
    if re.search(r"\b(ram|memory\s+usage|available\s+ram|cpu\s+usage|disk\s+space|battery|system\s+status|system\s+info|check\s+my\s+(?:ram|cpu|disk))\b", low) and "memory " not in low[:8]:
        resp = None
        if execute_instant:
            import psutil

            s = get_system_snapshot(check_network=False)
            batt = psutil.sensors_battery()
            bat = f" | Battery {batt.percent:.0f}%" if batt is not None else ""
            resp = (
                f"CPU: {s.cpu_percent:.0f}% | RAM: {s.ram_used_gb:.2f}/{s.ram_total_gb:.2f} GiB "
                f"({s.ram_percent:.0f}% used, {max(0.0, s.ram_total_gb - s.ram_used_gb):.2f} GiB free) | "
                f"Disk: {s.disk_used_gb:.1f}/{s.disk_total_gb:.1f} GiB ({s.disk_percent:.0f}%){bat}"
            )
        return _done(RouteLayer.INSTANT, "system_status", 0.96, "Direct psutil system telemetry.", instant_response=resp)

    # Volume controls
    m_vol = re.match(r"^(?:set\s+)?volume\s+(?:to\s+)?(\d{1,3})%?$", low)
    if m_vol:
        pct = max(0, min(100, int(m_vol.group(1))))
        resp = volume_control("set", pct)[1] if execute_instant else None
        return _done(RouteLayer.INSTANT, "volume_set", 0.97, "Direct PipeWire wpctl control.", {"percent": pct}, resp)
    if re.match(r"^(increase|raise|turn up|volume up)\b.*\b(volume|audio|sound)?$|^volume up$", low):
        return _done(RouteLayer.INSTANT, "volume_up", 0.95, "Direct PipeWire wpctl control.", instant_response=volume_control("up")[1] if execute_instant else None)
    if re.match(r"^(decrease|lower|turn down|volume down)\b.*\b(volume|audio|sound)?$|^volume down$", low):
        return _done(RouteLayer.INSTANT, "volume_down", 0.95, "Direct PipeWire wpctl control.", instant_response=volume_control("down")[1] if execute_instant else None)
    if re.match(r"^(mute|mute audio|silence)$", low):
        return _done(RouteLayer.INSTANT, "volume_mute", 0.97, "Direct PipeWire wpctl mute.", instant_response=volume_control("mute")[1] if execute_instant else None)
    if re.match(r"^(unmute|unmute audio)$", low):
        return _done(RouteLayer.INSTANT, "volume_unmute", 0.97, "Direct PipeWire wpctl unmute.", instant_response=volume_control("unmute")[1] if execute_instant else None)

    # Media controls
    if re.match(r"^(play|pause|play/pause|resume)(\s+music|\s+media)?$", low):
        return _done(RouteLayer.INSTANT, "media_toggle", 0.90, "Direct MPRIS media control.", instant_response=media_control("toggle")[1] if execute_instant else None)
    if re.match(r"^(next\s+track|next\s+song|skip)$", low):
        return _done(RouteLayer.INSTANT, "media_next", 0.92, "Direct MPRIS media control.", instant_response=media_control("next")[1] if execute_instant else None)

    # Lock screen
    if re.match(r"^(lock|lock\s+screen|lock\s+the\s+screen|lock\s+my\s+pc)$", low):
        return _done(RouteLayer.INSTANT, "lock_screen", 0.97, "Direct loginctl lock-session.", instant_response=lock_screen()[1] if execute_instant else None)

    # Clipboard (Wayland wl-copy / wl-paste, secret-redacted on read)
    m_copy = re.match(r"^copy\s+(.+)$", raw, re.IGNORECASE)
    if m_copy:
        payload = m_copy.group(1).strip()
        resp = clipboard_copy(payload)[1] if execute_instant else None
        return _done(RouteLayer.INSTANT, "clipboard_copy", 0.94, "Direct Wayland clipboard copy.", {"chars": len(payload)}, resp)
    if re.match(r"^(?:paste|show\s+clipboard|read\s+clipboard|what(?:'s| is)\s+in\s+my\s+clipboard)$", low):
        resp = None
        if execute_instant:
            ok_c, val = clipboard_paste()
            resp = f"Clipboard: {redact(val)[:500]}" if ok_c else val
        return _done(RouteLayer.INSTANT, "clipboard_paste", 0.95, "Direct Wayland clipboard read (redacted).", instant_response=resp)

    # Open website URL
    m_url = re.match(r"^(?:open|go to|visit)\s+(https?://\S+)$", raw, re.IGNORECASE)
    if m_url:
        url = m_url.group(1)
        resp = None
        if execute_instant:
            webbrowser.open(url)
            resp = f"Opened {url} in default browser."
        return _done(RouteLayer.INSTANT, "open_url", 0.96, "Direct browser URL open.", {"url": url}, resp)

    # Open known app, installed binary, .desktop launcher, or popular site
    m_open = re.match(r"^(?:(?:can|could|would)\s+you\s+|please\s+)?(?:open|launch|start)\s+(?:the\s+|my\s+)?([a-zA-Z0-9 ._-]{2,36})$", low)
    if m_open:
        app_name = m_open.group(1).strip()
        if not re.search(r"\b(file|folder|project|server|website\s+for|dev\s+server)\b", app_name) and _app_exists_locally(app_name):
            resp = _launch_app(app_name)[1] if execute_instant else None
            return _done(RouteLayer.INSTANT, "open_app", 0.96, "Direct Linux app/site launcher.", {"app": app_name}, resp)

    # List directory / find files (zero LLM!)
    m_find = re.match(r"^(?:find|search\s+for|list)\s+(?:all\s+)?(\*?\.[a-z0-9]{1,8}|pdf|pdfs|python|images?|videos?|documents?)\s*(?:files?)?(?:\s+in\s+([a-zA-Z0-9_./~-]+))?$", low)
    if m_find:
        ext_tok = m_find.group(1).lstrip("*.")
        ext_map = {"pdf": ".pdf", "pdfs": ".pdf", "python": ".py", "image": ".png", "images": ".png", "video": ".mp4", "videos": ".mp4"}
        ext = ext_map.get(ext_tok, f".{ext_tok}")
        folder_raw = m_find.group(2) or "Downloads"
        folder = Path.home() / folder_raw.capitalize() if folder_raw.lower() in ("downloads", "documents", "desktop", "pictures", "videos", "music") else Path(folder_raw).expanduser()
        resp = None
        if execute_instant:
            from jarvis.tools.files import search_files

            matches = search_files(str(folder), f"*{ext}")
            if not matches:
                resp = f"No {ext} files found in {folder}."
            else:
                preview = "\n".join(f"  • {p}" for p in matches[:20])
                resp = f"Found {len(matches)} {ext} file(s) in {folder}:\n{preview}"
        return _done(RouteLayer.INSTANT, "search_files", 0.94, "Direct filesystem search.", {"ext": ext, "folder": str(folder)}, resp)

    # Weather (instant wttr.in)
    if re.search(r"\b(?:what(?:'s| is)\s+the\s+)?weather(?:\s+(?:in|at|for)\s+([a-zA-Z ]{2,30}))?\b", low):
        m_w = re.search(r"\bweather(?:\s+(?:in|at|for)\s+([a-zA-Z ]{2,30}))?\b", low)
        city = (m_w.group(1) or "").strip() if m_w else ""
        resp = None
        if execute_instant:
            import asyncio
            from jarvis.tools.briefing import get_weather

            resp = asyncio.run(get_weather(city))
        return _done(RouteLayer.INSTANT, "weather", 0.93, "Direct local weather lookup.", {"city": city}, resp)

    # Quick web search (DDG IA + Wikipedia concurrent, zero LLM!)
    m_search = re.match(r"^(?:search|google|look\s+up|web\s+search)\s+(?:for\s+)?(.+)$", raw, re.IGNORECASE)
    if m_search and not re.search(r"\b(files?|folder|downloads|documents)\b", low):
        q = m_search.group(1).strip()
        resp = None
        if execute_instant:
            import asyncio
            from jarvis.tools.browser import web_search

            hits = asyncio.run(web_search(q, max_results=5))
            if not hits:
                resp = f"No search results found for '{q}'."
            else:
                resp = f"Web results for '{q}':\n" + "\n".join(f"  • {h.title} — {h.url}\n    {h.snippet[:140]}" for h in hits)
        return _done(RouteLayer.INSTANT, "web_search", 0.93, "Direct concurrent web search (DDG + Wikipedia).", {"query": q}, resp)

    # Create directory
    m_dir = re.match(r"^(?:create|make)\s+(?:a\s+)?(?:folder|directory|dir)\s+(?:called|named)?\s*([a-zA-Z0-9_./~-]+)$", raw, re.IGNORECASE)
    if m_dir:
        folder = m_dir.group(1).strip()
        resp = None
        if execute_instant:
            target = Path(folder).expanduser()
            if not target.is_absolute():
                target = Path.cwd() / target
            target.mkdir(parents=True, exist_ok=True)
            resp = f"Created directory: {target}"
        return _done(
            RouteLayer.INSTANT,
            "mkdir",
            0.94,
            "Direct filesystem directory creation.",
            {"path": folder},
            resp,
            perm=PermissionCheck(PermissionLevel.CONTROLLED, "Create directory", False),
        )

    # Reminders
    m_rem = re.match(r"^(?:remind\s+me\s+to\s+|set\s+(?:a\s+)?reminder\s+(?:to\s+)?)(.+)$", raw, re.IGNORECASE)
    if m_rem:
        parsed = parse_reminder_text(m_rem.group(1))
        if parsed and execute_instant:
            store = reminders or ReminderStore()
            msg, due_ts = parsed
            item = store.add(msg, due_ts)
            from datetime import datetime
            due_str = datetime.fromtimestamp(due_ts).strftime("%I:%M %p, %b %d")
            resp = f"Reminder #{item.id} saved: '{item.message}' at {due_str}."
        elif parsed:
            resp = None
        else:
            return _done(
                RouteLayer.CLARIFY,
                "reminder_parse",
                0.7,
                "Could not parse reminder time.",
                instant_response="When should I remind you? Try: 'remind me in 15m drink water' or 'remind me to study at 7 pm'.",
            )
        return _done(RouteLayer.INSTANT, "add_reminder", 0.94, "Direct SQLite reminder creation.", instant_response=resp)

    # Tasks / briefing
    if re.match(r"^(?:show|list|what(?:'s| are))\s+(?:my\s+)?tasks(?:\s+for\s+today)?$", low):
        resp = None
        if execute_instant:
            ps = productivity or ProductivityStore()
            items = ps.list_tasks()
            if not items:
                resp = "No open tasks. Add one with: 'add task finish portfolio'."
            else:
                resp = "Open tasks:\n" + "\n".join(f"  [#{t.id} {t.priority}] {t.title}" for t in items)
        return _done(RouteLayer.INSTANT, "list_tasks", 0.95, "Direct SQLite task list.", instant_response=resp)

    m_task = re.match(r"^(?:add|create|new)\s+task[:\s]+(.+)$", raw, re.IGNORECASE)
    if m_task:
        title = m_task.group(1).strip()
        resp = None
        if execute_instant:
            ps = productivity or ProductivityStore()
            t = ps.add_task(title)
            resp = f"Task #{t.id} added: {t.title}"
        return _done(RouteLayer.INSTANT, "add_task", 0.95, "Direct SQLite task creation.", {"title": title}, resp)

    m_note = re.match(r"^(?:add|save|take)\s+(?:a\s+)?note[:\s]+(.+)$", raw, re.IGNORECASE)
    if m_note:
        body = m_note.group(1).strip()
        resp = None
        if execute_instant:
            ps = productivity or ProductivityStore()
            n = ps.add_note(body[:40], body)
            resp = f"Note #{n.id} saved."
        return _done(RouteLayer.INSTANT, "add_note", 0.94, "Direct SQLite note creation.", {"body": body}, resp)

    if re.search(r"\b(morning\s+briefing|daily\s+briefing|daily\s+summary|today'?s\s+summary)\b", low):
        resp = None
        if execute_instant:
            ps = productivity or ProductivityStore()
            rs = reminders or ReminderStore()
            resp = ps.daily_summary(rs)
        return _done(RouteLayer.INSTANT, "briefing", 0.96, "Direct local briefing assembly.", instant_response=resp)

    # --- LAYER 4: AUTONOMOUS AGENTS ---
    from jarvis.agent.engine import needs_agent_execution

    if _AGENT_RE.search(raw) or needs_agent_execution(raw):
        return _done(RouteLayer.AGENT, "autonomous_task", 0.88, "Multi-step tool/code/web/pilot workflow detected.")

    # --- LAYER 3: CLOUD INTELLIGENCE ---
    if _CODING_RE.search(raw):
        return _done(RouteLayer.CLOUD, "coding_query", 0.86, "Coding question routed to cloud coding model.")
    if _CLOUD_REASONING_RE.search(raw) or len(raw) > 120:
        return _done(RouteLayer.CLOUD, "reasoning_query", 0.80, "Complex reasoning routed to cloud model.")

    # --- LAYER 2: LOCAL INTELLIGENCE ---
    return _done(RouteLayer.LOCAL, "lightweight_chat", 0.72, "Lightweight chat routed to local Ollama with cloud fallback.")
