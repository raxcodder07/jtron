"""Tool registry tracking availability and live status for the HUD panels."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum


class ToolState(str, Enum):
    READY = "READY"
    RUNNING = "ACTIVE"
    IDLE = "IDLE"
    LIMITED = "LIMITED"
    OFFLINE = "OFFLINE"
    ERROR = "ERROR"


@dataclass(slots=True)
class ToolEntry:
    key: str
    label: str
    short: str
    state: ToolState = ToolState.READY
    detail: str = "Standby"
    run_count: int = 0


DEFAULT_TOOLS: list[tuple[str, str, str]] = [
    ("system", "SYSTEM", "SYS"),
    ("browser", "BROWSER", "WEB"),
    ("files", "FILE MANAGER", "FILE"),
    ("developer", "DEVELOPER", "DEV"),
    ("research", "RESEARCH", "RES"),
    ("memory", "MEMORY", "MEM"),
    ("automation", "AUTOMATION", "AUTO"),
]


class ToolRegistry:
    """Tracks availability, live status, and event callbacks for all JARVIS tools."""

    def __init__(self) -> None:
        self.tools: dict[str, ToolEntry] = {
            key: ToolEntry(key=key, label=label, short=short)
            for key, label, short in DEFAULT_TOOLS
        }
        self._listeners: list[Callable[[ToolEntry], None]] = []

    def subscribe(self, callback: Callable[[ToolEntry], None]) -> None:
        self._listeners.append(callback)

    def set_state(self, key: str, state: ToolState, detail: str = "") -> None:
        entry = self.tools.get(key)
        if not entry:
            return
        entry.state = state
        if detail:
            entry.detail = detail[:32]
        if state == ToolState.RUNNING:
            entry.run_count += 1
        for cb in list(self._listeners):
            try:
                cb(entry)
            except Exception:
                pass

    def mark_done(self, key: str, detail: str = "Ready") -> None:
        self.set_state(key, ToolState.READY, detail)

    def all_entries(self) -> list[ToolEntry]:
        return list(self.tools.values())
