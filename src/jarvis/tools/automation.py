"""Workflow automation macros and deterministic natural-language quick actions."""

from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass
from pathlib import Path

from jarvis.config import WORKFLOWS_PATH, ensure_dirs
from jarvis.tools.browser import check_website, open_url
from jarvis.tools.desktop import (
    get_time_date,
    lock_screen,
    media_control,
    safe_calculate,
    volume_control,
)
from jarvis.tools.dev import git_summary, inspect_project, scaffold_project
from jarvis.tools.files import disk_usage_breakdown, plan_folder_organization, search_files
from jarvis.tools.system import failed_services, format_system_report, launch_application


@dataclass(slots=True)
class QuickActionResult:
    handled: bool
    tool_key: str = "system"
    summary: str = ""
    output: str = ""


class WorkflowStore:
    """Persist simple user-defined automation macros."""

    def __init__(self, path: Path = WORKFLOWS_PATH) -> None:
        self.path = path

    def list_workflows(self) -> dict[str, list[str]]:
        ensure_dirs()
        if not self.path.is_file():
            return {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def save_workflow(self, name: str, steps: list[str]) -> None:
        data = self.list_workflows()
        data[name.strip().lower()] = steps
        ensure_dirs()
        self.path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    def delete_workflow(self, name: str) -> bool:
        data = self.list_workflows()
        removed = data.pop(name.strip().lower(), None)
        if removed is not None:
            self.path.write_text(json.dumps(data, indent=2), encoding="utf-8")
            return True
        return False


async def try_quick_action(prompt: str, workspace_root: str = ".") -> QuickActionResult:
    """Handle common Linux control intents locally with instant response."""
    text = prompt.strip()
    low = text.lower().rstrip(".!?")

    # Instant 0.1s OpenUltron-style commands (no AI call needed)
    if re.search(r"\b(what time|current time|time is it|what'?s the date|today'?s date)\b", low):
        return QuickActionResult(True, "system", "Time & Date", get_time_date())

    vol_set = re.search(r"\b(?:set\s+)?volume\s+(?:to\s+)?(\d{1,3})\s*%?", low)
    if vol_set:
        _, msg = await asyncio.to_thread(volume_control, "set", int(vol_set.group(1)))
        return QuickActionResult(True, "system", "Volume", msg)
    if re.search(r"\b(volume up|louder|increase volume)\b", low):
        _, msg = await asyncio.to_thread(volume_control, "up")
        return QuickActionResult(True, "system", "Volume Up", msg)
    if re.search(r"\b(volume down|quieter|decrease volume|lower volume)\b", low):
        _, msg = await asyncio.to_thread(volume_control, "down")
        return QuickActionResult(True, "system", "Volume Down", msg)
    if low in ("mute", "mute audio", "mute volume"):
        _, msg = await asyncio.to_thread(volume_control, "mute")
        return QuickActionResult(True, "system", "Mute", msg)
    if low in ("unmute", "unmute audio", "unmute volume"):
        _, msg = await asyncio.to_thread(volume_control, "unmute")
        return QuickActionResult(True, "system", "Unmute", msg)
    if re.search(r"\b(play|pause|resume)\s*(?:music|media|song|video)?$", low):
        _, msg = await asyncio.to_thread(media_control, "play_pause")
        return QuickActionResult(True, "system", "Media Play/Pause", msg)
    if re.search(r"\b(next track|next song|skip track)\b", low):
        _, msg = await asyncio.to_thread(media_control, "next")
        return QuickActionResult(True, "system", "Media Next", msg)
    if re.search(r"\b(previous track|previous song|prev track)\b", low):
        _, msg = await asyncio.to_thread(media_control, "previous")
        return QuickActionResult(True, "system", "Media Prev", msg)
    if low in ("lock screen", "lock my screen", "lock pc", "lock computer"):
        _, msg = await asyncio.to_thread(lock_screen)
        return QuickActionResult(True, "system", "Lock Screen", msg)

    calc_match = re.match(r"^(?:calculate|calc|what(?:'s| is))\s+([0-9+\-*/().%^×÷\s]{3,})$", text, re.IGNORECASE)
    if calc_match:
        ok, msg = safe_calculate(calc_match.group(1))
        if ok:
            return QuickActionResult(True, "system", "Calculator", msg)

    # Open URL
    url_match = re.match(r"^open\s+(https?://\S+)$", text, re.IGNORECASE)
    if url_match:
        ok, msg = open_url(url_match.group(1))
        return QuickActionResult(True, "browser", "Open URL", msg if ok else f"Error: {msg}")

    # Open app
    app_match = re.match(r"^(?:open|launch|start)\s+(firefox|chrome|vs\s*code|vscode|code|files|file manager|terminal|calculator|settings|editor)$", low)
    if app_match:
        _, msg = launch_application(app_match.group(1))
        return QuickActionResult(True, "system", f"Launch {app_match.group(1)}", msg)

    # Check website health
    site_match = re.search(r"(?:check|ping|test).*(https?://\S+)", text, re.IGNORECASE)
    if site_match:
        out = await check_website(site_match.group(1))
        return QuickActionResult(True, "browser", "Website Check", out)

    # RAM / CPU / system stats
    if re.search(r"\b(check|show|get|what'?s)\b.*\b(ram|memory|cpu|system|load)\b", low) and "jarvis memory" not in low:
        return QuickActionResult(True, "system", "System Monitor", await asyncio.to_thread(format_system_report))

    # Failed services
    if "failed service" in low or "systemd" in low:
        return QuickActionResult(True, "system", "Service Inspection", await asyncio.to_thread(failed_services))

    # Find files by extension in Downloads/Documents/Desktop/workspace
    find_match = re.search(r"\bfind\s+(?:all\s+)?([a-z0-9]+)\s+files?\s+in\s+(\w+|/[\w./-]+)", low)
    if find_match:
        ext, folder = find_match.group(1), find_match.group(2)
        folder_map = {
            "downloads": Path.home() / "Downloads",
            "documents": Path.home() / "Documents",
            "desktop": Path.home() / "Desktop",
            "pictures": Path.home() / "Pictures",
            "home": Path.home(),
        }
        target = folder_map.get(folder, Path(folder))
        matches = await asyncio.to_thread(search_files, target, extension=ext, max_results=50)
        if not matches:
            out = f"No .{ext} files found in {target}"
        else:
            out = f"Found {len(matches)} .{ext} file(s) in {target}:\n" + "\n".join(
                f"  - {m}" for m in matches
            )
        return QuickActionResult(True, "files", f"Search *.{ext}", out)

    # Disk space consumers
    if re.search(r"(disk space|consuming.*disk|largest folders|what.*taking.*space)", low):
        breakdown = await asyncio.to_thread(disk_usage_breakdown, Path.home(), top_n=10)
        out = f"Top disk consumers in {Path.home()}:\n" + "\n".join(
            f"  {mb:>9.1f} MiB  {name}" for name, mb in breakdown
        )
        return QuickActionResult(True, "files", "Disk Usage", out)

    # Organize folder (dry-run preview — safe!)
    org_match = re.search(r"organize\s+(?:my\s+)?(downloads|documents|desktop|folder)", low)
    if org_match:
        key = org_match.group(1)
        folder = Path(workspace_root) if key == "folder" else Path.home() / key.capitalize()
        plan = await asyncio.to_thread(plan_folder_organization, folder)
        if not plan:
            out = f"No loose files need organizing in {folder}."
        else:
            preview = "\n".join(f"  {src.name} -> {dst.parent.name}/{dst.name}" for src, dst in plan[:25])
            out = (
                f"Dry-run organization plan for {folder} ({len(plan)} file(s)):\n{preview}\n\n"
                "Run via /approve or ask to execute moves once reviewed."
            )
        return QuickActionResult(True, "files", "Organize Preview", out)

    # Create new project
    proj_match = re.search(r"create\s+(?:a\s+)?(?:new\s+)?(?:(web|python)\s+)?project\s+(?:called|named)\s+([A-Za-z0-9_-]+)", text, re.IGNORECASE)
    if proj_match:
        tmpl = (proj_match.group(1) or "python").lower()
        name = proj_match.group(2)
        _, msg = await asyncio.to_thread(scaffold_project, name, parent_dir=workspace_root, template=tmpl)
        return QuickActionResult(True, "developer", f"Scaffold {name}", msg)

    # Inspect repo / git status
    if re.search(r"\b(inspect|analyze)\s+(?:this\s+)?(project|repo|codebase)\b", low):
        info = await asyncio.to_thread(inspect_project, workspace_root)
        return QuickActionResult(True, "developer", "Project Inspect", info.to_summary())

    if low in ("git status", "check git", "show git status"):
        return QuickActionResult(True, "developer", "Git Status", await asyncio.to_thread(git_summary, workspace_root))

    return QuickActionResult(handled=False)
