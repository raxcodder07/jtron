"""Persistent SQLite memory store with WAL mode, FTS5 search, and secret redaction."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from jarvis.config import MEMORY_DB_PATH, ensure_dirs
from jarvis.logging_setup import redact_secrets


@dataclass(slots=True)
class MemoryRecord:
    id: int
    category: str  # preference | context | project | decision | instruction | task
    key: str
    value: str
    updated_at: float


class MemoryStore:
    """Lightweight persistent SQLite memory (zero extra RAM daemon)."""

    def __init__(self, db_path: Path = MEMORY_DB_PATH) -> None:
        self.db_path = db_path
        ensure_dirs()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        # Never crash or overwrite an unrelated/legacy non-SQLite file.
        if self.db_path.is_file() and self.db_path.stat().st_size >= 16:
            with self.db_path.open("rb") as fh:
                header = fh.read(16)
            if header != b"SQLite format 3\x00":
                backup = self.db_path.with_suffix(self.db_path.suffix + ".legacy.bak")
                if not backup.exists():
                    self.db_path.rename(backup)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._conn:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS memories (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    category TEXT NOT NULL,
                    key TEXT NOT NULL,
                    value TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    UNIQUE(category, key)
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS conversations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    model TEXT DEFAULT '',
                    ts REAL NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS task_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    status TEXT NOT NULL,
                    summary TEXT DEFAULT '',
                    ts REAL NOT NULL
                )
                """
            )
            try:
                self._conn.execute(
                    """
                    CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts
                    USING fts5(key, value, category, content='memories', content_rowid='id')
                    """
                )
                self._fts_enabled = True
            except sqlite3.OperationalError:
                self._fts_enabled = False

    def remember(self, key: str, value: str, category: str = "context") -> MemoryRecord:
        safe_key = redact_secrets(key.strip())[:120]
        safe_val = redact_secrets(value.strip())[:4000]
        now = time.time()
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO memories(category, key, value, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(category, key) DO UPDATE SET
                    value = excluded.value,
                    updated_at = excluded.updated_at
                """,
                (category, safe_key, safe_val, now, now),
            )
            row = self._conn.execute(
                "SELECT id, category, key, value, updated_at FROM memories WHERE category = ? AND key = ?",
                (category, safe_key),
            ).fetchone()
            if self._fts_enabled:
                self._conn.execute("INSERT INTO memories_fts(memories_fts) VALUES('rebuild')")
        # Mirror into official OpenJarvis SQLiteMemory (non-blocking best-effort)
        try:
            from jarvis.oj_bridge import OpenJarvisMemoryBridge

            if not hasattr(self, "_oj_bridge"):
                self._oj_bridge = OpenJarvisMemoryBridge()
            self._oj_bridge.store(safe_key, safe_val, category=category)
        except Exception:
            pass
        return MemoryRecord(
            id=row["id"],
            category=row["category"],
            key=row["key"],
            value=row["value"],
            updated_at=row["updated_at"],
        )

    def list_memories(self, category: str | None = None, limit: int = 50) -> list[MemoryRecord]:
        with self._lock:
            if category:
                rows = self._conn.execute(
                    "SELECT id, category, key, value, updated_at FROM memories WHERE category = ? ORDER BY updated_at DESC LIMIT ?",
                    (category, limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT id, category, key, value, updated_at FROM memories ORDER BY updated_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [
            MemoryRecord(r["id"], r["category"], r["key"], r["value"], r["updated_at"])
            for r in rows
        ]

    def search(self, query: str, limit: int = 10) -> list[MemoryRecord]:
        q = query.strip()
        if not q:
            return self.list_memories(limit=limit)
        if self._fts_enabled:
            try:
                safe_q = " ".join(f'"{tok}"' for tok in q.split() if tok.strip())
                rows = self._conn.execute(
                    """
                    SELECT m.id, m.category, m.key, m.value, m.updated_at
                    FROM memories_fts f
                    JOIN memories m ON m.id = f.rowid
                    WHERE memories_fts MATCH ?
                    LIMIT ?
                    """,
                    (safe_q, limit),
                ).fetchall()
                if rows:
                    return [
                        MemoryRecord(r["id"], r["category"], r["key"], r["value"], r["updated_at"])
                        for r in rows
                    ]
            except sqlite3.OperationalError:
                pass
        like = f"%{q}%"
        rows = self._conn.execute(
            "SELECT id, category, key, value, updated_at FROM memories WHERE key LIKE ? OR value LIKE ? ORDER BY updated_at DESC LIMIT ?",
            (like, like, limit),
        ).fetchall()
        return [
            MemoryRecord(r["id"], r["category"], r["key"], r["value"], r["updated_at"])
            for r in rows
        ]

    def delete(self, key: str, category: str | None = None) -> bool:
        with self._conn:
            if category:
                cur = self._conn.execute(
                    "DELETE FROM memories WHERE key = ? AND category = ?", (key, category)
                )
            else:
                cur = self._conn.execute("DELETE FROM memories WHERE key = ?", (key,))
            if self._fts_enabled and cur.rowcount:
                self._conn.execute("INSERT INTO memories_fts(memories_fts) VALUES('rebuild')")
        return cur.rowcount > 0

    def log_message(self, role: str, content: str, model: str = "") -> None:
        safe = redact_secrets(content)[:8000]
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO conversations(role, content, model, ts) VALUES (?, ?, ?, ?)",
                (role, safe, model, time.time()),
            )

    def recent_messages(self, limit: int = 12) -> list[dict[str, str]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT role, content FROM conversations ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [{"role": r["role"], "content": r["content"]} for r in reversed(rows)]

    def log_task(self, title: str, status: str, summary: str = "") -> None:
        with self._conn:
            self._conn.execute(
                "INSERT INTO task_history(title, status, summary, ts) VALUES (?, ?, ?, ?)",
                (redact_secrets(title)[:200], status, redact_secrets(summary)[:1000], time.time()),
            )

    def recent_tasks(self, limit: int = 20) -> list[dict]:
        rows = self._conn.execute(
            "SELECT title, status, summary, ts FROM task_history ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(r) for r in rows]

    def export_json(self, output_path: Path | None = None) -> str:
        payload = {
            "memories": [
                {
                    "id": m.id,
                    "category": m.category,
                    "key": m.key,
                    "value": m.value,
                    "updated_at": m.updated_at,
                }
                for m in self.list_memories(limit=1000)
            ],
            "tasks": self.recent_tasks(limit=200),
        }
        text = json.dumps(payload, indent=2)
        if output_path:
            output_path.write_text(text, encoding="utf-8")
        return text

    def clear_conversations(self) -> None:
        with self._conn:
            self._conn.execute("DELETE FROM conversations")

    def close(self) -> None:
        self._conn.close()
