"""Linux screen inspection ('What's on my screen?') — local-first via AT-SPI2 + optional screenshot."""

from __future__ import annotations

import shutil
import subprocess
import time
from pathlib import Path

from jarvis.config import DATA_DIR, ensure_dirs
from jarvis.tools.linux_pilot import pilot_list_windows, pilot_read_window

SCREENSHOTS_DIR = DATA_DIR / "screen_captures"


def capture_screen_file() -> tuple[bool, str]:
    """Attempt local screenshot capture on Ubuntu Wayland/X11."""
    ensure_dirs()
    SCREENSHOTS_DIR.mkdir(parents=True, exist_ok=True)
    out = SCREENSHOTS_DIR / f"screen_{int(time.time())}.png"

    for cmd in (
        ["gnome-screenshot", "-f", str(out)],
        ["grim", str(out)],
        ["scrot", str(out)],
        ["import", "-window", "root", str(out)],
    ):
        if shutil.which(cmd[0]):
            try:
                r = subprocess.run(cmd, capture_output=True, text=True, timeout=8)
                if r.returncode == 0 and out.is_file() and out.stat().st_size > 1000:
                    return True, str(out)
            except Exception:
                continue
    return False, "No screenshot tool (gnome-screenshot/grim/scrot) installed."


async def describe_screen_local(app_hint: str = "") -> str:
    """Private 100% local screen summary using AT-SPI2 (never sends pixels to the cloud)."""
    ok_w, wins = await pilot_list_windows()
    ok_t, text = await pilot_read_window(app_hint, max_chars=2200)
    parts = [wins if ok_w else f"Windows: {wins}"]
    if ok_t:
        parts.append("")
        parts.append(text)
    return "\n".join(parts)
