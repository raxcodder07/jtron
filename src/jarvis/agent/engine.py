"""Autonomous OpenUltron-grade agent engine with 30+ real tools and auto-routing."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

from jarvis.ai.base import ChatMessage, TaskKind
from jarvis.ai.router import ModelRouter
from jarvis.security import EmergencyStop
from jarvis.tools.briefing import build_briefing, get_weather
from jarvis.tools.browser import check_website, fetch_webpage_text, open_url, web_search
from jarvis.tools.desktop import get_time_date, lock_screen, media_control, safe_calculate, volume_control
from jarvis.tools.dev import git_summary, inspect_project, run_project_tests, scaffold_project
from jarvis.tools.files import (
    disk_usage_breakdown,
    list_directory,
    plan_folder_organization,
    read_text_file,
    search_files,
    write_text_file,
)
from jarvis.tools.linux_pilot import (
    pilot_click,
    pilot_list_elements,
    pilot_list_windows,
    pilot_read_window,
    pilot_type,
)
from jarvis.tools.registry import ToolRegistry, ToolState
from jarvis.tools.reminders import parse_reminder_text
from jarvis.tools.screen_vision import describe_screen_local
from jarvis.tools.shell import ApprovalCallback, run_validated_command
from jarvis.tools.system import failed_services, format_system_report, launch_application


class StepStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    SKIPPED = "skipped"


@dataclass(slots=True)
class TaskStep:
    index: int
    title: str
    action: str
    argument: str = ""
    status: StepStatus = StepStatus.PENDING
    result: str = ""


@dataclass(slots=True)
class TaskPlan:
    goal: str
    steps: list[TaskStep] = field(default_factory=list)
    status: str = "planned"


EventCallback = Callable[[str, str], None]

_ALLOWED_ACTIONS = {
    "system_report", "failed_services", "open_app", "open_url",
    "browser_open", "browser_show", "browser_read", "browser_links",
    "browser_click", "browser_type", "browser_screenshot", "browser_download",
    "search_files", "list_dir", "disk_usage", "read_file", "write_file",
    "organize_preview", "inspect_project", "run_tests", "scaffold_project",
    "git_status", "web_search", "fetch_url", "check_url",
    "volume", "media", "lock_screen", "time_date", "calculate",
    "weather", "briefing", "remind", "remember", "memory_search",
    "pilot_windows", "pilot_elements", "pilot_click", "pilot_type", "pilot_read",
    "screen_inspect",
    "shell", "llm",
}

_ACTION_INTENT_RE = re.compile(
    r"\b(open|launch|start|close|create|make|build|generate|write|save|edit|update|add|"
    r"find|search|look up|google|browse|visit|go to|navigate|click|type|fill|"
    r"screenshot|download|install|uninstall|run|execute|test|debug|fix|inspect|analyze|"
    r"check|list|show me|read|delete|remove|move|rename|organize|clean|"
    r"remember|recall|remind|volume|mute|unmute|play|pause|next|previous|skip|lock|"
    r"youtube|github|gmail|firefox|chrome|terminal|calculator|files|folder|directory|"
    r"website|portfolio|server|script|project|disk|ram|cpu|service|process|git)\b",
    re.IGNORECASE,
)

_PURE_CHAT_RE = re.compile(
    r"^(hi|hello|hey|good morning|good evening|good afternoon|how are you|who are you|"
    r"what are you|thanks|thank you|bye|ok|okay|yes|no|cool|nice|great)\b[.!?]*$",
    re.IGNORECASE,
)


def needs_agent_execution(prompt: str) -> bool:
    """Detect whether a user utterance should execute real tools instead of plain chat."""
    text = prompt.strip()
    if len(text) < 4 or _PURE_CHAT_RE.match(text):
        return False
    # Questions purely asking for conceptual explanations stay direct chat
    if re.match(r"^(explain|what is (?:a|an|the)|why does|why is|how does|tell me about|define|who was)\b", text, re.IGNORECASE):
        return False
    return bool(_ACTION_INTENT_RE.search(text))


_PLANNER_SYSTEM = """You are JARVIS, an autonomous Linux personal assistant like OpenUltron.
Convert the user's request into 1 to 6 real executable tool steps so the task ACTUALLY gets done.
Respond ONLY with a JSON array of objects: [{"title": "...", "action": "...", "argument": "..."}].
Available actions:
- open_app (arg: app name like firefox, chrome, terminal, files, calculator, settings, editor)
- open_url (arg: https://... opened in user's desktop browser)
- browser_open (arg: https://... opened in JARVIS headless persistent browser)
- browser_show (arg: https://... opened in JARVIS VISIBLE Chromium window)
- browser_read (arg: "")
- browser_links (arg: "")
- browser_click (arg: visible text or CSS selector)
- browser_type (arg: "selector|||text")
- browser_screenshot (arg: "")
- browser_download (arg: https://... saved to ~/Downloads/jarvis)
- web_search (arg: query)
- fetch_url (arg: https://...)
- check_url (arg: https://...)
- system_report (arg: "")
- failed_services (arg: "")
- list_dir (arg: path)
- search_files (arg: "ext:pdf" or glob)
- disk_usage (arg: path)
- read_file (arg: path)
- write_file (arg: "path|||exact file contents")
- organize_preview (arg: path)
- inspect_project (arg: path)
- run_tests (arg: path)
- scaffold_project (arg: "web:name" or "python:name")
- git_status (arg: path)
- volume (arg: up|down|mute|unmute|status|0..100)
- media (arg: play_pause|next|previous|stop)
- lock_screen (arg: "")
- time_date (arg: "")
- calculate (arg: arithmetic expression)
- weather (arg: optional city)
- briefing (arg: optional city)
- remind (arg: e.g. "in 10m call mom")
- remember (arg: "key=value")
- memory_search (arg: query)
- pilot_windows (arg: "") — list open Linux desktop windows via AT-SPI2
- pilot_elements (arg: app name) — inspect buttons/menus/inputs in a Linux app
- pilot_click (arg: "app:::button name") — click a control in a Linux app via AT-SPI2
- pilot_type (arg: "app:::field name:::text") — type into a non-password field in a Linux app
- pilot_read (arg: app name) — read visible text from a Linux app window
- screen_inspect (arg: optional app name) — private local 'what is on my screen?' summary
- shell (arg: safe Linux command; risky ones will prompt user approval)
- llm (arg: prompt to summarize prior step results or answer)

Rules:
- ALWAYS prefer real actions over explaining. E.g. "open youtube and search lofi" -> browser_show youtube.com/results?search_query=lofi (or open_url).
- "create a portfolio website" -> scaffold_project "web:portfolio".
- "write hello.py printing hi" -> write_file "hello.py|||print('hi')\\n".
- Never output markdown fences or prose outside the JSON array."""


def _parse_plan_json(raw: str, goal: str, max_steps: int) -> list[TaskStep]:
    cleaned = re.sub(r"^```(?:json)?|```$", "", raw.strip(), flags=re.MULTILINE).strip()
    start = cleaned.find("[")
    end = cleaned.rfind("]")
    if start == -1 or end == -1 or end <= start:
        return [TaskStep(index=1, title="Respond directly", action="llm", argument=goal)]
    try:
        items = json.loads(cleaned[start : end + 1])
    except json.JSONDecodeError:
        return [TaskStep(index=1, title="Respond directly", action="llm", argument=goal)]
    steps: list[TaskStep] = []
    for idx, item in enumerate(items[:max_steps], start=1):
        if not isinstance(item, dict):
            continue
        action = str(item.get("action", "llm")).strip()
        if action not in _ALLOWED_ACTIONS:
            action = "llm"
        steps.append(
            TaskStep(
                index=idx,
                title=str(item.get("title", f"Step {idx}"))[:80],
                action=action,
                argument=str(item.get("argument", "")).strip(),
            )
        )
    return steps or [TaskStep(index=1, title="Respond directly", action="llm", argument=goal)]


class AgentEngine:
    """Executes real multi-step tasks across 30+ Linux, browser, dev, voice, and memory tools."""

    def __init__(
        self,
        router: ModelRouter,
        tools: ToolRegistry,
        stop_flag: EmergencyStop,
        *,
        workspace_root: str = ".",
        max_steps: int = 8,
        approver: ApprovalCallback | None = None,
        on_event: EventCallback | None = None,
        jarvis_browser: Any = None,
        reminders: Any = None,
        memory: Any = None,
    ) -> None:
        self.router = router
        self.tools = tools
        self.stop_flag = stop_flag
        self.workspace_root = workspace_root
        self.max_steps = max_steps
        self.approver = approver
        self.on_event = on_event or (lambda *_: None)
        self.jarvis_browser = jarvis_browser
        self.reminders = reminders
        self.memory = memory

    async def create_plan(self, goal: str) -> TaskPlan:
        raw = await self.router.chat(
            [
                ChatMessage(role="system", content=_PLANNER_SYSTEM),
                ChatMessage(role="user", content=f"Workspace: {self.workspace_root}\nGoal: {goal}"),
            ],
            task_kind=TaskKind.PLANNING,
            temperature=0.05,
            max_tokens=700,
        )
        steps = _parse_plan_json(raw, goal, self.max_steps)
        return TaskPlan(goal=goal, steps=steps, status="ready")

    async def execute_step(self, step: TaskStep, context: list[str]) -> tuple[bool, str]:
        act = step.action
        arg = step.argument

        if act == "system_report":
            self.tools.set_state("system", ToolState.RUNNING, "Sampling")
            out = await asyncio.to_thread(format_system_report)
            self.tools.mark_done("system")
            return True, out
        if act == "failed_services":
            self.tools.set_state("system", ToolState.RUNNING, "Services")
            out = await asyncio.to_thread(failed_services)
            self.tools.mark_done("system")
            return True, out
        if act == "open_app":
            self.tools.set_state("system", ToolState.RUNNING, "Launch")
            ok, out = await asyncio.to_thread(launch_application, arg)
            self.tools.mark_done("system")
            return ok, out
        if act == "open_url":
            self.tools.set_state("browser", ToolState.RUNNING, "Open URL")
            ok, out = await asyncio.to_thread(open_url, arg)
            self.tools.mark_done("browser")
            return ok, out
        if act in ("browser_open", "browser_show") and self.jarvis_browser is not None:
            self.tools.set_state("browser", ToolState.RUNNING, "Chromium")
            ok, out = await self.jarvis_browser.open(arg, headless=(act == "browser_open"))
            self.tools.mark_done("browser", "Persistent")
            return ok, out
        if act == "browser_read" and self.jarvis_browser is not None:
            self.tools.set_state("browser", ToolState.RUNNING, "Reading")
            ok, out = await self.jarvis_browser.read()
            self.tools.mark_done("browser", "Persistent")
            return ok, out
        if act == "browser_links" and self.jarvis_browser is not None:
            self.tools.set_state("browser", ToolState.RUNNING, "Elements")
            ok, out = await self.jarvis_browser.list_elements()
            self.tools.mark_done("browser", "Persistent")
            return ok, out
        if act == "browser_click" and self.jarvis_browser is not None:
            self.tools.set_state("browser", ToolState.RUNNING, "Clicking")
            ok, out = await self.jarvis_browser.click(arg)
            self.tools.mark_done("browser", "Persistent")
            return ok, out
        if act == "browser_type" and self.jarvis_browser is not None:
            self.tools.set_state("browser", ToolState.RUNNING, "Typing")
            sel, _, val = arg.partition("|||")
            ok, out = await self.jarvis_browser.type_text(sel.strip(), val)
            self.tools.mark_done("browser", "Persistent")
            return ok, out
        if act == "browser_screenshot" and self.jarvis_browser is not None:
            self.tools.set_state("browser", ToolState.RUNNING, "Capture")
            ok, out = await self.jarvis_browser.screenshot()
            self.tools.mark_done("browser", "Persistent")
            return ok, out
        if act == "browser_download" and self.jarvis_browser is not None:
            if self.approver:
                approved = await self.approver(f"Download to ~/Downloads/jarvis", arg)
                if not approved:
                    return False, "Download denied by user."
            self.tools.set_state("browser", ToolState.RUNNING, "Download")
            ok, out = await self.jarvis_browser.download_file(arg)
            self.tools.mark_done("browser")
            return ok, out
        if act == "search_files":
            self.tools.set_state("files", ToolState.RUNNING, "Searching")
            if arg.startswith("ext:"):
                matches = await asyncio.to_thread(search_files, self.workspace_root, extension=arg[4:], max_results=40)
            else:
                matches = await asyncio.to_thread(search_files, self.workspace_root, pattern=arg or "*", max_results=40)
            self.tools.mark_done("files")
            return True, "\n".join(str(m) for m in matches) or "No matching files."
        if act == "list_dir":
            self.tools.set_state("files", ToolState.RUNNING, "Listing")
            out = await asyncio.to_thread(list_directory, arg or self.workspace_root)
            self.tools.mark_done("files")
            return True, out
        if act == "disk_usage":
            self.tools.set_state("files", ToolState.RUNNING, "Disk scan")
            rows = await asyncio.to_thread(disk_usage_breakdown, arg or Path.home(), top_n=10)
            self.tools.mark_done("files")
            return True, "\n".join(f"{mb:>9.1f} MiB  {n}" for n, mb in rows)
        if act == "read_file":
            self.tools.set_state("files", ToolState.RUNNING, "Reading")
            ok, out = await asyncio.to_thread(read_text_file, arg, max_bytes=4000)
            self.tools.mark_done("files")
            return ok, out
        if act == "write_file":
            self.tools.set_state("files", ToolState.RUNNING, "Writing")
            path_part, sep, content = arg.partition("|||")
            if not sep:
                self.tools.mark_done("files")
                return False, "write_file requires 'path|||content'."
            target = Path(path_part.strip())
            if not target.is_absolute():
                target = Path(self.workspace_root) / target
            ok, out = await asyncio.to_thread(write_text_file, target, content)
            self.tools.mark_done("files")
            return ok, out
        if act == "organize_preview":
            self.tools.set_state("files", ToolState.RUNNING, "Organize")
            plan = await asyncio.to_thread(plan_folder_organization, arg or self.workspace_root)
            self.tools.mark_done("files")
            if not plan:
                return True, "No loose files need organizing."
            return True, "\n".join(f"  {s.name} -> {d.parent.name}/{d.name}" for s, d in plan[:25])
        if act == "inspect_project":
            self.tools.set_state("developer", ToolState.RUNNING, "Inspecting")
            info = await asyncio.to_thread(inspect_project, arg or self.workspace_root)
            self.tools.mark_done("developer")
            return True, info.to_summary()
        if act == "run_tests":
            self.tools.set_state("developer", ToolState.RUNNING, "Testing")
            ok, out = await asyncio.to_thread(run_project_tests, arg or self.workspace_root)
            self.tools.mark_done("developer")
            return ok, out
        if act == "scaffold_project":
            self.tools.set_state("developer", ToolState.RUNNING, "Scaffolding")
            tmpl, name = arg.split(":", 1) if ":" in arg else ("python", arg or "jarvis_app")
            ok, out = await asyncio.to_thread(scaffold_project, name, self.workspace_root, tmpl)
            self.tools.mark_done("developer")
            return ok, out
        if act == "git_status":
            self.tools.set_state("developer", ToolState.RUNNING, "Git")
            out = await asyncio.to_thread(git_summary, arg or self.workspace_root)
            self.tools.mark_done("developer")
            return True, out
        if act == "web_search":
            self.tools.set_state("research", ToolState.RUNNING, "Searching")
            hits = await web_search(arg, max_results=5)
            self.tools.mark_done("research")
            if not hits:
                return False, "No web results returned."
            return True, "\n".join(f"- {h.title}: {h.url}\n  {h.snippet}" for h in hits)
        if act == "fetch_url":
            self.tools.set_state("browser", ToolState.RUNNING, "Fetching")
            ok, out = await fetch_webpage_text(arg, max_chars=2500)
            self.tools.mark_done("browser")
            return ok, out
        if act == "check_url":
            self.tools.set_state("browser", ToolState.RUNNING, "Probing")
            out = await check_website(arg)
            self.tools.mark_done("browser")
            return "UP" in out, out
        if act == "volume":
            low_a = arg.lower().strip()
            if low_a.isdigit():
                return await asyncio.to_thread(volume_control, "set", int(low_a))
            return await asyncio.to_thread(volume_control, low_a if low_a in ("up", "down", "mute", "unmute", "status") else "status")
        if act == "media":
            return await asyncio.to_thread(media_control, arg.lower().strip() or "play_pause")
        if act == "lock_screen":
            return await asyncio.to_thread(lock_screen)
        if act == "time_date":
            return True, get_time_date()
        if act == "calculate":
            return safe_calculate(arg)
        if act == "weather":
            self.tools.set_state("research", ToolState.RUNNING, "Weather")
            out = await get_weather(arg)
            self.tools.mark_done("research")
            return True, out
        if act == "briefing":
            self.tools.set_state("research", ToolState.RUNNING, "Briefing")
            n = len(self.reminders.list_pending()) if self.reminders else 0
            out = await build_briefing(arg, pending_reminders=n)
            self.tools.mark_done("research")
            return True, out
        if act == "remind" and self.reminders is not None:
            parsed = parse_reminder_text(arg)
            if not parsed:
                return False, f"Could not parse reminder time from: {arg}"
            msg, due_ts = parsed
            rem = self.reminders.add(msg, due_ts)
            return True, f"Reminder #{rem.id} set: {rem.message}"
        if act == "remember" and self.memory is not None:
            if "=" not in arg:
                return False, "remember requires 'key=value'."
            k, v = arg.split("=", 1)
            rec = self.memory.remember(k, v, category="user")
            return True, f"Saved memory [{rec.category}] {rec.key}."
        if act == "memory_search" and self.memory is not None:
            hits = self.memory.search(arg, limit=5)
            return True, "\n".join(f"[{m.category}] {m.key}: {m.value}" for m in hits) or "No matching memories."
        if act == "pilot_windows":
            self.tools.set_state("system", ToolState.RUNNING, "Pilot")
            ok, out = await pilot_list_windows()
            self.tools.mark_done("system")
            return ok, out
        if act == "pilot_elements":
            self.tools.set_state("system", ToolState.RUNNING, "Pilot")
            ok, out = await pilot_list_elements(arg)
            self.tools.mark_done("system")
            return ok, out
        if act == "pilot_click":
            app_p, sep, btn = arg.partition(":::")
            if not sep:
                return False, "pilot_click requires 'app:::button name'."
            self.tools.set_state("system", ToolState.RUNNING, "Pilot")
            ok, out = await pilot_click(app_p.strip(), btn.strip(), approver=self.approver)
            self.tools.mark_done("system")
            return ok, out
        if act == "pilot_type":
            parts_t = arg.split(":::", 2)
            if len(parts_t) < 3:
                return False, "pilot_type requires 'app:::field:::text'."
            self.tools.set_state("system", ToolState.RUNNING, "Pilot")
            ok, out = await pilot_type(parts_t[0].strip(), parts_t[1].strip(), parts_t[2])
            self.tools.mark_done("system")
            return ok, out
        if act == "pilot_read":
            self.tools.set_state("system", ToolState.RUNNING, "Pilot")
            ok, out = await pilot_read_window(arg)
            self.tools.mark_done("system")
            return ok, out
        if act == "screen_inspect":
            self.tools.set_state("system", ToolState.RUNNING, "Screen")
            out = await describe_screen_local(arg)
            self.tools.mark_done("system")
            return True, out
        if act == "shell":
            self.tools.set_state("system", ToolState.RUNNING, "Command")
            res = await run_validated_command(
                arg, cwd=self.workspace_root, approver=self.approver, reason=step.title
            )
            self.tools.mark_done("system")
            text = (res.stdout + ("\n" + res.stderr if res.stderr else "")).strip()
            return res.allowed and res.returncode == 0, text

        ctx_blob = "\n\n".join(context[-3:])[:3500]
        user_msg = f"{arg}\n\nPrior step output:\n{ctx_blob}" if ctx_blob else arg
        out = await self.router.chat(
            [
                ChatMessage(role="system", content="You are JARVIS. Be concise, technical, and honest."),
                ChatMessage(role="user", content=user_msg),
            ],
            task_kind=TaskKind.REASONING,
            max_tokens=700,
        )
        return True, out

    async def run_plan(self, plan: TaskPlan) -> TaskPlan:
        self.tools.set_state("automation", ToolState.RUNNING, "Executing")
        seen_failures: set[tuple[str, str]] = set()
        context: list[str] = []
        plan.status = "running"

        for step in plan.steps:
            if self.stop_flag.tripped:
                step.status = StepStatus.SKIPPED
                plan.status = "cancelled"
                self.on_event("cancel", "Emergency stop triggered; remaining steps skipped.")
                break
            step.status = StepStatus.RUNNING
            self.on_event("step_start", f"[{step.index}/{len(plan.steps)}] {step.title}")
            sig = (step.action, step.argument)
            try:
                ok, out = await self.execute_step(step, context)
            except asyncio.CancelledError:
                step.status = StepStatus.SKIPPED
                plan.status = "cancelled"
                self.tools.mark_done("automation")
                raise
            except Exception as exc:
                ok, out = False, f"{type(exc).__name__}: {exc}"

            step.result = out
            if ok:
                step.status = StepStatus.DONE
                context.append(f"## {step.title}\n{out[:1200]}")
                self.on_event("step_done", f"[{step.index}/{len(plan.steps)}] OK: {step.title}")
            else:
                step.status = StepStatus.FAILED
                self.on_event("step_fail", f"[{step.index}/{len(plan.steps)}] FAIL: {step.title} — {out[:160]}")
                if sig in seen_failures:
                    plan.status = "failed"
                    break
                seen_failures.add(sig)
                context.append(f"## FAILED {step.title}\n{out[:600]}")

        if plan.status == "running":
            plan.status = "done" if all(s.status == StepStatus.DONE for s in plan.steps) else "partial"
        self.tools.mark_done("automation")
        return plan
