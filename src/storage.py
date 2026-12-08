"""SQLite persistence for tracking downloaded and notified TikTok stories."""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path


class StoryStorage:
    """Tracks seen/downloaded stories so duplicates are skipped."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.db_path)
        self._init_schema()

    def _init_schema(self) -> None:
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS stories (
                story_id TEXT PRIMARY KEY,
                username TEXT NOT NULL,
                created_at INTEGER NOT NULL,
                downloaded_at INTEGER NOT NULL,
                file_path TEXT NOT NULL,
                telegram_sent INTEGER NOT NULL DEFAULT 0
            )
            """
        )
        self._conn.commit()

    def is_downloaded(self, story_id: str) -> bool:
        row = self._conn.execute(
            "SELECT file_path FROM stories WHERE story_id = ?",
            (story_id,),
        ).fetchone()
        if not row:
            return False
        # Re-download if the file was manually deleted from disk.
        return Path(row[0]).exists()

    def is_telegram_sent(self, story_id: str) -> bool:
        row = self._conn.execute(
            "SELECT telegram_sent FROM stories WHERE story_id = ?",
            (story_id,),
        ).fetchone()
        return bool(row and row[0])

    def mark_downloaded(
        self,
        story_id: str,
        username: str,
        created_at: int,
        file_path: Path,
    ) -> None:
        self._conn.execute(
            """
            INSERT INTO stories (story_id, username, created_at, downloaded_at, file_path, telegram_sent)
            VALUES (?, ?, ?, ?, ?, 0)
            ON CONFLICT(story_id) DO UPDATE SET
                file_path = excluded.file_path,
                downloaded_at = excluded.downloaded_at
            """,
            (story_id, username, created_at, int(time.time()), str(file_path)),
        )
        self._conn.commit()

    def mark_telegram_sent(self, story_id: str) -> None:
        self._conn.execute(
            "UPDATE stories SET telegram_sent = 1 WHERE story_id = ?",
            (story_id,),
        )
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()
