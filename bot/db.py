import asyncio
import sqlite3
from pathlib import Path

DB_PATH = Path("data/settings.sqlite3")


class SettingsStore:
    def __init__(self) -> None:
        self._lock = asyncio.Lock()

    def _connect(self):
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(DB_PATH, timeout=30)
        conn.execute("PRAGMA journal_mode=WAL")
        return conn

    async def initialize(self) -> None:
        async with self._lock:
            with self._connect() as conn:
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS ranges (
                        chat_id INTEGER NOT NULL,
                        thread_id INTEGER NOT NULL,
                        minimum INTEGER NOT NULL,
                        maximum INTEGER NOT NULL,
                        enabled INTEGER NOT NULL DEFAULT 1,
                        PRIMARY KEY (chat_id, thread_id)
                    )
                """)

    async def get(self, chat_id: int, thread_id: int):
        async with self._lock:
            with self._connect() as conn:
                return conn.execute(
                    "SELECT minimum, maximum, enabled FROM ranges WHERE chat_id=? AND thread_id=?",
                    (chat_id, thread_id),
                ).fetchone()

    async def set_range(self, chat_id: int, thread_id: int, low: int, high: int):
        async with self._lock:
            with self._connect() as conn:
                conn.execute("""
                    INSERT INTO ranges(chat_id, thread_id, minimum, maximum, enabled)
                    VALUES (?, ?, ?, ?, 1)
                    ON CONFLICT(chat_id, thread_id)
                    DO UPDATE SET minimum=excluded.minimum,
                                  maximum=excluded.maximum,
                                  enabled=1
                """, (chat_id, thread_id, low, high))

    async def set_enabled(self, chat_id: int, thread_id: int, enabled: bool) -> bool:
        async with self._lock:
            with self._connect() as conn:
                cursor = conn.execute(
                    "UPDATE ranges SET enabled=? WHERE chat_id=? AND thread_id=?",
                    (int(enabled), chat_id, thread_id),
                )
                return cursor.rowcount > 0
