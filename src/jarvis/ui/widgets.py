"""Custom Textual widgets for the JARVIS HUD dashboard."""

from __future__ import annotations

from datetime import datetime

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Static

from jarvis.tools.registry import ToolEntry, ToolState
from jarvis.ui.avatar import AssistantState, render_avatar_frame


class BrainPanel(Static):
    """Upper-left 'Brain' panel with animated ASCII face and state indicators."""

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self.border_title = "Brain"
        self.state = AssistantState.IDLE
        self.tick = 0
        self.model_label = "nemotron-3-ultra"
        self.cloud_status = "CLOUD: INIT"
        self.listening = False
        self.thinking = False
        self.speaking = False
        self.avatar_style = "face"
        self.hud_theme = "jarvis"
        self._last_sig: tuple | None = None

    def on_mount(self) -> None:
        self._render_face()

    def update_state(
        self,
        *,
        state: AssistantState | None = None,
        tick: int | None = None,
        model_label: str | None = None,
        cloud_status: str | None = None,
        listening: bool | None = None,
        thinking: bool | None = None,
        speaking: bool | None = None,
        avatar_style: str | None = None,
        hud_theme: str | None = None,
    ) -> None:
        if state is not None:
            self.state = state
        if tick is not None:
            self.tick = tick
        if model_label is not None:
            self.model_label = model_label
        if cloud_status is not None:
            self.cloud_status = cloud_status
        if listening is not None:
            self.listening = listening
        if thinking is not None:
            self.thinking = thinking
        if speaking is not None:
            self.speaking = speaking
        if avatar_style is not None:
            self.avatar_style = avatar_style
        if hud_theme is not None:
            self.hud_theme = hud_theme
        self._render_face()

    def on_resize(self) -> None:
        self._last_sig = None
        self._render_face()

    def _render_face(self) -> None:
        compact = self.size.height > 0 and self.size.height <= 7
        art, color = render_avatar_frame(self.state, self.tick, style=self.avatar_style)
        # Re-tint idle/thinking/speaking to match selected HUD theme
        if self.state in (AssistantState.IDLE, AssistantState.SPEAKING):
            if self.hud_theme == "ultron":
                color = "#ff2244" if self.state == AssistantState.IDLE else "#ff6b35"
            elif self.hud_theme == "matrix":
                color = "#00ff66" if self.state == AssistantState.IDLE else "#4ade80"
        sig = (
            compact,
            self.hud_theme,
            self.avatar_style,
            self.state,
            art,
            color,
            self.listening,
            self.thinking,
            self.speaking,
            self.model_label,
            self.cloud_status,
        )
        if sig == self._last_sig:
            return
        self._last_sig = sig
        t = Text()
        if compact:
            eye_map = {
                AssistantState.IDLE: "(◉   ◉)",
                AssistantState.LISTENING: "(●   ●)",
                AssistantState.THINKING: "(◌   ◉)",
                AssistantState.SPEAKING: "(◈   ◈)",
                AssistantState.EXECUTING: "[◈   ◈]",
                AssistantState.ERROR: "(╳   ╳)",
            }
            mouth_map = {
                AssistantState.IDLE: " ╰───╯ ",
                AssistantState.LISTENING: "((───))",
                AssistantState.THINKING: " ·─·─· ",
                AssistantState.SPEAKING: " ▄███▄ ",
                AssistantState.EXECUTING: " [▓▓░] ",
                AssistantState.ERROR: " ╭───╮ ",
            }
            t.append(f"  {eye_map.get(self.state, '(◉   ◉)')}\n", style=f"bold {color}")
            t.append(f"  {mouth_map.get(self.state, ' ╰───╯ ')}\n", style=f"bold {color}")
            t.append(f"{self.state.value:<9} ", style=f"bold {color}")
            t.append("L", style="bold #4ade80" if self.listening else "dim #334155")
            t.append("T", style="bold #60a5fa" if self.thinking else "dim #334155")
            t.append("S", style="bold #22d3ee" if self.speaking else "dim #334155")
            short_model = self.model_label.split("/")[-1][:18]
            t.append(f"\n{short_model}", style="#7dd3fc")
            self.update(t)
            return
        t.append(art + "\n", style=f"bold {color}")
        # Flags: L / T / S
        t.append("STATE: ", style="dim cyan")
        t.append(f"{self.state.value:<10}", style=f"bold {color}")
        t.append("L", style="bold #4ade80" if self.listening else "dim #334155")
        t.append(" ")
        t.append("T", style="bold #60a5fa" if self.thinking else "dim #334155")
        t.append(" ")
        t.append("S", style="bold #22d3ee" if self.speaking else "dim #334155")
        t.append("\n")
        short_model = self.model_label.split("/")[-1][:24]
        t.append(f"{short_model}\n", style="#7dd3fc")
        c_style = "#4ade80" if "ON" in self.cloud_status else "#fbbf24"
        t.append(self.cloud_status[:26], style=c_style)
        self.update(t)


class ToolCard(Static):
    """Individual tool status card inside the upper-right TOOLS panel."""

    def __init__(self, entry: ToolEntry, **kwargs) -> None:
        super().__init__(classes="tool-card", **kwargs)
        self.entry = entry
        self.refresh_entry(entry)

    def on_resize(self) -> None:
        self.refresh_entry(self.entry)

    def refresh_entry(self, entry: ToolEntry) -> None:
        self.entry = entry
        self.remove_class("running", "offline", "error")
        if entry.state == ToolState.RUNNING:
            self.add_class("running")
            dot, st_color = "●", "#4ade80"
        elif entry.state == ToolState.OFFLINE:
            self.add_class("offline")
            dot, st_color = "○", "#64748b"
        elif entry.state == ToolState.ERROR:
            self.add_class("error")
            dot, st_color = "▲", "#f87171"
        else:
            dot, st_color = "◉", "#22d3ee"

        if self.size.height > 0 and self.size.height <= 4:
            t = Text(justify="center")
            t.append(f"{entry.short[:4]}\n", style="bold #e0faff")
            t.append(dot, style=f"bold {st_color}")
            self.update(t)
            return

        label = entry.label if len(entry.label) <= 12 else entry.short
        t = Text(justify="center")
        t.append(f"{label}\n", style="bold #e0faff")
        t.append(f"{dot} {entry.state.value}\n", style=f"bold {st_color}")
        t.append(f"{entry.detail[:11]}", style="dim #93c5fd")
        self.update(t)


class StatusBar(Static):
    """Single-line real-time telemetry footer bar."""

    def update_metrics(
        self,
        *,
        cpu: float,
        ram_used: float,
        ram_total: float,
        net_online: bool,
        provider: str,
        model: str,
        ollama_online: bool,
        active_tasks: int,
        lang: str = "EN",
        hints: bool = True,
    ) -> None:
        now = datetime.now().strftime("%H:%M:%S")
        short_model = model.split("/")[-1][:18]
        t = Text()
        t.append(f" CPU {cpu:3.0f}%", style="bold #00e5ff")
        t.append(" │ ", style="#0c4a6e")
        t.append(f"RAM {ram_used:.1f}/{ram_total:.1f}G", style="#7dd3fc")
        t.append(" │ ", style="#0c4a6e")
        t.append("NET" if net_online else "OFF", style="bold #10b981" if net_online else "bold #f43f5e")
        t.append(" │ ", style="#0c4a6e")
        t.append(f"{provider.upper()}:{short_model}", style="#67e8f9")
        t.append(" │ ", style="#0c4a6e")
        t.append("OLLAMA" if ollama_online else "OLLAMA×", style="#10b981" if ollama_online else "#64748b")
        t.append(" │ ", style="#0c4a6e")
        t.append(f"[{lang.upper()}]", style="bold #38bdf8")
        if active_tasks:
            t.append(f" │ T:{active_tasks}", style="bold #fbbf24")
        t.append(f" │ {now}", style="#38bdf8")
        if hints:
            t.append("  F1-F3 F4·Orb F5·Mic F6·Theme ^Q", style="dim #64748b")
        self.update(t)


class ApprovalModal(ModalScreen[bool]):
    """Interactive security approval modal for high-risk commands/operations."""

    BINDINGS = [
        Binding("y", "approve", "Approve"),
        Binding("n", "deny", "Deny"),
        Binding("escape", "deny", "Deny"),
    ]

    def __init__(self, command: str, reason: str) -> None:
        super().__init__()
        self.command = command
        self.reason = reason

    def compose(self) -> ComposeResult:
        box = Vertical(id="approval-box")
        box.border_title = "APPROVAL REQUIRED"
        with box:
            yield Static(
                Text.assemble(
                    ("Command:\n", "bold #fbbf24"),
                    (f"  {self.command}\n\n", "bold #fef3c7"),
                    ("Reason:\n", "bold #38bdf8"),
                    (f"  {self.reason}\n", "#e0f2fe"),
                )
            )
            with Horizontal(id="approval-buttons"):
                yield Button("[APPROVE (Y)]", id="approve-btn")
                yield Button("[DENY (N)]", id="deny-btn")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == "approve-btn")

    def action_approve(self) -> None:
        self.dismiss(True)

    def action_deny(self) -> None:
        self.dismiss(False)
