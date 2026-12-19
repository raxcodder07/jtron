"""Global `jarvis` CLI entrypoint supporting TUI launch and diagnostics."""

from __future__ import annotations

import argparse
import asyncio
import shutil
import sys

from rich.console import Console
from rich.table import Table

from jarvis import __version__
from jarvis.ai.router import ModelRouter
from jarvis.config import (
    CONFIG_PATH,
    MEMORY_DB_PATH,
    load_nvidia_api_key,
    load_settings,
    reset_settings,
    save_api_key,
    save_settings,
)
from jarvis.oj_bridge import OpenJarvisMemoryBridge, get_openjarvis_version, sync_nim_env
from jarvis.tools.browser import playwright_available
from jarvis.tools.system import get_system_snapshot
from jarvis.voice.pipeline import detect_voice_capabilities

console = Console()


async def _run_doctor() -> int:
    settings = load_settings()
    router = ModelRouter(settings)
    snap = get_system_snapshot()
    cloud, local = await router.refresh_health()
    voice_caps = detect_voice_capabilities(settings)

    table = Table(title=f"JARVIS v{__version__} Diagnostics", border_style="cyan")
    table.add_column("Check", style="bold cyan")
    table.add_column("Status")
    table.add_column("Details")

    table.add_row(
        "System",
        "[green]OK[/green]",
        f"CPU {snap.cpu_percent:.0f}% | RAM {snap.ram_used_gb}/{snap.ram_total_gb} GiB | Disk {snap.disk_used_gb}/{snap.disk_total_gb} GiB",
    )
    table.add_row(
        "Network",
        "[green]ONLINE[/green]" if snap.net_online else "[yellow]OFFLINE[/yellow]",
        "TCP 1.1.1.1:443 reachability",
    )
    key_present = bool(load_nvidia_api_key())
    table.add_row(
        "OpenJarvis Core",
        "[green]ACTIVE[/green]",
        f"v{get_openjarvis_version().split('+')[0]} (NIMEngine + OllamaEngine + EventBus + Security)",
    )
    table.add_row(
        "OpenJarvis Memory",
        "[green]OK[/green]",
        f"{OpenJarvisMemoryBridge().count()} facts in LocalFactStore (analytics off)",
    )
    table.add_row(
        "NVIDIA_API_KEY",
        "[green]FOUND[/green]" if key_present else "[red]MISSING[/red]",
        "Bridged -> NIM_API_KEY in-memory (never printed)",
    )
    table.add_row(
        "NVIDIA NIM API",
        "[green]ONLINE[/green]" if cloud.available else "[yellow]OFFLINE[/yellow]",
        f"{cloud.model_count} models, {cloud.latency_ms} ms" if cloud.available else cloud.error,
    )
    table.add_row(
        "Ollama Local API",
        "[green]ONLINE[/green]" if local.available else "[dim]OFFLINE[/dim]",
        f"{local.model_count} models, {local.latency_ms} ms" if local.available else f"Optional ({settings.ollama_base_url})",
    )
    table.add_row("Voice / Audio", "[green]READY[/green]" if voice_caps.tts_bin else "[yellow]PARTIAL[/yellow]", voice_caps.summary())
    table.add_row(
        "Browser Tools",
        "[green]OK[/green]",
        "Playwright + HTTP" if playwright_available() else "HTTP/DuckDuckGo + xdg-open",
    )
    table.add_row("Memory DB", "[green]OK[/green]", str(MEMORY_DB_PATH))
    table.add_row("Config File", "[green]OK[/green]", str(CONFIG_PATH))
    table.add_row("Global `jarvis`", "[green]OK[/green]" if shutil.which("jarvis") else "[yellow]NOT IN PATH[/yellow]", shutil.which("jarvis") or "Add ~/.local/bin to PATH")

    console.print(table)
    return 0 if (cloud.available or local.available) else 1


async def _list_models() -> int:
    settings = load_settings()
    router = ModelRouter(settings)
    models = await router.list_all_models(refresh=True)
    if not models:
        console.print("[yellow]No models returned. Check NVIDIA_API_KEY, network, or Ollama.[/yellow]")
        return 1
    table = Table(title="Available AI Models", border_style="cyan")
    table.add_column("Provider", style="bold cyan")
    table.add_column("Model ID")
    table.add_column("Role / Notes", style="green")
    for m in models:
        table.add_row(m.provider, m.id, m.recommended_role or "-")
    console.print(table)
    console.print(f"[dim]Defaults: reasoning={settings.reasoning_model} | coding={settings.coding_model} | fast={settings.fast_model} | local={settings.ollama_model}[/dim]")
    return 0


def _prompt_api_key_if_missing(*, force: bool = False) -> bool:
    """Securely prompt the user for NVIDIA_API_KEY (hidden input, never echoed or logged)."""
    import getpass

    existing = load_nvidia_api_key()
    if existing and not force:
        return True
    if not sys.stdin.isatty():
        return bool(existing)
    console.print("[bold cyan]JTRON First-Run API Key Setup[/bold cyan]")
    prompt = (
        "Enter your NVIDIA_API_KEY (hidden; Enter to keep existing): "
        if existing
        else "Enter your NVIDIA_API_KEY (hidden; Enter to skip & use offline Ollama): "
    )
    entered = getpass.getpass(prompt).strip()
    if not entered:
        return bool(existing)
    dest = save_api_key("NVIDIA_API_KEY", entered)
    console.print(f"[green]Saved NVIDIA_API_KEY securely to {dest} (never echoed or committed).[/green]")
    return True


def _run_setup() -> int:
    settings = load_settings()
    console.print("[bold cyan]JTRON Interactive Setup[/bold cyan]")
    key_ok = _prompt_api_key_if_missing(force=True)
    console.print(f"NVIDIA_API_KEY configured: {'[green]YES[/green]' if key_ok else '[yellow]NO (offline mode)[/yellow]'}")

    choice = input(f"Routing mode [{settings.routing_mode}] (hybrid/cloud/local): ").strip().lower()
    if choice in ("hybrid", "cloud", "local"):
        settings.routing_mode = choice  # type: ignore[assignment]

    ollama_url = input(f"Ollama API URL [{settings.ollama_base_url}]: ").strip()
    if ollama_url:
        settings.ollama_base_url = ollama_url

    save_settings(settings)
    console.print(f"[green]Saved settings to {CONFIG_PATH}[/green]")
    if not shutil.which("ollama"):
        console.print(
            "[dim]Tip: Ollama is optional for offline fallback:\n"
            "  https://ollama.com/download  ->  ollama pull qwen3.5:0.8b[/dim]"
        )
    return 0


def _run_reset() -> int:
    confirm = input(f"Reset JARVIS settings at {CONFIG_PATH} to defaults? [y/N]: ").strip().lower()
    if confirm in ("y", "yes"):
        reset_settings()
        console.print("[green]Settings reset to defaults.[/green]")
        return 0
    console.print("[dim]Cancelled.[/dim]")
    return 0


def _show_status() -> int:
    import urllib.request
    import json as _json

    try:
        with urllib.request.urlopen("http://127.0.0.1:8765/v1/jarvis/status", timeout=2.0) as resp:
            data = _json.loads(resp.read().decode("utf-8"))
        table = Table(title=f"JARVIS v{__version__} Live Backend Status", border_style="cyan")
        table.add_column("Field", style="bold cyan")
        table.add_column("Value")
        for k in ("state", "state_detail", "cpu_percent", "ram_used_gb", "ram_total_gb", "disk_percent", "net_online", "provider", "model", "ollama_available", "open_tasks", "pending_reminders", "pending_approvals", "safe_mode"):
            table.add_row(k, str(data.get(k)))
        console.print(table)
        return 0
    except Exception:
        snap = get_system_snapshot(check_network=False)
        console.print("[yellow]Unified backend is not currently running.[/yellow]")
        console.print(f"System: CPU {snap.cpu_percent:.0f}% | RAM {snap.ram_used_gb}/{snap.ram_total_gb} GiB | Disk {snap.disk_percent:.0f}%")
        console.print("Start with: [cyan]jarvis[/cyan] (HUD + backend) or [cyan]jarvis --terminal[/cyan] (TUI).")
        return 0


def _show_logs(lines: int = 40) -> int:
    from jarvis.config import LOG_PATH
    from jarvis.safety import ActionLog

    if LOG_PATH.is_file():
        content = LOG_PATH.read_text(encoding="utf-8", errors="ignore").splitlines()[-lines:]
        console.print("[bold cyan]--- jarvis.log ---[/bold cyan]")
        for line in content:
            console.print(line)
    else:
        console.print(f"[dim]No log file yet at {LOG_PATH}[/dim]")
    rows = ActionLog().recent(15)
    if rows:
        console.print("[bold cyan]--- Recent Action Audit ---[/bold cyan]")
        for r in rows:
            console.print(f"[{r['permission']}] {r['tool']}: {r['result_preview'][:100]}")
    return 0


def _open_hud_window(url: str) -> subprocess.Popen | None:
    """Open the localhost Neural Orb HUD in an isolated app-mode window (fallback: browser)."""
    import subprocess
    import webbrowser

    for browser in ("chromium", "google-chrome", "chromium-browser"):
        exe = shutil.which(browser)
        if exe:
            try:
                return subprocess.Popen(
                    [exe, f"--app={url}", "--window-size=1280,800"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
            except OSError:
                pass
    webbrowser.open(url)
    return None


def _run_hud(*, safe_mode: bool = False) -> int:
    import os
    import time
    from jarvis.backend import DEFAULT_PORT, JarvisBackendCore, UnifiedBackendServer

    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        console.print("[yellow]No graphical display detected — launching terminal TUI instead.[/yellow]")
        from jarvis.ui.app import JarvisApp

        JarvisApp().run()
        return 0

    core = JarvisBackendCore(safe_mode=safe_mode)
    server = UnifiedBackendServer(core, port=DEFAULT_PORT)
    ok, msg = server.start()
    if not ok:
        console.print(f"[yellow]{msg}[/yellow]")
        if "Address already in use" in msg:
            hud_url = f"http://127.0.0.1:{DEFAULT_PORT}/hud"
            console.print(f"[green]Connecting to existing JARVIS backend at {hud_url}[/green]")
            _open_hud_window(hud_url)
            return 0
        return 1

    hud_url = server.url("/hud")
    console.print(f"[bold cyan]{msg}[/bold cyan]")
    console.print(f"Neural Orb HUD: [green]{hud_url}[/green]")
    console.print("[dim]Press Ctrl+C to stop JARVIS gracefully (or run `jarvis --stop`).[/dim]")
    _open_hud_window(hud_url)
    try:
        while True:
            time.sleep(1.0)
    except KeyboardInterrupt:
        console.print("\n[cyan]Shutting down JARVIS gracefully...[/cyan]")
    finally:
        server.stop()
        core.close()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="jtron",
        description="JTRON — Cross-platform AI Personal Assistant with Neural Orb HUD (Linux & Windows)",
        epilog="Subcommands: doctor | setup | models | status | logs | oj <args>",
    )
    parser.add_argument("command", nargs="?", choices=["doctor", "setup", "models", "status", "logs"], help="Optional subcommand")
    parser.add_argument("--version", action="version", version=f"JARVIS {__version__}")
    parser.add_argument("--setup", action="store_true", help="Configure environment and AI routing")
    parser.add_argument("--doctor", action="store_true", help="Run full system and AI diagnostics")
    parser.add_argument("--models", action="store_true", help="List available cloud and local AI models")
    parser.add_argument("--terminal", action="store_true", help="Launch terminal-only TUI interface")
    parser.add_argument("--hud", action="store_true", help="Launch cinematic Neural Orb Visual HUD")
    parser.add_argument("--voice", action="store_true", help="Launch with voice mode enabled")
    parser.add_argument("--text", action="store_true", help="Launch in text-only mode")
    parser.add_argument("--safe-mode", action="store_true", help="Disable autonomous coding/browser/automation tools")
    parser.add_argument("--stop", action="store_true", help="Stop running JARVIS backend service")
    parser.add_argument("--reset", action="store_true", help="Reset application settings with confirmation")
    return parser


def main(argv: list[str] | None = None) -> None:
    raw_args = list(sys.argv[1:] if argv is None else argv)
    # Pass `jarvis oj <args...>` directly to official OpenJarvis CLI
    if raw_args and raw_args[0] == "oj":
        sync_nim_env()
        from openjarvis.cli import main as oj_main

        sys.argv = ["openjarvis", *raw_args[1:]]
        oj_main()
        return

    parser = build_parser()
    args = parser.parse_args(raw_args)

    if args.stop:
        from jarvis.backend import stop_running_backend

        ok, msg = stop_running_backend()
        console.print(f"[{'green' if ok else 'red'}]{msg}[/]")
        sys.exit(0 if ok else 1)
    if args.doctor or args.command == "doctor":
        sys.exit(asyncio.run(_run_doctor()))
    if args.models or args.command == "models":
        sys.exit(asyncio.run(_list_models()))
    if args.setup or args.command == "setup":
        sys.exit(_run_setup())
    if args.command == "status":
        sys.exit(_show_status())
    if args.command == "logs":
        sys.exit(_show_logs())
    if args.reset:
        sys.exit(_run_reset())

    if args.hud and not args.terminal:
        _prompt_api_key_if_missing(force=False)
        sys.exit(_run_hud(safe_mode=args.safe_mode))

    # Default or --terminal / --voice / --text: prompt for API key on first interactive run
    if not args.terminal and not args.voice and not args.text and not args.hud:
        _prompt_api_key_if_missing(force=False)
        sys.exit(_run_hud(safe_mode=args.safe_mode))

    from jarvis.ui.app import JarvisApp

    app = JarvisApp(voice_mode=args.voice, text_only=args.text)
    app.run()


if __name__ == "__main__":
    main()
