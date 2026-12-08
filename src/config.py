"""Configuration loader for TikTok Stories watcher and downloader."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


def _parse_bool(value: str | None, default: bool) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _parse_usernames(raw: str | None) -> list[str]:
    if not raw:
        return []
    result: list[str] = []
    for part in raw.split(","):
        cleaned = part.strip().lstrip("@")
        if cleaned and cleaned not in result:
            result.append(cleaned)
    return result


@dataclass(frozen=True)
class Config:
    telegram_bot_token: str
    telegram_chat_id: str
    usernames: list[str]
    poll_interval_seconds: int
    cookies_file: Path
    download_dir: Path
    state_db: Path
    headless: bool
    keep_downloads: bool
    vps_cookie_dest: str

    @classmethod
    def from_env(cls, env_file: str | Path | None = None) -> Config:
        if env_file:
            load_dotenv(env_file)
        else:
            load_dotenv()

        return cls(
            telegram_bot_token=os.getenv("TELEGRAM_BOT_TOKEN", "").strip(),
            telegram_chat_id=os.getenv("TELEGRAM_CHAT_ID", "").strip(),
            usernames=_parse_usernames(os.getenv("TIKTOK_USERNAMES")),
            poll_interval_seconds=max(30, int(os.getenv("POLL_INTERVAL_SECONDS", "300"))),
            cookies_file=Path(os.getenv("COOKIES_FILE", "cookies.json")),
            download_dir=Path(os.getenv("DOWNLOAD_DIR", "downloads")),
            state_db=Path(os.getenv("STATE_DB", "data/stories.db")),
            headless=_parse_bool(os.getenv("HEADLESS"), default=True),
            keep_downloads=_parse_bool(os.getenv("KEEP_DOWNLOADS"), default=True),
            vps_cookie_dest=os.getenv("VPS_COOKIE_DEST", "").strip(),
        )
