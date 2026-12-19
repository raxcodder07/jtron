"""Safe filesystem search, inspection, editing, disk usage, and organization tools."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

from jarvis.security import RiskLevel, classify_file_action


def search_files(
    root: str | Path,
    pattern: str = "*",
    *,
    extension: str | None = None,
    max_results: int = 100,
) -> list[Path]:
    """Search files under root matching a glob pattern or extension."""
    base = Path(root).expanduser().resolve()
    if not base.is_dir():
        return []
    glob_pat = f"*.{extension.lstrip('.')}" if extension else pattern
    matches: list[Path] = []
    for path in base.rglob(glob_pat):
        if any(part in (".git", "node_modules", ".venv", "__pycache__") for part in path.parts):
            continue
        if path.is_file():
            matches.append(path)
            if len(matches) >= max_results:
                break
    return sorted(matches)


def list_directory(path: str | Path = ".", limit: int = 80) -> str:
    base = Path(path).expanduser().resolve()
    if not base.exists():
        return f"Path not found: {base}"
    if base.is_file():
        return f"{base} ({base.stat().st_size} bytes)"
    entries = sorted(base.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
    lines = [f"Directory: {base}"]
    for p in entries[:limit]:
        tag = "[DIR]" if p.is_dir() else f"{p.stat().st_size:>9} B"
        lines.append(f"  {tag}  {p.name}")
    if len(entries) > limit:
        lines.append(f"  ... and {len(entries) - limit} more entries")
    return "\n".join(lines)


def read_text_file(path: str | Path, max_bytes: int = 16000) -> tuple[bool, str]:
    target = Path(path).expanduser().resolve()
    decision = classify_file_action("read", target)
    if decision.level != RiskLevel.SAFE:
        return False, f"Blocked/requires approval: {decision.reason}"
    if not target.is_file():
        return False, f"File not found: {target}"
    try:
        data = target.read_bytes()[:max_bytes]
        text = data.decode("utf-8", errors="replace")
        if target.stat().st_size > max_bytes:
            text += "\n... [truncated]"
        return True, text
    except OSError as exc:
        return False, f"Read error: {exc}"


def write_text_file(path: str | Path, content: str) -> tuple[bool, str]:
    target = Path(path).expanduser()
    decision = classify_file_action("write", target)
    if decision.level != RiskLevel.SAFE:
        return False, f"Requires approval: {decision.reason}"
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return True, f"Wrote {len(content)} chars to {target.resolve()}"
    except OSError as exc:
        return False, f"Write error: {exc}"


def disk_usage_breakdown(
    root: str | Path = Path.home(),
    top_n: int = 10,
    time_budget_s: float = 4.0,
) -> list[tuple[str, float]]:
    """Estimate top space-consuming immediate subdirectories in MiB with a time budget."""
    import time

    base = Path(root).expanduser().resolve()
    if not base.is_dir():
        return []
    deadline = time.monotonic() + time_budget_s
    sizes: list[tuple[str, int]] = []
    for child in base.iterdir():
        if time.monotonic() > deadline:
            break
        total = 0
        try:
            if child.is_file() and not child.is_symlink():
                total = child.stat().st_size
            elif child.is_dir() and not child.is_symlink():
                for dirpath, _, filenames in os.walk(child, onerror=lambda _: None):
                    if time.monotonic() > deadline:
                        break
                    for fn in filenames:
                        fp = Path(dirpath) / fn
                        try:
                            if not fp.is_symlink():
                                total += fp.stat().st_size
                        except OSError:
                            continue
        except OSError:
            continue
        sizes.append((child.name, total))
    sizes.sort(key=lambda item: item[1], reverse=True)
    return [(name, round(b / (1024**2), 1)) for name, b in sizes[:top_n]]


def plan_folder_organization(root: str | Path) -> list[tuple[Path, Path]]:
    """Plan safe moves organizing loose files into category folders."""
    base = Path(root).expanduser().resolve()
    if not base.is_dir():
        return []
    buckets = {
        "documents": {".pdf", ".doc", ".docx", ".txt", ".md", ".odt", ".csv", ".xlsx"},
        "images": {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg"},
        "audio": {".mp3", ".wav", ".ogg", ".flac", ".m4a"},
        "video": {".mp4", ".mkv", ".webm", ".mov", ".avi"},
        "archives": {".zip", ".tar", ".gz", ".xz", ".7z", ".rar"},
        "code": {".py", ".js", ".ts", ".rs", ".go", ".html", ".css", ".json", ".yaml", ".yml", ".sh"},
    }
    plan: list[tuple[Path, Path]] = []
    for item in sorted(base.iterdir()):
        if not item.is_file() or item.name.startswith("."):
            continue
        ext = item.suffix.lower()
        target_dir = next((name for name, exts in buckets.items() if ext in exts), None)
        if target_dir:
            dest = base / target_dir / item.name
            if dest != item:
                plan.append((item, dest))
    return plan


def apply_folder_organization(plan: list[tuple[Path, Path]]) -> tuple[int, list[str]]:
    moved = 0
    errors: list[str] = []
    for src, dst in plan:
        try:
            dst.parent.mkdir(parents=True, exist_ok=True)
            if dst.exists():
                errors.append(f"Skipped (exists): {dst.name}")
                continue
            shutil.move(str(src), str(dst))
            moved += 1
        except OSError as exc:
            errors.append(f"Failed {src.name}: {exc}")
    return moved, errors
