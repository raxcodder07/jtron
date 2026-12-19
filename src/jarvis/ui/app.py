"""Main JARVIS Textual Application implementing the user's sketch HUD."""

from __future__ import annotations

import asyncio
from pathlib import Path

from rich.text import Text
from textual import events, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.widgets import Button, Input, RichLog, Sparkline, Static

from jarvis import __version__
from jarvis.agent.engine import AgentEngine, StepStatus, needs_agent_execution
from jarvis.ai.base import ChatMessage
from jarvis.ai.router import ModelRouter, classify_task
from jarvis.config import Settings, load_settings, save_settings
from jarvis.logging_setup import redact_secrets, setup_logging
from jarvis.memory.store import MemoryStore
from jarvis.oj_bridge import (
    OpenJarvisApprovalBridge,
    get_event_bus,
    get_openjarvis_version,
)
from jarvis.security import EmergencyStop
from jarvis.server_api import LocalAPIServer
from jarvis.tools.automation import WorkflowStore, try_quick_action
from jarvis.tools.briefing import build_briefing, get_weather
from jarvis.tools.browser import playwright_available, web_search
from jarvis.tools.jarvis_browser import JarvisBrowser
from jarvis.tools.lang import LANGUAGE_NAMES, detect_language, language_instruction, language_label
from jarvis.tools.linux_pilot import (
    pilot_click,
    pilot_list_elements,
    pilot_list_windows,
    pilot_read_window,
    pilot_type,
)
from jarvis.tools.ollama_ctl import ollama_models, ollama_running, start_ollama, stop_ollama
from jarvis.tools.registry import ToolEntry, ToolRegistry, ToolState
from jarvis.tools.reminders import ReminderStore, parse_reminder_text, send_desktop_notification
from jarvis.tools.scheduler import ScheduleStore, next_daily_ts, parse_schedule_spec
from jarvis.tools.screen_vision import describe_screen_local
from jarvis.tools.shell import run_validated_command
from jarvis.tools.system import check_network_quick, format_system_report, get_system_snapshot
from jarvis.ui.avatar import AssistantState
from jarvis.ui.widgets import ApprovalModal, BrainPanel, StatusBar, ToolCard
from jarvis.voice.pipeline import VoiceController, extract_wake_command
from jarvis.voice.voice_id import ENROLL_LINES, VoiceIDStore, compute_speaker_embedding, record_sample_wav
from jarvis import owner_lock


def _load_openultron_persona(filename: str, fallback: str) -> str:
    p = Path(__file__).resolve().parents[3] / "vendor" / "openultron_ref" / "personas" / filename
    try:
        if p.is_file():
            return p.read_text(encoding="utf-8").strip().replace("Ultron", "JARVIS")
    except OSError:
        pass
    return fallback


_PERSONA_PROMPTS = {
    "jarvis": (
        "You are JARVIS, an advanced terminal-native personal AI assistant on Ubuntu Linux. "
        "You are concise, precise, honest, and helpful. Never fabricate tool outputs. "
        "When giving terminal commands, explain risky ones briefly. Prefer actionable responses."
    ),
    "ultron": _load_openultron_persona(
        "ultron.md",
        "You are JARVIS — loyal, dry-witted, calm under pressure, with understated British warmth.",
    ),
    "coder": (
        "You are JARVIS in CODER mode — a principal Linux & software engineer. "
        "Give exact, minimal, verified code and debugging steps with zero fluff."
    ),
    "concise": (
        "You are JARVIS. Answer in 1 to 2 crisp sentences. No preamble."
    ),
    "neutral": _load_openultron_persona(
        "neutral.md",
        "You are a helpful, accurate, neutral AI assistant.",
    ),
}
_SYSTEM_PROMPT = _PERSONA_PROMPTS["jarvis"]


class JarvisApp(App):
    """JARVIS Terminal Dashboard."""

    CSS_PATH = "theme.tcss"
    TITLE = "Terminal JARVIS"

    BINDINGS = [
        Binding("ctrl+c", "interrupt", "Stop/Interrupt", priority=True),
        Binding("ctrl+l", "clear_output", "Clear Output"),
        Binding("ctrl+q", "quit", "Quit"),
        Binding("escape", "interrupt", "Cancel Task"),
        Binding("f1", "toggle_panel('tasks-panel')", "Tasks"),
        Binding("f2", "toggle_panel('assistant-panel')", "Chat"),
        Binding("f3", "toggle_panel('activity-panel')", "Activity"),
        Binding("f4", "toggle_avatar", "Face/Orb"),
        Binding("f5", "toggle_mic", "Mic"),
        Binding("f6", "cycle_theme", "Theme"),
    ]

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        voice_mode: bool = False,
        text_only: bool = False,
    ) -> None:
        super().__init__()
        setup_logging()
        self.settings = settings or load_settings()
        if text_only:
            self.settings.voice_enabled = False
            self.settings.tts_enabled = False
        elif voice_mode:
            self.settings.voice_enabled = True
            self.settings.tts_enabled = True

        self.router = ModelRouter(self.settings)
        self.tools = ToolRegistry()
        self.memory = MemoryStore()
        self.reminders = ReminderStore()
        self.schedules = ScheduleStore()
        self.api_server = LocalAPIServer(
            chat_callback=lambda msg: self.router.chat([ChatMessage(role="user", content=msg)], max_tokens=512)
        )
        self.jarvis_browser = JarvisBrowser()
        self.workflows = WorkflowStore()
        self.stop_flag = EmergencyStop()
        self.voice = VoiceController(self.settings)
        self.voice_id = VoiceIDStore()
        self._oj_approvals = OpenJarvisApprovalBridge()
        self._oj_bus_subscribed = False
        if not playwright_available():
            self.tools.set_state("browser", ToolState.READY, "HTTP Mode")

        self._agent = AgentEngine(
            self.router,
            self.tools,
            self.stop_flag,
            workspace_root=self.settings.workspace_root,
            max_steps=self.settings.max_agent_steps,
            approver=self._request_approval,
            on_event=self._on_agent_event,
            jarvis_browser=self.jarvis_browser,
            reminders=self.reminders,
            memory=self.memory,
        )
        self._history: list[str] = []
        self._history_idx: int = -1
        self._chat_context: list[ChatMessage] = []
        self._tick = 0
        self._active_tasks = 0
        self._current_worker_task: asyncio.Task | None = None
        self._voice_task: asyncio.Task | None = None
        self._tool_cards: dict[str, ToolCard] = {}
        self._net_online: bool = True
        self._net_tick: int = 0
        self._brain_state: AssistantState = AssistantState.IDLE
        self._anim_counter: int = 0
        self._status_busy: bool = False
        self._maximized_panel: str | None = None
        self._active_lang: str = "en"
        self._cpu_hist: list[float] = [0.0] * 24
        self._ram_hist: list[float] = [50.0] * 24

        self.tools.subscribe(self._on_tool_changed)

    def compose(self) -> ComposeResult:
        outer = Vertical(id="outer-frame")
        outer.border_title = f"◆ TERMINAL  JARVIS  v{__version__}"
        outer.border_subtitle = "OpenJarvis Core · Mark-LXXXV"
        with outer:
            with Horizontal(id="top-row"):
                yield BrainPanel(id="brain-panel")
                tools_banner = Vertical(id="tools-banner")
                tools_banner.border_title = "TOOLS"
                with tools_banner:
                    with Horizontal(id="tools-grid"):
                        for entry in self.tools.all_entries():
                            card = ToolCard(entry, id=f"tool-{entry.key}")
                            self._tool_cards[entry.key] = card
                            yield card
                    with Horizontal(id="telemetry-strip"):
                        yield Static("CPU", classes="spark-label")
                        yield Sparkline(self._cpu_hist, id="cpu-spark", classes="telemetry-spark", summary_function=max)
                        yield Static("RAM", classes="spark-label")
                        yield Sparkline(self._ram_hist, id="ram-spark", classes="telemetry-spark", summary_function=max)

            with Horizontal(id="workspace-row"):
                tasks_box = Vertical(id="tasks-panel", classes="workspace-panel")
                tasks_box.border_title = "REASONING & TASKS"
                with tasks_box:
                    yield RichLog(id="tasks-log", classes="workspace-log", wrap=True, markup=False)

                asst_box = Vertical(id="assistant-panel", classes="workspace-panel")
                asst_box.border_title = "ASSISTANT OUTPUT"
                with asst_box:
                    yield RichLog(id="assistant-log", classes="workspace-log", wrap=True, markup=False)
                    yield Static("", id="stream-live")

                act_box = Vertical(id="activity-panel", classes="workspace-panel")
                act_box.border_title = "TOOL ACTIVITY"
                with act_box:
                    yield RichLog(id="activity-log", classes="workspace-log", wrap=True, markup=False)

            input_bar = Horizontal(id="input-bar")
            input_bar.border_title = "TYPE / SPEAK"
            with input_bar:
                yield Static("❯", id="prompt-chevron")
                yield Input(
                    placeholder="Ask or command in any language (F1-F3 panels · F4 orb · F5 mic · F6 theme · /help)...",
                    id="command-input",
                )
                yield Button("UI", id="theme-btn", classes="hud-btn")
                yield Button("ORB", id="orb-btn", classes="hud-btn")
                yield Button("MIC", id="mic-btn", classes="hud-btn")
                yield Button("STOP", id="stop-btn", classes="hud-btn")

        yield StatusBar(id="status-bar")

    def on_mount(self) -> None:
        self._apply_responsive_layout()
        self._apply_hud_theme(self.settings.hud_theme)
        self.query_one("#command-input", Input).focus()
        self._write_welcome()
        self._subscribe_oj_events()
        self.set_interval(0.5, self._animate_tick)
        self.set_interval(2.5, self._schedule_status_refresh)
        self.set_interval(15.0, self._check_due_reminders)
        self._schedule_status_refresh()
        self._check_providers_bg()

    def on_resize(self, event: events.Resize) -> None:
        self._apply_responsive_layout(event.size.width, event.size.height)

    def _apply_responsive_layout(self, width: int | None = None, height: int | None = None) -> None:
        w = width if width is not None else self.size.width
        h = height if height is not None else self.size.height
        compact = w < 95 or h < 26
        try:
            self.screen.set_class(compact, "compact")
        except Exception:
            pass

    def _write_welcome(self) -> None:
        oj_ver = get_openjarvis_version()
        self._log_assistant(
            f"JARVIS online — powered by OpenJarvis Core ({oj_ver.split('+')[0]}).\n"
            "Hybrid AI active: OpenJarvis NIMEngine (NVIDIA cloud) + OllamaEngine fallback.\n"
            "Try natural language ('check my system RAM', 'find pdf files in Downloads'), "
            "slash commands (/help, /models, /memory, /tasks, /tools, /system, /voice, /exit), "
            "multi-step tasks (/task <goal>), or validated shell (!ls -la).\n",
            style="bold #67e8f9",
        )
        self._log_tasks("Standby — awaiting instruction.", style="dim #7dd3fc")
        self._log_activity(f"Core: OpenJarvis {oj_ver.split('+')[0]}", style="#4ade80")
        self._log_activity(f"Workspace: {self.settings.workspace_root}", style="#7dd3fc")
        self._log_activity("Security: OpenJarvis scanners + ApprovalStore ON", style="#4ade80")
        self._log_activity(f"Voice: {self.voice.capabilities.summary()}", style="dim #93c5fd")
        if self.settings.voice_enabled:
            self.query_one("#mic-btn", Button).add_class("active")
        self.query_one("#brain-panel", BrainPanel).update_state(avatar_style=self.settings.avatar_style)

    def _subscribe_oj_events(self) -> None:
        if self._oj_bus_subscribed:
            return
        try:
            from openjarvis.core.events import EventType

            bus = get_event_bus()

            def _make_handler(label: str, style: str):
                def _cb(event) -> None:
                    data = getattr(event, "data", {}) or {}
                    detail = data.get("model") or data.get("key") or data.get("detail") or ""
                    line = f"[OJ:{label}] {detail}".strip()
                    try:
                        self.call_from_thread(self._log_activity, line, style)
                    except RuntimeError:
                        try:
                            self._log_activity(line, style=style)
                        except Exception:
                            pass

                return _cb

            bus.subscribe(EventType.INFERENCE_START, _make_handler("INF▶", "#38bdf8"))
            bus.subscribe(EventType.INFERENCE_END, _make_handler("INF■", "#4ade80"))
            bus.subscribe(EventType.MEMORY_STORE, _make_handler("MEM+", "#67e8f9"))
            bus.subscribe(EventType.SECURITY_ALERT, _make_handler("SEC!", "#fbbf24"))
            bus.subscribe(EventType.SECURITY_BLOCK, _make_handler("BLK×", "#f87171"))
            self._oj_bus_subscribed = True
        except Exception:
            pass

    # ---------------- Periodic updates ----------------
    def _animate_tick(self) -> None:
        self._anim_counter += 1
        # Throttle idle redraws to keep CPU low on 2-core laptops
        if self._brain_state == AssistantState.IDLE and (self._anim_counter % 3 != 0):
            return
        self._tick += 1
        brain = self.query_one("#brain-panel", BrainPanel)
        provider, model = self.router.active_display()
        cloud_txt = "CLOUD: ON" if self.router.cloud_health.available else (
            "CLOUD: CHECKING" if self.router.cloud_health.error == "not checked" else "CLOUD: OFF"
        )
        brain.update_state(
            tick=self._tick,
            model_label=model,
            cloud_status=cloud_txt if provider == "nvidia" else f"LOCAL: {model[:14]}",
            listening=self.voice.listening,
            speaking=self.voice.speaking,
        )

    def _schedule_status_refresh(self) -> None:
        if self._status_busy:
            return
        self._refresh_status_bar_bg()

    @work(exclusive=True, group="status")
    async def _refresh_status_bar_bg(self) -> None:
        self._status_busy = True
        try:
            self._net_tick += 1
            snap = await asyncio.to_thread(get_system_snapshot, check_network=False)
            if self._net_tick == 1 or (self._net_tick % 4 == 0):
                self._net_online = await asyncio.to_thread(check_network_quick, 0.5)
            provider, model = self.router.active_display()
            self._cpu_hist = (self._cpu_hist + [snap.cpu_percent])[-24:]
            self._ram_hist = (self._ram_hist + [snap.ram_percent])[-24:]
            try:
                self.query_one("#cpu-spark", Sparkline).data = list(self._cpu_hist)
                self.query_one("#ram-spark", Sparkline).data = list(self._ram_hist)
            except Exception:
                pass
            self.query_one("#status-bar", StatusBar).update_metrics(
                cpu=snap.cpu_percent,
                ram_used=snap.ram_used_gb,
                ram_total=snap.ram_total_gb,
                net_online=self._net_online,
                provider=provider,
                model=model,
                ollama_online=self.router.local_health.available,
                active_tasks=self._active_tasks,
                lang=self._active_lang if self.settings.language == "auto" else self.settings.language,
                hints=(self.size.width >= 105),
            )
        except Exception:
            pass
        finally:
            self._status_busy = False

    def _refresh_status_bar(self) -> None:
        self._schedule_status_refresh()

    @work(exclusive=True, group="health")
    async def _check_providers_bg(self) -> None:
        cloud, local = await self.router.refresh_health()
        if cloud.available:
            self._log_activity(
                f"NVIDIA NIM online ({cloud.model_count} models, {cloud.latency_ms} ms)",
                style="#4ade80",
            )
        else:
            self._log_activity(f"NVIDIA NIM unavailable: {cloud.error}", style="#fbbf24")
        if local.available:
            self._log_activity(
                f"Ollama API online ({local.model_count} models, {local.latency_ms} ms)",
                style="#4ade80",
            )
        else:
            self._log_activity("Ollama API offline (optional local fallback).", style="dim #94a3b8")

    # ---------------- Logging helpers ----------------
    def _log_assistant(self, msg: str, style: str = "#d7f7ff") -> None:
        self.query_one("#assistant-log", RichLog).write(Text(msg, style=style))

    def _log_tasks(self, msg: str, style: str = "#bae6fd") -> None:
        self.query_one("#tasks-log", RichLog).write(Text(msg, style=style))

    def _log_activity(self, msg: str, style: str = "#7dd3fc") -> None:
        self.query_one("#activity-log", RichLog).write(Text(msg, style=style))

    def _set_brain(self, state: AssistantState, *, thinking: bool = False) -> None:
        self._brain_state = state
        brain = self.query_one("#brain-panel", BrainPanel)
        brain.update_state(state=state, thinking=thinking)

    def _set_stream_live(self, text: str, visible: bool = True) -> None:
        live = self.query_one("#stream-live", Static)
        if visible:
            live.add_class("visible")
            live.update(Text(text[-420:], style="#a5f3fc"))
        else:
            live.remove_class("visible")
            live.update("")

    def _focus_input(self) -> None:
        try:
            self.query_one("#command-input", Input).focus()
        except Exception:
            pass

    def _on_tool_changed(self, entry: ToolEntry) -> None:
        card = self._tool_cards.get(entry.key)
        if card:
            try:
                self.call_from_thread(card.refresh_entry, entry)
            except RuntimeError:
                card.refresh_entry(entry)

    def _on_agent_event(self, kind: str, message: str) -> None:
        color = {
            "step_start": "#38bdf8",
            "step_done": "#4ade80",
            "step_fail": "#f87171",
            "cancel": "#fbbf24",
        }.get(kind, "#bae6fd")
        self._log_tasks(message, style=color)
        self._log_activity(f"[{kind}] {message}", style=color)

    async def _request_approval(self, command: str, reason: str) -> bool:
        self._log_activity(f"[APPROVAL NEEDED] {command}", style="bold #fbbf24")
        loop = asyncio.get_running_loop()
        future: asyncio.Future[bool] = loop.create_future()

        def _on_result(approved: bool | None) -> None:
            decision = bool(approved)
            self._oj_approvals.record_decision(command, reason, decision)
            self._focus_input()
            if not future.done():
                future.set_result(decision)

        self.push_screen(ApprovalModal(command, reason), callback=_on_result)
        return await future

    # ---------------- Input & Buttons ----------------
    def on_key(self, event: events.Key) -> None:
        inp = self.query_one("#command-input", Input)
        if not inp.has_focus or not self._history:
            return
        if event.key == "up":
            if self._history_idx < len(self._history) - 1:
                self._history_idx += 1
            inp.value = self._history[-(self._history_idx + 1)]
            inp.cursor_position = len(inp.value)
            event.prevent_default()
        elif event.key == "down":
            if self._history_idx > 0:
                self._history_idx -= 1
                inp.value = self._history[-(self._history_idx + 1)]
            else:
                self._history_idx = -1
                inp.value = ""
            inp.cursor_position = len(inp.value)
            event.prevent_default()

    async def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "mic-btn":
            await self._toggle_voice()
        elif event.button.id == "orb-btn":
            self.action_toggle_avatar()
        elif event.button.id == "theme-btn":
            self.action_cycle_theme()
        elif event.button.id == "stop-btn":
            self.action_interrupt()
        self._focus_input()

    def _apply_hud_theme(self, theme: str) -> None:
        t = theme if theme in ("jarvis", "ultron", "matrix") else "jarvis"
        self.screen.remove_class("theme-ultron", "theme-matrix")
        if t == "ultron":
            self.screen.add_class("theme-ultron")
        elif t == "matrix":
            self.screen.add_class("theme-matrix")
        self.query_one("#brain-panel", BrainPanel).update_state(hud_theme=t)
        outer = self.query_one("#outer-frame")
        outer.border_title = f"◆ TERMINAL  {'ULTRON' if t == 'ultron' else 'JARVIS'}  v{__version__}"
        outer.border_subtitle = f"OpenJarvis Core · Mark-XC · {t.upper()}"

    def action_cycle_theme(self) -> None:
        order = ("jarvis", "ultron", "matrix")
        idx = order.index(self.settings.hud_theme) if self.settings.hud_theme in order else 0
        nxt = order[(idx + 1) % len(order)]
        self.settings.hud_theme = nxt  # type: ignore[assignment]
        save_settings(self.settings)
        self._apply_hud_theme(nxt)
        self._log_activity(f"Theme: {nxt.upper()}", style="#67e8f9")

    def action_toggle_avatar(self) -> None:
        new_style = "orb" if self.settings.avatar_style == "face" else "face"
        self.settings.avatar_style = new_style  # type: ignore[assignment]
        save_settings(self.settings)
        self.query_one("#brain-panel", BrainPanel).update_state(avatar_style=new_style)
        self._log_activity(f"Avatar: {new_style.upper()}", style="#67e8f9")

    async def action_toggle_mic(self) -> None:
        await self._toggle_voice()

    def action_toggle_panel(self, panel_id: str) -> None:
        all_ids = ("tasks-panel", "assistant-panel", "activity-panel")
        if self._maximized_panel == panel_id:
            self._maximized_panel = None
            for pid in all_ids:
                p = self.query_one(f"#{pid}")
                p.remove_class("maximized", "hidden-panel")
        else:
            self._maximized_panel = panel_id
            for pid in all_ids:
                p = self.query_one(f"#{pid}")
                if pid == panel_id:
                    p.add_class("maximized")
                    p.remove_class("hidden-panel")
                else:
                    p.add_class("hidden-panel")
                    p.remove_class("maximized")
        self._focus_input()

    async def on_input_submitted(self, event: Input.Submitted) -> None:
        raw = event.value.strip()
        event.input.value = ""
        if not raw:
            return
        self._history.append(raw)
        self._history_idx = -1
        self.stop_flag.reset()

        if raw.startswith("/"):
            await self._handle_slash(raw)
        elif raw.startswith("!"):
            self._launch_task(self._run_shell_cmd(raw[1:].strip()))
        else:
            self._launch_task(self._handle_prompt(raw))

    def _launch_task(self, coro) -> None:
        if self._current_worker_task and not self._current_worker_task.done():
            self._log_assistant("Still working on the previous request — press STOP / Ctrl+C to cancel.", style="#fbbf24")
            self._log_activity("A task is already running — press STOP / Ctrl+C to cancel.", style="#fbbf24")
            coro.close()
            return
        self._active_tasks += 1
        self._current_worker_task = asyncio.create_task(self._wrap_task(coro))

    async def _wrap_task(self, coro) -> None:
        try:
            await coro
        except asyncio.CancelledError:
            self._set_stream_live("", visible=False)
            self._log_tasks("Task cancelled.", style="#fbbf24")
            self._log_assistant("Task cancelled.", style="#fbbf24")
            self._set_brain(AssistantState.IDLE)
        except Exception as exc:
            self._set_stream_live("", visible=False)
            self._log_assistant(f"Error: {exc}", style="#f87171")
            self._log_activity(f"ERROR: {exc}", style="#f87171")
            self._set_brain(AssistantState.ERROR)
        finally:
            self._active_tasks = max(0, self._active_tasks - 1)
            self._schedule_status_refresh()

    async def on_unmount(self) -> None:
        self.api_server.stop()
        if self._voice_task and not self._voice_task.done():
            self._voice_task.cancel()
        await self.voice.shutdown()
        await self.jarvis_browser.close()

    def _check_due_reminders(self) -> None:
        try:
            due = self.reminders.pop_due()
        except Exception:
            return
        for rem in due:
            msg = f"REMINDER: {rem.message}"
            self._log_assistant(msg, style="bold #fbbf24")
            self._log_activity(msg, style="bold #fbbf24")
            send_desktop_notification("JARVIS Reminder", rem.message)
            if self.settings.tts_enabled:
                asyncio.create_task(self.voice.speak(f"Reminder: {rem.message}"))
        try:
            due_sched = self.schedules.pop_due()
        except Exception:
            return
        for item in due_sched:
            self._log_activity(f"[SCHEDULE] Running #{item.id}: {item.command}", style="#38bdf8")
            self._launch_task(self._handle_prompt(item.command))

    def action_interrupt(self) -> None:
        had_task = bool(self._current_worker_task and not self._current_worker_task.done())
        self.stop_flag.trigger()
        self.voice.stop_speaking()
        self.voice.stop_capture()
        if self._voice_task and not self._voice_task.done():
            self._voice_task.cancel()
            self.voice.listening = False
            self.settings.voice_enabled = False
            self.query_one("#mic-btn", Button).remove_class("active")
        self._set_stream_live("", visible=False)
        if had_task and self._current_worker_task:
            self._current_worker_task.cancel()
            self._log_activity("STOP / cancel sent to active task.", style="bold #fbbf24")
        else:
            self._log_activity("Idle — press Ctrl+Q or type /exit to quit.", style="dim #7dd3fc")
        self._set_brain(AssistantState.IDLE)
        self._focus_input()

    def action_clear_output(self) -> None:
        self.query_one("#assistant-log", RichLog).clear()
        self._log_assistant("Output cleared.", style="dim #7dd3fc")

    # ---------------- Slash Commands ----------------
    async def _handle_slash(self, line: str) -> None:
        parts = line.split(maxsplit=1)
        cmd = parts[0].lower()
        arg = parts[1].strip() if len(parts) > 1 else ""

        if cmd in ("/exit", "/quit"):
            self.api_server.stop()
            await self.voice.shutdown()
            await self.jarvis_browser.close()
            self.schedules.close()
            self.reminders.close()
            self.memory.close()
            self.exit()
            return
        if cmd == "/help":
            self._log_assistant(
                "Built-in commands:\n"
                "  /help              Show this help\n"
                "  /settings [set k v] View or update settings\n"
                "  /models [id|auto]  List or switch active AI model\n"
                "  /mode <hybrid|cloud|local>  Switch AI routing mode\n"
                "  /memory [save k=v | search q | del k | export | clear]\n"
                "  /tasks             Show recent task history\n"
                "  /task <goal>       Run autonomous multi-step agent plan\n"
                "  /dev [inspect|test|git|new python|web <name>]  Dev workflow\n"
                "  /workflow [list|save name=s1;s2|run name|del name]\n"
                "  /organize [downloads|documents|desktop|folder]  With approval\n"
                "  /pilot [windows|elements app|click app::btn|type app::fld::txt|read app]\n"
                "  /screen [app]      Private local 'what is on my screen?' (AT-SPI2)\n"
                "  /browser [open|show|read|links|click|type|screenshot|download|back|close]\n"
                "  /schedule [every 30m cmd | daily 07:30 cmd | list | del id]\n"
                "  /server [start|stop|status]  Localhost API (127.0.0.1:8765)\n"
                "  /ollama [start|stop|status|models]  Local qwen3.5:0.8b daemon\n"
                "  /channels          OpenJarvis Telegram/Discord/Gmail/Calendar CLI\n"
                "  /learn             Local usage, tools & OpenJarvis trace summary\n"
                "  /remind [in 10m msg | at 19:30 msg | list | del id]\n"
                "  /weather [city]    Live weather\n"
                "  /briefing [city]   Daily briefing (weather + system + reminders)\n"
                "  /browse <url>      One-shot headless Playwright page render\n"
                "  /search <query>    Live web search (ddgs + fallbacks)\n"
                "  /theme [jarvis|ultron|matrix]  Switch HUD theme (F6)\n"
                "  /avatar [face|orb] Switch Brain HUD between Face and Neural Orb (F4)\n"
                "  /lang [auto|en|hi|mr|es|fr|de|ja|zh|...]  Auto-detect / set language\n"
                "  /phone [status|pair|unpair]  OpenUltron phone pairing key\n"
                "  /persona [jarvis|ultron|coder|concise|neutral]  AI persona (OpenUltron)\n"
                "  /owner [status|lock|unlock]  OpenUltron local owner-key lock\n"
                "  /clip [copy <text>|paste]  Clipboard helper\n"
                "  /tools             Show tool statuses\n"
                "  /system            Show live CPU/RAM/Disk/Process report\n"
                "  /voice [on|off|tts|wake|enroll|verify|lock|forget|edge|piper|kokoro|fast|stt m]\n"
                "  /clear             Clear assistant output\n"
                "  !<command>         Execute validated Linux shell command\n"
                "  /exit              Quit JARVIS\n",
                style="#7dd3fc",
            )
            return
        if cmd == "/clear":
            self.action_clear_output()
            return
        if cmd == "/system":
            self.tools.set_state("system", ToolState.RUNNING, "Snapshot")
            report = await asyncio.to_thread(format_system_report)
            self._log_assistant(report, style="#bae6fd")
            self.tools.mark_done("system")
            return
        if cmd == "/lang":
            code = arg.lower().strip()
            if not code:
                self._log_assistant(
                    f"Language mode: {self.settings.language} (last detected: {language_label(self._active_lang)} [{self._active_lang}]).\n"
                    "Supported: auto, " + ", ".join(k for k in LANGUAGE_NAMES if k != "auto"),
                    style="#7dd3fc",
                )
            elif code in LANGUAGE_NAMES:
                self.settings.language = code
                save_settings(self.settings)
                self._active_lang = "en" if code == "auto" else code
                self._log_assistant(f"Language set to: {LANGUAGE_NAMES[code]} ({code}).", style="#4ade80")
            else:
                self._log_assistant("Unknown language code. Use /lang for list.", style="#fbbf24")
            return
        if cmd == "/phone":
            from jarvis.tools import phone_link

            sub = arg.lower().strip() or "status"
            if sub == "pair":
                key = phone_link.pair()
                self._log_assistant(
                    f"Phone pairing key (stored at {phone_link.KEY_PATH}, chmod 0600):\n  {key}\n"
                    "Keep this private. Use /phone unpair to revoke.",
                    style="#4ade80",
                )
            elif sub == "unpair":
                phone_link.unpair()
                self._log_assistant("Phone unpaired (key deleted).", style="#fbbf24")
            else:
                self._log_assistant(
                    f"Phone link: {'PAIRED' if phone_link.paired() else 'NOT PAIRED'}",
                    style="#7dd3fc",
                )
            return
        if cmd == "/theme":
            chosen = arg.lower().strip()
            if chosen in ("jarvis", "ultron", "matrix"):
                self.settings.hud_theme = chosen  # type: ignore[assignment]
                save_settings(self.settings)
                self._apply_hud_theme(chosen)
                self._log_assistant(f"HUD theme switched to {chosen.upper()}.", style="#4ade80")
            else:
                self._log_assistant(
                    f"Current theme: {self.settings.hud_theme}. Options: jarvis, ultron, matrix (or press F6).",
                    style="#7dd3fc",
                )
            return
        if cmd == "/avatar":
            style = arg.lower() if arg.lower() in ("face", "orb") else ("orb" if self.settings.avatar_style == "face" else "face")
            self.settings.avatar_style = style  # type: ignore[assignment]
            save_settings(self.settings)
            self.query_one("#brain-panel", BrainPanel).update_state(avatar_style=style)
            self._log_assistant(f"Avatar switched to {style.upper()} mode.", style="#4ade80")
            return
        if cmd == "/owner":
            sub = arg.lower().strip() or "status"
            if sub == "lock":
                owner_lock.enable()
                self._log_assistant(f"Owner lock ENABLED ({owner_lock.KEY_PATH}, chmod 0600).", style="#4ade80")
            elif sub == "unlock":
                owner_lock.disable()
                self._log_assistant("Owner lock DISABLED.", style="#fbbf24")
            else:
                state = "LOCKED (owner.key active)" if owner_lock.locked() else "OPEN"
                self._log_assistant(f"Owner lock: {state}", style="#7dd3fc")
            return
        if cmd == "/persona":
            if arg.lower() in _PERSONA_PROMPTS:
                self.settings.persona = arg.lower()  # type: ignore[assignment]
                save_settings(self.settings)
                self._log_assistant(f"Persona switched to '{self.settings.persona}'.", style="#4ade80")
            else:
                self._log_assistant(
                    f"Current persona: {self.settings.persona}. Options: {', '.join(_PERSONA_PROMPTS)}",
                    style="#7dd3fc",
                )
            return
        if cmd == "/clip":
            from jarvis.tools.desktop import clipboard_copy, clipboard_paste

            if arg.startswith("copy "):
                ok, msg = clipboard_copy(arg[5:])
                self._log_assistant(msg, style="#4ade80" if ok else "#fbbf24")
            else:
                ok, msg = clipboard_paste()
                self._log_assistant(msg, style="#bae6fd" if ok else "#fbbf24")
            return
        if cmd == "/tools":
            lines = [f"  {t.label:<13} [{t.state.value:<7}] {t.detail} (runs: {t.run_count})" for t in self.tools.all_entries()]
            self._log_assistant("Tools:\n" + "\n".join(lines), style="#bae6fd")
            return
        if cmd == "/settings":
            if arg.startswith("set "):
                parts_s = arg[4:].split(maxsplit=1)
                if len(parts_s) == 2 and hasattr(self.settings, parts_s[0]):
                    k, raw_v = parts_s
                    if k in ("nvidia_api_key", "api_key", "password", "token"):
                        self._log_assistant("Secrets cannot be stored in config.json; use ~/.env.", style="#f87171")
                        return
                    cur = getattr(self.settings, k)
                    try:
                        if isinstance(cur, bool):
                            val = raw_v.lower() in ("1", "true", "yes", "on")
                        elif isinstance(cur, int):
                            val = int(raw_v)
                        elif isinstance(cur, float):
                            val = float(raw_v)
                        else:
                            val = raw_v
                        updated = self.settings.model_copy(update={k: val})
                        self.settings.__dict__.update(updated.__dict__)
                        save_settings(self.settings)
                        self._log_assistant(f"Updated setting {k} = {val!r}", style="#4ade80")
                    except Exception as exc:
                        self._log_assistant(f"Invalid value for {k}: {exc}", style="#f87171")
                else:
                    self._log_assistant("Usage: /settings set <key> <value>", style="#fbbf24")
            else:
                self._log_assistant(self.settings.model_dump_json(indent=2), style="#7dd3fc")
            return
        if cmd == "/dev":
            self._launch_task(self._handle_dev_cmd(arg))
            return
        if cmd == "/workflow":
            await self._handle_workflow_cmd(arg)
            return
        if cmd == "/organize":
            self._launch_task(self._handle_organize_cmd(arg))
            return
        if cmd == "/mode":
            if arg in ("hybrid", "cloud", "local"):
                self.settings.routing_mode = arg  # type: ignore[assignment]
                save_settings(self.settings)
                self._log_assistant(f"Routing mode set to {arg}.", style="#4ade80")
            else:
                self._log_assistant("Usage: /mode <hybrid|cloud|local>", style="#fbbf24")
            return
        if cmd == "/models":
            if not arg:
                models = await self.router.list_all_models(refresh=False)
                if not models:
                    self._log_assistant("No models discovered (check network/Ollama).", style="#fbbf24")
                    return
                lines = [
                    f"  [{m.provider:<6}] {m.id}" + (f"  — {m.recommended_role}" if m.recommended_role else "")
                    for m in models
                ]
                self._log_assistant("Available models:\n" + "\n".join(lines), style="#bae6fd")
            elif arg == "auto":
                self.settings.active_model_override = None
                save_settings(self.settings)
                self._log_assistant("Model routing restored to auto.", style="#4ade80")
            else:
                self.settings.active_model_override = arg
                save_settings(self.settings)
                self._log_assistant(f"Active model switched to: {arg}", style="#4ade80")
            return
        if cmd == "/memory":
            await self._handle_memory_cmd(arg)
            return
        if cmd == "/tasks":
            rows = self.memory.recent_tasks(12)
            if not rows:
                self._log_assistant("No recorded tasks yet.", style="dim #7dd3fc")
            else:
                out = "\n".join(f"  [{r['status']:<9}] {r['title']}" for r in rows)
                self._log_assistant("Recent Tasks:\n" + out, style="#bae6fd")
            return
        if cmd in ("/task", "/agent"):
            if not arg:
                self._log_assistant("Usage: /task <multi-step goal>", style="#fbbf24")
                return
            self._launch_task(self._run_agent_goal(arg))
            return
        if cmd == "/pilot":
            self._launch_task(self._handle_pilot_cmd(arg))
            return
        if cmd == "/screen":
            self._launch_task(self._handle_screen_cmd(arg))
            return
        if cmd == "/browser":
            self._launch_task(self._handle_browser_cmd(arg))
            return
        if cmd == "/schedule":
            await self._handle_schedule_cmd(arg)
            return
        if cmd == "/server":
            sub = arg.lower().strip() or "status"
            if sub == "start":
                ok, msg = self.api_server.start()
            elif sub == "stop":
                ok, msg = self.api_server.stop()
            else:
                ok = True
                msg = (
                    f"Local API: {'RUNNING' if self.api_server.running else 'STOPPED'} "
                    f"(http://127.0.0.1:{self.api_server.port}, phone-link guarded)"
                )
            self._log_assistant(msg, style="#4ade80" if ok else "#f87171")
            return
        if cmd == "/ollama":
            sub = arg.lower().strip() or "status"
            if sub == "start":
                ok, msg = await asyncio.to_thread(start_ollama, self.settings.ollama_base_url)
                if ok:
                    self._check_providers_bg()
            elif sub == "stop":
                ok, msg = await asyncio.to_thread(stop_ollama)
                self._check_providers_bg()
            elif sub == "models":
                ms = await asyncio.to_thread(ollama_models, self.settings.ollama_base_url)
                ok, msg = True, ("Ollama models: " + ", ".join(ms)) if ms else "No Ollama models or server offline."
            else:
                running = await asyncio.to_thread(ollama_running, self.settings.ollama_base_url)
                ok, msg = True, f"Ollama daemon: {'RUNNING' if running else 'STOPPED'} ({self.settings.ollama_base_url})"
            self._log_assistant(msg, style="#4ade80" if ok else "#fbbf24")
            return
        if cmd == "/channels":
            self._log_assistant(
                "Multi-channel integrations (Telegram, Discord, Slack, Gmail, Google Calendar, WhatsApp):\n"
                "Provided natively by OpenJarvis Core — run in your terminal:\n"
                "  jarvis oj channel list\n"
                "  jarvis oj channel setup <name>\n"
                "Configure only channels for which you provide your own bot/OAuth tokens.",
                style="#7dd3fc",
            )
            return
        if cmd == "/learn":
            from jarvis.oj_bridge import OpenJarvisMemoryBridge

            tasks = self.memory.recent_tasks(100)
            done_n = sum(1 for t in tasks if t["status"] == "done")
            oj_facts = OpenJarvisMemoryBridge().count()
            tool_stats = ", ".join(f"{e.short}:{e.run_count}" for e in self.tools.all_entries())
            self._log_assistant(
                "JARVIS Learning & Usage Summary\n"
                f"  • Recorded tasks: {len(tasks)} ({done_n} succeeded)\n"
                f"  • Persistent memories: {len(self.memory.list_memories(limit=500))} (OpenJarvis facts: {oj_facts})\n"
                f"  • Pending reminders: {len(self.reminders.list_pending())} | Schedules: {len(self.schedules.list_all())}\n"
                f"  • Tool runs: {tool_stats}\n"
                f"  • Last provider/model: {self.router.last_provider}/{self.router.last_model} | Lang: {self._active_lang.upper()}",
                style="#bae6fd",
            )
            return
        if cmd == "/remind":
            await self._handle_remind_cmd(arg)
            return
        if cmd == "/weather":
            self._launch_task(self._handle_weather_cmd(arg))
            return
        if cmd == "/briefing":
            self._launch_task(self._handle_briefing_cmd(arg))
            return
        if cmd == "/browse":
            if not arg:
                self._log_assistant("Usage: /browse <https://example.com>", style="#fbbf24")
                return
            self._launch_task(self._run_browse_url(arg))
            return
        if cmd == "/search":
            if not arg:
                self._log_assistant("Usage: /search <query>", style="#fbbf24")
                return
            self._launch_task(self._run_web_search(arg))
            return
        if cmd == "/voice":
            if arg == "tts":
                self.settings.tts_enabled = not self.settings.tts_enabled
                save_settings(self.settings)
                self._log_assistant(
                    f"Spoken replies {'ENABLED' if self.settings.tts_enabled else 'DISABLED'} (engine={self.settings.tts_engine}).",
                    style="#4ade80",
                )
                if self.settings.tts_enabled:
                    asyncio.create_task(self.voice.speak("Voice replies enabled."))
            elif arg == "kokoro":
                if not self.voice.capabilities.kokoro_ready:
                    self._log_assistant("Kokoro bm_george voice model not found locally.", style="#fbbf24")
                else:
                    self.settings.tts_engine = "kokoro"
                    self.settings.tts_enabled = True
                    save_settings(self.settings)
                    self._log_assistant(
                        "Voice switched to OpenJarvis Kokoro (bm_george). Note: ~15–20s synth per sentence on this CPU.",
                        style="#4ade80",
                    )
            elif arg == "edge":
                self.settings.tts_engine = "edge"
                self.settings.tts_enabled = True
                save_settings(self.settings)
                self._log_assistant(f"Voice switched to natural neural Edge ({self.settings.edge_voice}).", style="#4ade80")
                asyncio.create_task(self.voice.speak("Edge neural voice active, sir."))
            elif arg == "piper":
                if not self.voice.capabilities.piper_ready:
                    self._log_assistant("Piper en_GB-alan-medium voice not found locally.", style="#fbbf24")
                else:
                    self.settings.tts_engine = "piper"
                    self.settings.tts_enabled = True
                    save_settings(self.settings)
                    self._log_assistant("Voice switched to offline Piper British neural (en_GB-alan-medium).", style="#4ade80")
                    asyncio.create_task(self.voice.speak("Offline neural voice ready, sir."))
            elif arg == "fast":
                self.settings.tts_engine = "spd-say"
                self.settings.tts_enabled = True
                save_settings(self.settings)
                await self.voice.stop_kokoro_worker()
                self._log_assistant("Voice switched to instant British spd-say.", style="#4ade80")
                asyncio.create_task(self.voice.speak("Fast voice active."))
            elif arg == "wake":
                self.settings.wake_word_enabled = not self.settings.wake_word_enabled
                save_settings(self.settings)
                if self.settings.wake_word_enabled and not self.voice.listening:
                    await self._toggle_voice(force=True)
                self._log_assistant(
                    f"Wake-word mode ('Hey JARVIS') {'ENABLED' if self.settings.wake_word_enabled else 'DISABLED'}.",
                    style="#4ade80",
                )
            elif arg == "enroll":
                self._launch_task(self._handle_voice_enroll())
            elif arg == "verify":
                self._launch_task(self._handle_voice_verify())
            elif arg.startswith("lock"):
                if "on" in arg:
                    self.settings.voice_id_enabled = True
                elif "off" in arg:
                    self.settings.voice_id_enabled = False
                else:
                    self.settings.voice_id_enabled = not self.settings.voice_id_enabled
                save_settings(self.settings)
                if self.settings.voice_id_enabled and not self.voice_id.enrolled:
                    self._log_assistant("Voice ID lock ON, but no voiceprint enrolled yet. Run /voice enroll", style="#fbbf24")
                else:
                    self._log_assistant(f"Voice ID lock {'ENABLED' if self.settings.voice_id_enabled else 'DISABLED'}.", style="#4ade80")
            elif arg == "forget":
                ok = self.voice_id.forget()
                self.settings.voice_id_enabled = False
                save_settings(self.settings)
                self._log_assistant("Voiceprint deleted." if ok else "No voiceprint stored.", style="#4ade80" if ok else "#fbbf24")
            elif arg.startswith("fx"):
                if "on" in arg:
                    self.settings.voice_fx = True
                elif "off" in arg:
                    self.settings.voice_fx = False
                else:
                    self.settings.voice_fx = not self.settings.voice_fx
                save_settings(self.settings)
                self._log_assistant(f"Ultron voice resonance FX: {'ON' if self.settings.voice_fx else 'OFF'}.", style="#4ade80")
            elif arg.startswith("stt "):
                model_name = arg[4:].strip()
                if model_name not in ("tiny", "base.en", "base", "small.en"):
                    self._log_assistant("Options: /voice stt <tiny|base.en|base|small.en>", style="#fbbf24")
                else:
                    self.settings.stt_model = model_name
                    save_settings(self.settings)
                    await self.voice.stop_stt_worker()
                    self._log_assistant(f"STT model set to '{model_name}' (takes effect on next listen).", style="#4ade80")
            elif arg in ("on", "off"):
                await self._toggle_voice(force=(arg == "on"))
            else:
                await self._toggle_voice()
            return

        self._log_assistant(f"Unknown command: {cmd}. Type /help for options.", style="#fbbf24")

    async def _handle_memory_cmd(self, arg: str) -> None:
        self.tools.set_state("memory", ToolState.RUNNING, "SQLite")
        try:
            if not arg:
                mems = self.memory.list_memories(limit=20)
                if not mems:
                    self._log_assistant("Memory empty. Use /memory save key=value", style="dim #7dd3fc")
                else:
                    lines = [f"  [{m.category}] {m.key}: {m.value}" for m in mems]
                    self._log_assistant("Stored Memories:\n" + "\n".join(lines), style="#bae6fd")
            elif arg.startswith("save ") and "=" in arg:
                pair = arg[5:].split("=", 1)
                rec = self.memory.remember(pair[0], pair[1], category="user")
                self._log_assistant(f"Saved memory [{rec.category}] {rec.key}.", style="#4ade80")
            elif arg.startswith("search "):
                hits = self.memory.search(arg[7:])
                lines = [f"  [{m.category}] {m.key}: {m.value}" for m in hits]
                self._log_assistant("\n".join(lines) or "No matching memories.", style="#bae6fd")
            elif arg.startswith("del "):
                ok = self.memory.delete(arg[4:].strip())
                self._log_assistant("Deleted." if ok else "Memory key not found.", style="#4ade80" if ok else "#fbbf24")
            elif arg == "export":
                out_path = Path.home() / "jarvis_memory_export.json"
                self.memory.export_json(out_path)
                self._log_assistant(f"Exported memory to {out_path}", style="#4ade80")
            elif arg == "clear":
                approved = await self._request_approval(
                    "CLEAR CONVERSATION HISTORY", "Erase stored conversation log (memories stay intact)."
                )
                if approved:
                    self.memory.clear_conversations()
                    self._chat_context.clear()
                    self._log_assistant("Conversation history cleared.", style="#4ade80")
                else:
                    self._log_assistant("Cancelled.", style="#fbbf24")
            else:
                self._log_assistant("Usage: /memory [save k=v | search q | del k | export | clear]", style="#fbbf24")
        finally:
            self.tools.mark_done("memory")

    async def _handle_dev_cmd(self, arg: str) -> None:
        from jarvis.tools.dev import git_summary, inspect_project, run_project_tests, scaffold_project

        self._set_brain(AssistantState.EXECUTING)
        self.tools.set_state("developer", ToolState.RUNNING, "Dev")
        try:
            sub = arg.split()
            action = sub[0].lower() if sub else "inspect"
            if action == "inspect":
                info = await asyncio.to_thread(inspect_project, self.settings.workspace_root)
                self._log_assistant(info.to_summary(), style="#bae6fd")
            elif action == "test":
                self._log_tasks("Running project tests...", style="#38bdf8")
                ok, out = await asyncio.to_thread(run_project_tests, self.settings.workspace_root)
                self._log_assistant(f"Tests {'PASSED' if ok else 'FAILED'}:\n{out}", style="#4ade80" if ok else "#f87171")
            elif action == "git":
                out = await asyncio.to_thread(git_summary, self.settings.workspace_root)
                self._log_assistant(out, style="#bae6fd")
            elif action == "new" and len(sub) >= 3:
                tmpl, name = sub[1].lower(), sub[2]
                ok, msg = await asyncio.to_thread(scaffold_project, name, self.settings.workspace_root, tmpl)
                self._log_assistant(msg, style="#4ade80" if ok else "#f87171")
            else:
                self._log_assistant("Usage: /dev [inspect | test | git | new python|web <name>]", style="#fbbf24")
        finally:
            self.tools.mark_done("developer")
            self._set_brain(AssistantState.IDLE)

    async def _handle_workflow_cmd(self, arg: str) -> None:
        self.tools.set_state("automation", ToolState.RUNNING, "Workflow")
        try:
            if not arg or arg == "list":
                wfs = self.workflows.list_workflows()
                if not wfs:
                    self._log_assistant("No workflows saved. Try /workflow presets or /workflow save name=step1;step2", style="dim #7dd3fc")
                else:
                    lines = [f"  {k}: {' -> '.join(v)}" for k, v in wfs.items()]
                    self._log_assistant("Saved Workflows:\n" + "\n".join(lines), style="#bae6fd")
            elif arg == "presets":
                presets = {
                    "morning": ["daily briefing", "list pending reminders", "check my system RAM"],
                    "sys-audit": ["check my system RAM", "what's consuming my disk space", "list open windows"],
                    "code-review": ["/dev inspect", "/dev git", "/dev test"],
                    "deep-research": ["/search AI news", "/browser read"],
                }
                for name, steps in presets.items():
                    self.workflows.save_workflow(name, steps)
                self._log_assistant(f"Loaded {len(presets)} OpenUltron workflow presets: {', '.join(presets)}.", style="#4ade80")
            elif arg.startswith("save ") and "=" in arg:
                name, raw_steps = arg[5:].split("=", 1)
                steps = [s.strip() for s in raw_steps.split(";") if s.strip()]
                if name.strip() and steps:
                    self.workflows.save_workflow(name, steps)
                    self._log_assistant(f"Saved workflow '{name.strip()}' ({len(steps)} step(s)).", style="#4ade80")
                else:
                    self._log_assistant("Usage: /workflow save name=step1;step2", style="#fbbf24")
            elif arg.startswith("del "):
                ok = self.workflows.delete_workflow(arg[4:].strip())
                self._log_assistant("Workflow deleted." if ok else "Workflow not found.", style="#4ade80" if ok else "#fbbf24")
            elif arg.startswith("run "):
                name = arg[4:].strip().lower()
                steps = self.workflows.list_workflows().get(name)
                if not steps:
                    self._log_assistant(f"Workflow '{name}' not found.", style="#fbbf24")
                else:
                    self._log_tasks(f"Running workflow '{name}' ({len(steps)} steps)...", style="#38bdf8")
                    for st in steps:
                        await self._handle_prompt(st)
            else:
                self._log_assistant("Usage: /workflow [list | save name=s1;s2 | run name | del name]", style="#fbbf24")
        finally:
            self.tools.mark_done("automation")

    async def _handle_organize_cmd(self, arg: str) -> None:
        from jarvis.tools.files import apply_folder_organization, plan_folder_organization

        key = (arg or "downloads").strip().lower()
        folder = Path(self.settings.workspace_root) if key == "folder" else Path.home() / key.capitalize()
        self.tools.set_state("files", ToolState.RUNNING, "Organize")
        try:
            plan = await asyncio.to_thread(plan_folder_organization, folder)
            if not plan:
                self._log_assistant(f"No loose files need organizing in {folder}.", style="#7dd3fc")
                return
            preview = "\n".join(f"  {s.name} -> {d.parent.name}/{d.name}" for s, d in plan[:20])
            approved = await self._request_approval(
                f"Organize {len(plan)} file(s) in {folder}",
                preview,
            )
            if not approved:
                self._log_assistant("Organization cancelled.", style="#fbbf24")
                return
            moved, errs = await asyncio.to_thread(apply_folder_organization, plan)
            msg = f"Moved {moved} file(s) in {folder}." + (f"\nErrors: {'; '.join(errs)}" if errs else "")
            self._log_assistant(msg, style="#4ade80" if not errs else "#fbbf24")
        finally:
            self.tools.mark_done("files")

    async def _toggle_voice(self, force: bool | None = None) -> None:
        import os

        target = (not self.voice.listening) if force is None else force
        ok, msg = self.voice.set_listening(target)
        btn = self.query_one("#mic-btn", Button)
        btn.set_class(self.voice.listening, "active")
        self._log_activity(f"Voice: {msg}", style="#4ade80" if ok else "#fbbf24")
        self._log_assistant(msg, style="#4ade80" if ok else "#fbbf24")
        if self.voice.listening and self.voice.capabilities.stt_ready:
            if self.settings.tts_enabled:
                asyncio.create_task(self.voice.speak("JARVIS voice online."))
            if not self._voice_task or self._voice_task.done():
                self._voice_task = asyncio.create_task(self._voice_listen_loop())
        else:
            if self._voice_task and not self._voice_task.done():
                self._voice_task.cancel()
            await self.voice.stop_stt_worker()
            await self.voice.stop_kokoro_worker()
            self._set_brain(AssistantState.IDLE)

    async def _voice_listen_loop(self) -> None:
        import os

        try:
            self._set_brain(AssistantState.LISTENING)
            ok, status = await self.voice.ensure_stt_worker()
            if not ok:
                self._log_assistant(f"Voice STT unavailable: {status}", style="#fbbf24")
                self.voice.set_listening(False)
                self.query_one("#mic-btn", Button).remove_class("active")
                self._set_brain(AssistantState.IDLE)
                return
            self._log_activity(status, style="#4ade80")

            while self.voice.listening:
                # Wait if JARVIS is still speaking or a response is streaming (avoid mic echo)
                if self.voice.speaking or (self._current_worker_task and not self._current_worker_task.done()):
                    await asyncio.sleep(0.2)
                    continue
                self._set_brain(AssistantState.LISTENING)
                def _show_level(rms: float, threshold: float, speaking: bool) -> None:
                    ratio = min(1.0, rms / max(threshold * 2.0, 1.0))
                    bars = int(ratio * 8)
                    meter = "▓" * bars + "░" * (8 - bars)
                    tag = "SPEAKING" if speaking else ("WAKE" if self.settings.wake_word_enabled else "Listening")
                    self._set_stream_live(f"MIC [{meter}] {tag}...")
                self._set_stream_live("MIC [░░░░░░░░] Listening...")
                wav_path = await self.voice.record_utterance(
                    max_wait_s=10.0,
                    max_record_s=16.0,
                    silence_stop_s=1.3,
                    on_level=_show_level,
                )
                if not wav_path:
                    continue
                if self.settings.voice_id_enabled and self.voice_id.enrolled:
                    ok_id, score = await asyncio.to_thread(
                        self.voice_id.verify_wav, wav_path, self.settings.voice_id_threshold
                    )
                    if not ok_id:
                        self._log_activity(f"Voice ID rejected (score={score:.2f} < {self.settings.voice_id_threshold:.2f})", style="#fbbf24")
                        try:
                            os.unlink(wav_path)
                        except OSError:
                            pass
                        continue
                self._set_brain(AssistantState.THINKING, thinking=True)
                self._set_stream_live("MIC — Transcribing speech...")
                try:
                    ok_t, text = await self.voice.transcribe_wav(wav_path)
                finally:
                    try:
                        os.unlink(wav_path)
                    except OSError:
                        pass
                self._set_stream_live("", visible=False)
                if not ok_t:
                    self._log_activity(f"STT error: {text}", style="#f87171")
                    continue
                if not text or len(text.strip()) < 2:
                    continue
                self._log_activity(f"Voice heard [{self.voice.last_detected_lang.upper()}]: {text}", style="#4ade80")
                self._active_lang = self.voice.last_detected_lang
                if self.settings.wake_word_enabled:
                    matched, after = extract_wake_command(text)
                    if not matched:
                        self._log_activity("Wake word ignored (say 'Hey JARVIS ...')", style="dim #94a3b8")
                        continue
                    if not after:
                        if self.settings.tts_enabled:
                            await self.voice.speak("Yes, sir?")
                        continue
                    text = after
                low_t = text.lower().strip(" .!?")
                self.stop_flag.reset()
                if low_t in ("stop", "cancel", "jarvis stop"):
                    self.action_interrupt()
                    break
                # Wait for prompt execution inline so mic doesn't record JARVIS's own TTS
                await self._handle_prompt(text)
        except asyncio.CancelledError:
            pass
        finally:
            self._set_stream_live("", visible=False)
            await self.voice.stop_stt_worker()
            if not self.voice.listening:
                self._set_brain(AssistantState.IDLE)

    # ---------------- Core Execution Flows ----------------
    async def _run_shell_cmd(self, command: str) -> None:
        self._set_brain(AssistantState.EXECUTING)
        self.tools.set_state("system", ToolState.RUNNING, "Shell")
        self._log_activity(f"$ {command}", style="#38e8ff")
        res = await run_validated_command(
            command,
            cwd=self.settings.workspace_root,
            approver=self._request_approval,
        )
        self.tools.mark_done("system")
        if not res.allowed:
            self._log_assistant(f"Command blocked/denied: {res.stderr}", style="#fbbf24")
            self._set_brain(AssistantState.IDLE)
            return
        body = (res.stdout + ("\n" + res.stderr if res.stderr else "")).strip() or "(no output)"
        self._log_assistant(f"$ {command} [exit {res.returncode}]\n{body}", style="#d7f7ff")
        self.memory.log_task(f"!{command[:80]}", "done" if res.returncode == 0 else "failed", body[:200])
        self._set_brain(AssistantState.IDLE)

    async def _handle_pilot_cmd(self, arg: str) -> None:
        parts = arg.split(maxsplit=1)
        sub = parts[0].lower() if parts else "windows"
        rest = parts[1].strip() if len(parts) > 1 else ""
        self._set_brain(AssistantState.EXECUTING)
        self.tools.set_state("automation", ToolState.RUNNING, "Pilot")
        try:
            if sub == "windows":
                ok, out = await pilot_list_windows()
            elif sub == "elements":
                ok, out = await pilot_list_elements(rest)
            elif sub == "read":
                ok, out = await pilot_read_window(rest)
            elif sub == "click" and "::" in rest:
                app_q, target = rest.split("::", 1)
                ok, out = await pilot_click(app_q.strip(), target.strip(), approver=self._request_approval)
            elif sub == "type" and rest.count("::") >= 2:
                app_q, field_q, text_q = rest.split("::", 2)
                ok, out = await pilot_type(app_q.strip(), field_q.strip(), text_q.strip())
            else:
                ok, out = False, "Usage: /pilot [windows | elements <app> | click <app>::<btn> | type <app>::<field>::<text> | read <app>]"
            self._log_assistant(out, style="#bae6fd" if ok else "#f87171")
        finally:
            self.tools.mark_done("automation")
            self._set_brain(AssistantState.IDLE)

    async def _handle_screen_cmd(self, app_hint: str) -> None:
        self._set_brain(AssistantState.EXECUTING)
        self.tools.set_state("system", ToolState.RUNNING, "Screen")
        try:
            local_text = await describe_screen_local(app_hint)
            self._log_assistant(local_text, style="#bae6fd")
            if self.settings.tts_enabled:
                self._set_brain(AssistantState.SPEAKING)
                await self.voice.speak("Here is what I see on your screen.")
        finally:
            self.tools.mark_done("system")
            self._set_brain(AssistantState.IDLE)

    async def _handle_voice_enroll(self) -> None:
        import os

        self._log_assistant("Voice ID Enrollment: speak 3 short sentences when prompted (3s each).", style="bold #67e8f9")
        embeddings = []
        for idx in range(1, 4):
            prompt_line = ENROLL_LINES[idx - 1]
            self._set_brain(AssistantState.LISTENING)
            self._log_assistant(f"  [{idx}/3] Say: \"{prompt_line}\"", style="#7dd3fc")
            self._set_stream_live(f"VOICE ID [{idx}/3] — Speak now (3s)...")
            wav = await record_sample_wav(3.0)
            if not wav:
                self._log_assistant(f"Sample {idx} failed (mic unavailable).", style="#f87171")
                continue
            try:
                emb = await asyncio.to_thread(compute_speaker_embedding, wav)
                if emb is not None:
                    embeddings.append(emb)
                    self._log_activity(f"Voice ID sample {idx}/3 captured.", style="#4ade80")
                else:
                    self._log_assistant(f"Sample {idx} was too quiet — speak louder next time.", style="#fbbf24")
            finally:
                try:
                    os.unlink(wav)
                except OSError:
                    pass
        self._set_stream_live("", visible=False)
        self._set_brain(AssistantState.IDLE)
        if self.voice_id.save_embedding(embeddings):
            self.settings.voice_id_enabled = True
            save_settings(self.settings)
            self._log_assistant(
                f"Voice ID enrolled ({len(embeddings)}/3 samples) and locked locally to your voice!",
                style="#4ade80",
            )
        else:
            self._log_assistant("Voice ID enrollment failed — no usable speech captured.", style="#f87171")

    async def _handle_voice_verify(self) -> None:
        import os

        if not self.voice_id.enrolled:
            self._log_assistant("No voiceprint enrolled yet. Run /voice enroll first.", style="#fbbf24")
            return
        self._set_brain(AssistantState.LISTENING)
        self._set_stream_live("VOICE ID — Speak 3s to verify...")
        wav = await record_sample_wav(3.0)
        self._set_stream_live("", visible=False)
        self._set_brain(AssistantState.IDLE)
        if not wav:
            self._log_assistant("Verification failed (mic unavailable).", style="#f87171")
            return
        try:
            ok, score = await asyncio.to_thread(
                self.voice_id.verify_wav, wav, self.settings.voice_id_threshold
            )
            self._log_assistant(
                f"Voice ID: {'MATCH (authorized)' if ok else 'NO MATCH (ignored)'} — similarity {score:.3f} (threshold {self.settings.voice_id_threshold:.2f})",
                style="#4ade80" if ok else "#fbbf24",
            )
        finally:
            try:
                os.unlink(wav)
            except OSError:
                pass

    async def _handle_browser_cmd(self, arg: str) -> None:
        parts = arg.split(maxsplit=1)
        sub = parts[0].lower() if parts else "read"
        rest = parts[1].strip() if len(parts) > 1 else ""
        self._set_brain(AssistantState.EXECUTING)
        self.tools.set_state("browser", ToolState.RUNNING, sub[:10])
        try:
            if sub in ("open", "show"):
                if not rest:
                    self._log_assistant("Usage: /browser open|show <url>", style="#fbbf24")
                    return
                ok, out = await self.jarvis_browser.open(rest, headless=(sub == "open"))
            elif sub == "read":
                ok, out = await self.jarvis_browser.read()
            elif sub in ("links", "elements"):
                ok, out = await self.jarvis_browser.list_elements()
            elif sub == "click":
                ok, out = await self.jarvis_browser.click(rest)
            elif sub == "type":
                tp = rest.split(maxsplit=1)
                if len(tp) < 2:
                    self._log_assistant("Usage: /browser type <selector> <text>", style="#fbbf24")
                    return
                ok, out = await self.jarvis_browser.type_text(tp[0], tp[1])
            elif sub == "screenshot":
                ok, out = await self.jarvis_browser.screenshot()
            elif sub == "back":
                ok, out = await self.jarvis_browser.back()
            elif sub == "download":
                if not rest:
                    self._log_assistant("Usage: /browser download <url>", style="#fbbf24")
                    return
                approved = await self._request_approval(
                    f"Download file to ~/Downloads/jarvis", rest
                )
                if not approved:
                    self._log_assistant("Download cancelled.", style="#fbbf24")
                    return
                ok, out = await self.jarvis_browser.download_file(rest)
            elif sub == "close":
                await self.jarvis_browser.close()
                ok, out = True, "JARVIS Browser closed."
            else:
                ok, out = False, "Usage: /browser [open|show|read|links|click|type|screenshot|download|back|close]"
            self._log_assistant(out, style="#bae6fd" if ok else "#f87171")
        finally:
            self.tools.mark_done("browser", "Persistent" if self.jarvis_browser.is_open else "Ready")
            self._set_brain(AssistantState.IDLE)

    async def _handle_schedule_cmd(self, arg: str) -> None:
        from datetime import datetime

        if not arg or arg == "list":
            items = self.schedules.list_all()
            if not items:
                self._log_assistant("No schedules. Example: /schedule every 30m check my system RAM", style="dim #7dd3fc")
                return
            lines = [
                f"  #{it.id} [every {it.interval_s}s, next {datetime.fromtimestamp(it.next_run_ts).strftime('%H:%M')}] {it.command}"
                for it in items
            ]
            self._log_assistant("Recurring Schedules:\n" + "\n".join(lines), style="#bae6fd")
            return
        if arg.startswith("del "):
            try:
                ok = self.schedules.delete(int(arg[4:].strip().lstrip("#")))
                self._log_assistant("Schedule deleted." if ok else "Schedule not found.", style="#4ade80" if ok else "#fbbf24")
            except ValueError:
                self._log_assistant("Usage: /schedule del <id>", style="#fbbf24")
            return
        parsed = parse_schedule_spec(arg)
        if not parsed:
            self._log_assistant("Usage: /schedule every 30m <cmd>  OR  /schedule daily 07:30 <cmd>", style="#fbbf24")
            return
        interval_s, command = parsed
        due = None
        if arg.lower().startswith("daily "):
            hh, mm = arg.split()[1].split(":")
            due = next_daily_ts(int(hh), int(mm))
        item = self.schedules.add(command[:30], interval_s, command, next_run_ts=due)
        self._log_assistant(f"Schedule #{item.id} added (every {item.interval_s}s): {item.command}", style="#4ade80")

    async def _handle_remind_cmd(self, arg: str) -> None:
        from datetime import datetime

        if not arg or arg == "list":
            items = self.reminders.list_pending()
            if not items:
                self._log_assistant("No pending reminders. Example: /remind in 10m drink water", style="dim #7dd3fc")
                return
            lines = [
                f"  #{r.id} [{datetime.fromtimestamp(r.due_ts).strftime('%Y-%m-%d %H:%M')}] {r.message}"
                for r in items
            ]
            self._log_assistant("Pending Reminders:\n" + "\n".join(lines), style="#bae6fd")
            return
        if arg.startswith("del "):
            try:
                ok = self.reminders.delete(int(arg[4:].strip().lstrip("#")))
                self._log_assistant("Reminder deleted." if ok else "Reminder not found.", style="#4ade80" if ok else "#fbbf24")
            except ValueError:
                self._log_assistant("Usage: /remind del <id>", style="#fbbf24")
            return
        parsed = parse_reminder_text(arg)
        if not parsed:
            self._log_assistant("Could not parse time. Try: /remind in 10m call mom  OR  /remind at 19:30 dinner", style="#fbbf24")
            return
        msg, due_ts = parsed
        rem = self.reminders.add(msg, due_ts)
        due_str = datetime.fromtimestamp(due_ts).strftime("%H:%M")
        self._log_assistant(f"Reminder #{rem.id} set for {due_str}: {rem.message}", style="#4ade80")

    async def _handle_weather_cmd(self, city: str) -> None:
        self.tools.set_state("research", ToolState.RUNNING, "Weather")
        out = await get_weather(city)
        self.tools.mark_done("research")
        self._log_assistant(out, style="#bae6fd")
        if self.settings.tts_enabled:
            self._set_brain(AssistantState.SPEAKING)
            await self.voice.speak(out)
            self._set_brain(AssistantState.IDLE)

    async def _handle_briefing_cmd(self, city: str) -> None:
        self.tools.set_state("research", ToolState.RUNNING, "Briefing")
        pending = len(self.reminders.list_pending())
        out = await build_briefing(city, pending_reminders=pending)
        self.tools.mark_done("research")
        self._log_assistant(out, style="#bae6fd")
        if self.settings.tts_enabled:
            self._set_brain(AssistantState.SPEAKING)
            await self.voice.speak(out)
            self._set_brain(AssistantState.IDLE)

    async def _run_browse_url(self, url: str) -> None:
        from jarvis.tools.browser import browse_webpage

        self._set_brain(AssistantState.EXECUTING)
        self.tools.set_state("browser", ToolState.RUNNING, "Chromium")
        self._log_tasks(f"Rendering {url} in Playwright Chromium...", style="#38bdf8")
        ok, out = await browse_webpage(url, max_chars=3000)
        self.tools.mark_done("browser", "Chromium" if ok else "Error")
        self._log_assistant(out, style="#bae6fd" if ok else "#f87171")
        self._set_brain(AssistantState.IDLE)

    async def _run_web_search(self, query: str) -> None:
        self._set_brain(AssistantState.EXECUTING)
        self.tools.set_state("research", ToolState.RUNNING, "Searching")
        self._log_tasks(f"Researching: {query}", style="#38bdf8")
        hits = await web_search(query, max_results=5)
        self.tools.mark_done("research")
        if not hits:
            self._log_assistant("No search results returned (network/rate-limit).", style="#fbbf24")
        else:
            out = "\n\n".join(f"• {h.title}\n  {h.url}\n  {h.snippet}" for h in hits)
            self._log_assistant(f"Web Search — {query}\n\n{out}", style="#bae6fd")
        self._set_brain(AssistantState.IDLE)

    async def _run_agent_goal(self, goal: str) -> None:
        self._set_brain(AssistantState.THINKING, thinking=True)
        self._log_tasks(f"Goal: {goal}\nPlanning steps...", style="bold #67e8f9")
        plan = await self._agent.create_plan(goal)
        for s in plan.steps:
            self._log_tasks(f"  {s.index}. [{s.action}] {s.title}", style="#7dd3fc")
        self._set_brain(AssistantState.EXECUTING)
        done = await self._agent.run_plan(plan)
        summary_lines = []
        for s in done.steps:
            mark = "✓" if s.status == StepStatus.DONE else ("×" if s.status == StepStatus.FAILED else "○")
            summary_lines.append(f"{mark} {s.title}\n{s.result[:600]}")
        self._log_assistant(f"Task '{goal}' — {done.status.upper()}\n\n" + "\n\n".join(summary_lines), style="#d7f7ff")
        self.memory.log_task(goal, done.status, f"{len(done.steps)} steps")
        if self.settings.tts_enabled:
            self._set_brain(AssistantState.SPEAKING)
            done_n = sum(1 for s in done.steps if s.status == StepStatus.DONE)
            spoken = f"Task {done.status}. Completed {done_n} of {len(done.steps)} steps."
            await self.voice.speak(spoken)
        self._set_brain(AssistantState.IDLE)

    async def _handle_prompt(self, prompt: str) -> None:
        self._log_assistant(f"You > {prompt}", style="bold #67e8f9")
        self.memory.log_message("user", prompt)

        # 1. Fast local Linux quick actions & OpenUltron-style intents
        low_p = prompt.lower().strip()
        if low_p.startswith("remind me "):
            await self._handle_remind_cmd(prompt[10:].strip())
            return
        if "weather" in low_p:
            await self._handle_weather_cmd("")
            return
        if "what's on my screen" in low_p or "what is on my screen" in low_p:
            await self._handle_screen_cmd("")
            return
        if "open windows" in low_p or "list windows" in low_p:
            await self._handle_pilot_cmd("windows")
            return
        if "morning briefing" in low_p or "daily briefing" in low_p:
            await self._handle_briefing_cmd("")
            return

        quick = await try_quick_action(prompt, workspace_root=self.settings.workspace_root)
        if quick.handled:
            self._set_brain(AssistantState.EXECUTING)
            self.tools.set_state(quick.tool_key, ToolState.RUNNING, quick.summary[:10])
            self._log_tasks(f"Quick Action: {quick.summary}", style="#4ade80")
            self._log_activity(f"[{quick.tool_key.upper()}] {quick.summary}", style="#4ade80")
            self._log_assistant(quick.output, style="#d7f7ff")
            self.tools.mark_done(quick.tool_key)
            self.memory.log_task(quick.summary, "done", quick.output[:200])
            if self.settings.tts_enabled:
                self._set_brain(AssistantState.SPEAKING)
                await self.voice.speak(quick.output.splitlines()[0][:240])
            self._set_brain(AssistantState.IDLE)
            return

        # 2. True OpenUltron-style autonomous execution for action/task instructions!
        if needs_agent_execution(prompt):
            await self._run_agent_goal(prompt)
            return

        # 3. Hybrid AI streaming conversation (local qwen3.5:0.8b / cloud NIMEngine)
        kind = classify_task(prompt)
        self._set_brain(AssistantState.THINKING, thinking=True)
        self._set_stream_live("JARVIS > Thinking...")
        self._log_tasks(f"Intent: {kind.value}\nRouting to AI engine...", style="#60a5fa")

        # Auto-detect language for typed text (when /lang auto)
        detected = detect_language(prompt) if self.settings.language == "auto" else self.settings.language
        self._active_lang = detected
        if detected != "en":
            self._log_activity(f"Language detected: {language_label(detected)} [{detected.upper()}]", style="#38bdf8")

        # Include compact memory context, active persona & matched language instruction
        mems = self.memory.search(prompt, limit=3)
        sys_prompt = _PERSONA_PROMPTS.get(self.settings.persona, _SYSTEM_PROMPT) + language_instruction(detected)
        if mems:
            mem_lines = "; ".join(f"{m.key}={m.value}" for m in mems)
            sys_prompt += f"\nRelevant user memory: {mem_lines}"

        # Scrub API keys, OTP codes, and card numbers before sending to cloud AI
        safe_prompt = redact_secrets(prompt)
        msgs = [ChatMessage(role="system", content=sys_prompt)]
        msgs.extend(self._chat_context[-8:])
        msgs.append(ChatMessage(role="user", content=safe_prompt))

        text_parts: list[str] = []
        reason_parts: list[str] = []
        first_token = True
        last_flush = asyncio.get_running_loop().time()
        try:
            async for chunk in self.router.stream_chat(msgs, task_kind=kind, max_tokens=1024):
                if self.stop_flag.tripped:
                    break
                if first_token:
                    first_token = False
                    self._set_brain(AssistantState.SPEAKING)
                    self._log_activity(f"Stream: {chunk.provider}/{chunk.model}", style="#38e8ff")
                if chunk.reasoning:
                    reason_parts.append(chunk.reasoning)
                if chunk.text:
                    text_parts.append(chunk.text)
                now = asyncio.get_running_loop().time()
                if now - last_flush >= 0.08:
                    preview = "".join(text_parts) or "Thinking..."
                    self._set_stream_live(f"JARVIS > {preview}")
                    last_flush = now
        finally:
            self._set_stream_live("", visible=False)

        reply = ("".join(text_parts) or "".join(reason_parts)).strip() or "(empty response)"
        if reason_parts:
            self._log_tasks("Reasoning:\n" + "".join(reason_parts).strip()[:500], style="dim #93c5fd")
        self._log_assistant(f"JARVIS > {reply}", style="#e0faff")
        self.memory.log_message("assistant", reply, model=self.router.last_model)
        self._chat_context.append(ChatMessage(role="user", content=prompt))
        self._chat_context.append(ChatMessage(role="assistant", content=reply))
        self._chat_context = self._chat_context[-16:]

        if self.settings.tts_enabled:
            self._set_brain(AssistantState.SPEAKING)
            await self.voice.speak(reply)
        self._set_brain(AssistantState.IDLE)
