"""Native Linux system monitoring, process/service inspection, and app launcher."""

from __future__ import annotations

import shutil
import socket
import subprocess
from dataclasses import dataclass

import psutil


@dataclass(slots=True)
class SystemSnapshot:
    cpu_percent: float
    ram_used_gb: float
    ram_total_gb: float
    ram_percent: float
    disk_used_gb: float
    disk_total_gb: float
    disk_percent: float
    net_online: bool
    load_avg: tuple[float, float, float]


def get_system_snapshot(*, check_network: bool = True) -> SystemSnapshot:
    mem = psutil.virtual_memory()
    disk = psutil.disk_usage("/")
    try:
        load = psutil.getloadavg()
    except (AttributeError, OSError):
        load = (0.0, 0.0, 0.0)
    return SystemSnapshot(
        cpu_percent=psutil.cpu_percent(interval=None),
        ram_used_gb=round(mem.used / (1024**3), 2),
        ram_total_gb=round(mem.total / (1024**3), 2),
        ram_percent=mem.percent,
        disk_used_gb=round(disk.used / (1024**3), 1),
        disk_total_gb=round(disk.total / (1024**3), 1),
        disk_percent=disk.percent,
        net_online=check_network_quick() if check_network else True,
        load_avg=load,
    )


def check_network_quick(timeout: float = 0.6) -> bool:
    """Fast non-blocking-style TCP reachability check without spawning curl."""
    try:
        with socket.create_connection(("1.1.1.1", 443), timeout=timeout):
            return True
    except OSError:
        return False


def format_system_report() -> str:
    snap = get_system_snapshot()
    procs = top_processes(8)
    lines = [
        f"CPU:    {snap.cpu_percent:.1f}% (load {snap.load_avg[0]:.2f}, {snap.load_avg[1]:.2f}, {snap.load_avg[2]:.2f})",
        f"RAM:    {snap.ram_used_gb:.2f} / {snap.ram_total_gb:.2f} GiB ({snap.ram_percent:.1f}%)",
        f"Disk /: {snap.disk_used_gb:.1f} / {snap.disk_total_gb:.1f} GiB ({snap.disk_percent:.1f}%)",
        f"Net:    {'ONLINE' if snap.net_online else 'OFFLINE'}",
        "",
        "Top Processes by RAM:",
    ]
    for p in procs:
        lines.append(f"  PID {p['pid']:>6}  {p['mem_mb']:>6.1f} MB  {p['cpu']:>5.1f}%  {p['name']}")
    return "\n".join(lines)


def top_processes(limit: int = 10) -> list[dict]:
    items: list[dict] = []
    for proc in psutil.process_iter(["pid", "name", "memory_info", "cpu_percent"]):
        try:
            info = proc.info
            mem_info = info.get("memory_info")
            mem_mb = (mem_info.rss / (1024**2)) if mem_info else 0.0
            items.append(
                {
                    "pid": info["pid"],
                    "name": info.get("name") or "?",
                    "mem_mb": round(mem_mb, 1),
                    "cpu": info.get("cpu_percent") or 0.0,
                }
            )
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    items.sort(key=lambda x: x["mem_mb"], reverse=True)
    return items[:limit]


def failed_services() -> str:
    if not shutil.which("systemctl"):
        return "systemctl not available on this system."
    try:
        res = subprocess.run(
            ["systemctl", "--failed", "--no-pager", "--no-legend"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        out = res.stdout.strip()
        return out if out else "No failed systemd units."
    except Exception as exc:
        return f"Service check failed: {exc}"


_APP_ALIASES: dict[str, list[str]] = {
    "firefox": ["firefox"],
    "chrome": ["google-chrome", "chromium", "chromium-browser"],
    "browser": ["firefox", "google-chrome", "chromium"],
    "vscode": ["code"],
    "vs code": ["code"],
    "code": ["code"],
    "files": ["nautilus", "thunar", "dolphin"],
    "file manager": ["nautilus", "thunar", "dolphin"],
    "terminal": ["gnome-terminal", "ptyxis", "konsole", "xterm"],
    "settings": ["gnome-control-center"],
    "calculator": ["gnome-calculator", "kcalc"],
    "editor": ["gnome-text-editor", "gedit", "nano"],
}


def launch_application(name: str) -> tuple[bool, str]:
    """Launch a whitelisted/known desktop application safely without shell=True."""
    key = name.strip().lower()
    candidates = _APP_ALIASES.get(key, [key])
    for binary in candidates:
        resolved = shutil.which(binary)
        if resolved:
            try:
                subprocess.Popen(
                    [resolved],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
                return True, f"Launched {binary} ({resolved})."
            except Exception as exc:
                return False, f"Failed to launch {binary}: {exc}"
    return False, f"Application '{name}' is not installed or not in PATH."
