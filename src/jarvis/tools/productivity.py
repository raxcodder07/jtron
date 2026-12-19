"""Local SQLite personal productivity store: tasks/todos, notes, daily schedule, and briefing."""

from __future__ import annotations

import os
import sqlite3
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from jarvis.config import DATA_DIR, ensure_dirs
from jarvis.safety import redact
from jarvis.tools.reminders import ReminderStore

PRODUCTIVITY_DB_PATH = DATA_DIR / "jarvis_productivity.sqlite3"


@dataclass(slots=True)
class TaskItem:
    id: int
    title: str
    priority: str
    due_date: str
    done: bool
    created_ts: float


@dataclass(slots=True)
class NoteItem:
    id: int
    title: str
    body: str
    created_ts: float


class ProductivityStore:
    """Thread-safe local tasks & notes store (no external account required)."""

    def __init__(self, db_path: Path = PRODUCTIVITY_DB_PATH) -> None:
        ensure_dirs()
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._conn:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS tasks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    priority TEXT NOT NULL DEFAULT 'normal',
                    due_date TEXT NOT NULL DEFAULT '',
                    done INTEGER NOT NULL DEFAULT 0,
                    created_ts REAL NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS notes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    body TEXT NOT NULL,
                    created_ts REAL NOT NULL
                )
                """
            )
        try:
            os.chmod(self.db_path, 0o600)
        except OSError:
            pass

    def add_task(self, title: str, priority: str = "normal", due_date: str = "") -> TaskItem:
        clean_title = redact(title.strip())
        prio = priority.lower() if priority.lower() in ("low", "normal", "high") else "normal"
        now = time.time()
        with self._lock:
            with self._conn:
                cur = self._conn.execute(
                    "INSERT INTO tasks (title, priority, due_date, done, created_ts) VALUES (?, ?, ?, 0, ?)",
                    (clean_title, prio, due_date.strip(), now),
                )
                task_id = int(cur.lastrowid)
        return TaskItem(id=task_id, title=clean_title, priority=prio, due_date=due_date.strip(), done=False, created_ts=now)

    def list_tasks(self, include_done: bool = False) -> list[TaskItem]:
        query = "SELECT * FROM tasks" if include_done else "SELECT * FROM tasks WHERE done = 0"
        query += " ORDER BY done ASC, CASE priority WHEN 'high' THEN 0 WHEN 'normal' THEN 1 ELSE 2 END, id DESC"
        with self._lock:
            rows = self._conn.execute(query).fetchall()
        return [
            TaskItem(
                id=int(r["id"]),
                title=r["title"],
                priority=r["priority"],
                due_date=r["due_date"],
                done=bool(r["done"]),
                created_ts=float(r["created_ts"]),
            )
            for r in rows
        ]

    def complete_task(self, task_id: int) -> bool:
        with self._lock:
            with self._conn:
                cur = self._conn.execute("UPDATE tasks SET done = 1 WHERE id = ?", (task_id,))
                return cur.rowcount > 0

    def delete_task(self, task_id: int) -> bool:
        with self._lock:
            with self._conn:
                cur = self._conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
                return cur.rowcount > 0

    def add_note(self, title: str, body: str) -> NoteItem:
        clean_title = redact(title.strip() or "Note")
        clean_body = redact(body.strip())
        now = time.time()
        with self._lock:
            with self._conn:
                cur = self._conn.execute(
                    "INSERT INTO notes (title, body, created_ts) VALUES (?, ?, ?)",
                    (clean_title, clean_body, now),
                )
                note_id = int(cur.lastrowid)
        return NoteItem(id=note_id, title=clean_title, body=clean_body, created_ts=now)

    def search_notes(self, query: str = "", limit: int = 20) -> list[NoteItem]:
        q = query.strip()
        with self._lock:
            if q:
                like = f"%{q}%"
                rows = self._conn.execute(
                    "SELECT * FROM notes WHERE title LIKE ? OR body LIKE ? ORDER BY id DESC LIMIT ?",
                    (like, like, limit),
                ).fetchall()
            else:
                rows = self._conn.execute("SELECT * FROM notes ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [
            NoteItem(id=int(r["id"]), title=r["title"], body=r["body"], created_ts=float(r["created_ts"]))
            for r in rows
        ]

    def delete_note(self, note_id: int) -> bool:
        with self._lock:
            with self._conn:
                cur = self._conn.execute("DELETE FROM notes WHERE id = ?", (note_id,))
                return cur.rowcount > 0

    def daily_summary(self, reminders: ReminderStore | None = None) -> str:
        now = datetime.now()
        tasks = self.list_tasks(include_done=False)
        notes = self.search_notes(limit=5)
        lines = [
            f"Daily Briefing — {now.strftime('%A, %B %d, %Y · %I:%M %p')}",
            f"• Open tasks: {len(tasks)}",
        ]
        for t in tasks[:5]:
            due = f" (due {t.due_date})" if t.due_date else ""
            lines.append(f"  - [#{t.id} {t.priority}] {t.title}{due}")
        if reminders is not None:
            rems = reminders.list_pending()
            lines.append(f"• Pending reminders: {len(rems)}")
            for r in rems[:5]:
                dt = datetime.fromtimestamp(r.due_ts).strftime("%I:%M %p %b %d")
                lines.append(f"  - [#{r.id}] {r.message} ({dt})")
        lines.append(f"• Recent notes: {len(notes)}")
        for n in notes[:3]:
            lines.append(f"  - [#{n.id}] {n.title}")
        return "\n".join(lines)

    def close(self) -> None:
        with self._lock:
            self._conn.close()
