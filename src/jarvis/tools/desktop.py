"""Instant 0.1s Linux desktop controls (PipeWire volume, MPRIS media, lock, time, safe math, clipboard)."""

from __future__ import annotations

import ast
import operator
import re
import shutil
import subprocess
from datetime import datetime

_ALLOWED_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
    ast.USub: operator.neg,
    ast.UAdd: operator.pos,
}


def safe_calculate(expr: str) -> tuple[bool, str]:
    """Safely evaluate simple arithmetic using Python AST (never uses eval())."""
    cleaned = expr.strip().replace("^", "**").replace("×", "*").replace("÷", "/")
    cleaned = re.sub(r"[^0-9+\-*/().%\s]", "", cleaned).strip()
    if not cleaned:
        return False, "No arithmetic expression found."
    try:
        tree = ast.parse(cleaned, mode="eval")

        def _eval(node: ast.AST) -> float:
            if isinstance(node, ast.Expression):
                return _eval(node.body)
            if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
                return float(node.value)
            if isinstance(node, ast.BinOp) and type(node.op) in _ALLOWED_OPS:
                left, right = _eval(node.left), _eval(node.right)
                if isinstance(node.op, ast.Pow) and abs(right) > 100:
                    raise ValueError("Exponent too large")
                return _ALLOWED_OPS[type(node.op)](left, right)
            if isinstance(node, ast.UnaryOp) and type(node.op) in _ALLOWED_OPS:
                return _ALLOWED_OPS[type(node.op)](_eval(node.operand))
            raise ValueError("Unsupported expression")

        val = _eval(tree)
        formatted = str(int(val)) if val == int(val) and abs(val) < 1e15 else f"{val:.6g}"
        return True, f"{cleaned} = {formatted}"
    except Exception as exc:
        return False, f"Calculation error: {exc}"


def get_time_date() -> str:
    now = datetime.now()
    return f"Current time: {now.strftime('%I:%M %p')} on {now.strftime('%A, %B %d, %Y')}."


def volume_control(action: str, percent: int | None = None) -> tuple[bool, str]:
    """Control system audio volume using PipeWire `wpctl` (no sudo)."""
    if not shutil.which("wpctl"):
        return False, "wpctl not available on this system."
    sink = "@DEFAULT_AUDIO_SINK@"
    try:
        if action == "status":
            r = subprocess.run(["wpctl", "get-volume", sink], capture_output=True, text=True, timeout=3)
            return r.returncode == 0, r.stdout.strip() or r.stderr.strip()
        if action == "mute":
            r = subprocess.run(["wpctl", "set-mute", sink, "1"], capture_output=True, text=True, timeout=3)
            return r.returncode == 0, "Audio muted."
        if action == "unmute":
            r = subprocess.run(["wpctl", "set-mute", sink, "0"], capture_output=True, text=True, timeout=3)
            return r.returncode == 0, "Audio unmuted."
        if action == "up":
            r = subprocess.run(["wpctl", "set-volume", "-l", "1.0", sink, "10%+"], capture_output=True, text=True, timeout=3)
            return r.returncode == 0, "Volume increased by 10%."
        if action == "down":
            r = subprocess.run(["wpctl", "set-volume", sink, "10%-"], capture_output=True, text=True, timeout=3)
            return r.returncode == 0, "Volume decreased by 10%."
        if action == "set" and percent is not None:
            clamped = max(0, min(100, percent))
            r = subprocess.run(["wpctl", "set-volume", sink, f"{clamped}%"], capture_output=True, text=True, timeout=3)
            return r.returncode == 0, f"Volume set to {clamped}%."
        return False, "Unsupported volume action."
    except Exception as exc:
        return False, f"Volume control error: {exc}"


def media_control(action: str) -> tuple[bool, str]:
    """Control MPRIS media players (Firefox/Chrome/Spotify/VLC) via gdbus."""
    method_map = {
        "play_pause": "PlayPause",
        "next": "Next",
        "previous": "Previous",
        "prev": "Previous",
        "stop": "Stop",
    }
    method = method_map.get(action)
    if not method:
        return False, "Unsupported media action."
    if shutil.which("playerctl"):
        pc_map = {"play_pause": "play-pause", "next": "next", "previous": "previous", "prev": "previous", "stop": "stop"}
        r = subprocess.run(["playerctl", pc_map[action]], capture_output=True, text=True, timeout=3)
        return r.returncode == 0, f"Media: {action}" if r.returncode == 0 else "No active media player."
    if not shutil.which("gdbus"):
        return False, "Neither playerctl nor gdbus found."
    try:
        listing = subprocess.run(
            ["gdbus", "call", "--session", "--dest", "org.freedesktop.DBus",
             "--object-path", "/org/freedesktop/DBus", "--method", "org.freedesktop.DBus.ListNames"],
            capture_output=True, text=True, timeout=3,
        )
        players = re.findall(r"org\.mpris\.MediaPlayer2\.[A-Za-z0-9._-]+", listing.stdout)
        if not players:
            return False, "No active MPRIS media player found."
        r = subprocess.run(
            ["gdbus", "call", "--session", "--dest", players[0],
             "--object-path", "/org/mpris/MediaPlayer2",
             "--method", f"org.mpris.MediaPlayer2.Player.{method}"],
            capture_output=True, text=True, timeout=3,
        )
        return r.returncode == 0, f"Sent {method} to {players[0].split('.')[-1]}."
    except Exception as exc:
        return False, f"Media control error: {exc}"


def lock_screen() -> tuple[bool, str]:
    import sys

    if sys.platform == "win32":
        try:
            r = subprocess.run(["rundll32.exe", "user32.dll,LockWorkStation"], capture_output=True, text=True, timeout=3)
            return r.returncode == 0, "Screen locked." if r.returncode == 0 else (r.stderr.strip() or "Lock failed.")
        except Exception as exc:
            return False, f"Lock failed: {exc}"
    if not shutil.which("loginctl"):
        return False, "loginctl not available."
    try:
        r = subprocess.run(["loginctl", "lock-session"], capture_output=True, text=True, timeout=3)
        return r.returncode == 0, "Screen locked." if r.returncode == 0 else (r.stderr.strip() or "Lock failed.")
    except Exception as exc:
        return False, f"Lock failed: {exc}"


def clipboard_copy(text: str) -> tuple[bool, str]:
    import sys

    if sys.platform == "win32":
        r = subprocess.run(["clip"], input=text, text=True, timeout=3)
        return r.returncode == 0, f"Copied {len(text)} chars to clipboard (Windows clip)."
    if shutil.which("wl-copy"):
        subprocess.run(["wl-copy"], input=text, text=True, timeout=3)
        return True, f"Copied {len(text)} chars to clipboard (wl-copy)."
    if shutil.which("xclip"):
        subprocess.run(["xclip", "-selection", "clipboard"], input=text, text=True, timeout=3)
        return True, f"Copied {len(text)} chars to clipboard (xclip)."
    return False, "Install wl-clipboard (`sudo apt install wl-clipboard`) for Wayland clipboard access."


def clipboard_paste() -> tuple[bool, str]:
    import sys

    if sys.platform == "win32":
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command", "Get-Clipboard"],
            capture_output=True, text=True, timeout=5,
        )
        return r.returncode == 0, r.stdout.rstrip("\r\n")[:2000]
    if shutil.which("wl-paste"):
        r = subprocess.run(["wl-paste", "--no-newline"], capture_output=True, text=True, timeout=3)
        return r.returncode == 0, r.stdout[:2000]
    if shutil.which("xclip"):
        r = subprocess.run(["xclip", "-selection", "clipboard", "-o"], capture_output=True, text=True, timeout=3)
        return r.returncode == 0, r.stdout[:2000]
    return False, "Install wl-clipboard (`sudo apt install wl-clipboard`) for Wayland clipboard access."
