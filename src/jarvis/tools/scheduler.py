"""Persistent recurring task scheduler (OpenUltron morning_digest / monitor_operative equivalent)."""

from __future__ import annotations

import re
import sqlite3
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from jarvis.config import DATA_DIR, ensure_dirs

SCHEDULES_DB_PATH = DATA_DIR / "jarvis_schedules.sqlite3"


@dataclass(slots=True)
class ScheduleItem:
    id: int
    name: str
    interval_s: int
    command: str
    next_run_ts: float
    enabled: bool = True


def parse_schedule_spec(raw: str, now: float | None = None) -> tuple[int, str] | None:
    """Parse 'every 30m check ram', 'every 2h daily briefing', 'daily 07:30 morning briefing'."""
    ts = now if now is not None else time.time()
    text = raw.strip()
    m = re.match(r"^every\s+(\d+)\s*(s|sec|m|min|h|hr|hour|d|day)s?\s+(.+)$", text, re.IGNORECASE)
    if m:
        amt, unit, cmd = int(m.group(1)), m.group(2).lower(), m.group(3).strip()
        mult = 1 if unit.startswith("s") else (60 if unit.startswith("m") else (3600 if unit.startswith("h") else 86400))
        interval = max(30, amt * mult)
        return interval, cmd

    m2 = re.match(r"^daily\s+(\d{1,2}):(\d{2})\s+(.+)$", text, re.IGNORECASE)
    if m2:
        hh, mm, cmd = int(m2.group(1)), int(m2.group(2)), m2.group(3).strip()
        if 0 <= hh <= 23 and 0 <= mm <= 59:
            return 86400, cmd
    return None


def next_daily_ts(hour: int, minute: int, now: float | None = None) -> float:
    base = datetime.fromtimestamp(now if now is not None else time.time())
    target = base.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if target <= base:
        target += timedelta(days=1)
    return target.timestamp()


class ScheduleStore:
    def __init__(self, db_path: Path = SCHEDULES_DB_PATH) -> None:
        ensure_dirs()
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._conn:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS schedules (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    interval_s INTEGER NOT NULL,
                    command TEXT NOT NULL,
                    next_run_ts REAL NOT NULL,
                    enabled INTEGER NOT NULL DEFAULT 1
                )
                """
            )

    def add(self, name: str, interval_s: int, command: str, next_run_ts: float | None = None) -> ScheduleItem:
        due = next_run_ts if next_run_ts is not None else (time.time() + interval_s)
        with self._conn:
            cur = self._conn.execute(
                "INSERT INTO schedules(name, interval_s, command, next_run_ts, enabled) VALUES (?, ?, ?, ?, 1)",
                (name.strip()[:80], int(interval_s), command.strip()[:300], due),
            )
            sid = int(cur.lastrowid)
        return ScheduleItem(sid, name.strip()[:80], int(interval_s), command.strip()[:300], due, True)

    def list_all(self) -> list[ScheduleItem]:
        rows = self._conn.execute(
            "SELECT id, name, interval_s, command, next_run_ts, enabled FROM schedules ORDER BY next_run_ts ASC"
        ).fetchall()
        return [
            ScheduleItem(r["id"], r["name"], r["interval_s"], r["command"], r["next_run_ts"], bool(r["enabled"]))
            for r in rows
        ]

    def pop_due(self, now: float | None = None) -> list[ScheduleItem]:
        ts = now if now is not None else time.time()
        rows = self._conn.execute(
            "SELECT id, name, interval_s, command, next_run_ts, enabled FROM schedules WHERE enabled = 1 AND next_run_ts <= ?",
            (ts,),
        ).fetchall()
        due: list[ScheduleItem] = []
        with self._conn:
            for r in rows:
                due.append(ScheduleItem(r["id"], r["name"], r["interval_s"], r["command"], r["next_run_ts"], True))
                self._conn.execute(
                    "UPDATE schedules SET next_run_ts = ? WHERE id = ?",
                    (ts + int(r["interval_s"]), r["id"]),
                )
        return due

    def delete(self, sid: int) -> bool:
        with self._conn:
            cur = self._conn.execute("DELETE FROM schedules WHERE id = ?", (sid,))
        return cur.rowcount > 0

    def close(self) -> None:
        self._conn.close()
