"""Persistent SQLite reminders & natural-language time parsing (OpenUltron-inspired)."""

from __future__ import annotations

import re
import shutil
import sqlite3
import subprocess
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from jarvis.config import DATA_DIR, ensure_dirs

REMINDERS_DB_PATH = DATA_DIR / "jarvis_reminders.sqlite3"


@dataclass(slots=True)
class Reminder:
    id: int
    message: str
    due_ts: float
    done: bool


def parse_reminder_text(raw: str, now: float | None = None) -> tuple[str, float] | None:
    """Parse expressions like 'in 10m call mom', 'call mom in 2 hours', 'at 19:30 dinner'."""
    base = datetime.fromtimestamp(now if now is not None else time.time())
    text = raw.strip()
    if not text:
        return None

    # Pattern 1: "in <N><unit> <message>"
    m = re.match(r"^in\s+(\d+)\s*(s|sec|secs|second|seconds|m|min|mins|minute|minutes|h|hr|hrs|hour|hours|d|day|days)\s+(.+)$", text, re.IGNORECASE)
    if m:
        amt, unit, msg = int(m.group(1)), m.group(2).lower(), m.group(3).strip()
        mult = 1 if unit.startswith("s") else (60 if unit.startswith("m") else (3600 if unit.startswith("h") else 86400))
        return msg, (base + timedelta(seconds=amt * mult)).timestamp()

    # Pattern 2: "<message> in <N> <unit>"
    m = re.match(r"^(.+?)\s+in\s+(\d+)\s*(s|sec|secs|second|seconds|m|min|mins|minute|minutes|h|hr|hrs|hour|hours|d|day|days)$", text, re.IGNORECASE)
    if m:
        msg, amt, unit = m.group(1).strip(), int(m.group(2)), m.group(3).lower()
        mult = 1 if unit.startswith("s") else (60 if unit.startswith("m") else (3600 if unit.startswith("h") else 86400))
        return msg, (base + timedelta(seconds=amt * mult)).timestamp()

    # Pattern 3: "at HH:MM <message>" or "<message> at HH:MM"
    m = re.match(r"^at\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\s+(.+)$", text, re.IGNORECASE)
    if not m:
        m2 = re.match(r"^(.+?)\s+at\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?$", text, re.IGNORECASE)
        if m2:
            msg = m2.group(1).strip()
            hh, mm = int(m2.group(2)), int(m2.group(3) or 0)
            ampm = (m2.group(4) or "").lower()
        else:
            return None
    else:
        hh, mm = int(m.group(1)), int(m.group(2) or 0)
        ampm = (m.group(3) or "").lower()
        msg = m.group(4).strip()

    if ampm == "pm" and hh < 12:
        hh += 12
    if ampm == "am" and hh == 12:
        hh = 0
    if not (0 <= hh <= 23 and 0 <= mm <= 59):
        return None
    due = base.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if due <= base:
        due += timedelta(days=1)
    return msg, due.timestamp()


class ReminderStore:
    def __init__(self, db_path: Path = REMINDERS_DB_PATH) -> None:
        ensure_dirs()
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock, self._conn:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS reminders (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    message TEXT NOT NULL,
                    due_ts REAL NOT NULL,
                    done INTEGER NOT NULL DEFAULT 0
                )
                """
            )

    def add(self, message: str, due_ts: float) -> Reminder:
        with self._lock, self._conn:
            cur = self._conn.execute(
                "INSERT INTO reminders(message, due_ts, done) VALUES (?, ?, 0)",
                (message.strip()[:240], due_ts),
            )
            rid = int(cur.lastrowid)
        return Reminder(id=rid, message=message.strip()[:240], due_ts=due_ts, done=False)

    def list_pending(self) -> list[Reminder]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, message, due_ts, done FROM reminders WHERE done = 0 ORDER BY due_ts ASC"
            ).fetchall()
        return [Reminder(r["id"], r["message"], r["due_ts"], bool(r["done"])) for r in rows]

    def pop_due(self, now: float | None = None) -> list[Reminder]:
        ts = now if now is not None else time.time()
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, message, due_ts, done FROM reminders WHERE done = 0 AND due_ts <= ? ORDER BY due_ts ASC",
                (ts,),
            ).fetchall()
            if not rows:
                return []
            ids = [(r["id"],) for r in rows]
            with self._conn:
                self._conn.executemany("UPDATE reminders SET done = 1 WHERE id = ?", ids)
        return [Reminder(r["id"], r["message"], r["due_ts"], True) for r in rows]

    def delete(self, rid: int) -> bool:
        with self._lock, self._conn:
            cur = self._conn.execute("DELETE FROM reminders WHERE id = ?", (rid,))
        return cur.rowcount > 0

    def close(self) -> None:
        with self._lock:
            self._conn.close()


def send_desktop_notification(title: str, body: str) -> None:
    if shutil.which("notify-send"):
        try:
            subprocess.Popen(
                ["notify-send", title, body],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except Exception:
            pass
