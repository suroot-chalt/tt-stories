"""Send downloaded TikTok stories to Telegram via Bot API."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

import httpx

from .tiktok_client import StoryItem

_TELEGRAM_VIDEO_LIMIT_BYTES = 49 * 1024 * 1024  # 49 MB safe threshold under 50 MB Bot API limit


class TelegramNotifier:
    """Async Telegram Bot API client for sending story videos/photos and receiving commands/cookies."""

    def __init__(self, bot_token: str, chat_id: str) -> None:
        if not bot_token or not chat_id:
            raise ValueError("TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID must be configured.")
        self.bot_token = bot_token
        self.chat_id = str(chat_id)
        self._base_url = f"https://api.telegram.org/bot{bot_token}"
        self._file_base_url = f"https://api.telegram.org/file/bot{bot_token}"

    async def send_text(self, text: str) -> None:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(
                f"{self._base_url}/sendMessage",
                json={"chat_id": self.chat_id, "text": text},
            )
            resp.raise_for_status()
            body = resp.json()
            if not body.get("ok"):
                raise RuntimeError(f"Telegram sendMessage error: {body}")

    async def get_updates(self, offset: int | None = None, timeout: int = 25) -> list[dict[str, Any]]:
        params: dict[str, Any] = {
            "timeout": timeout,
            "allowed_updates": ["message"],
        }
        if offset is not None:
            params["offset"] = offset
        async with httpx.AsyncClient(timeout=timeout + 15.0) as client:
            resp = await client.get(f"{self._base_url}/getUpdates", params=params)
            resp.raise_for_status()
            body = resp.json()
            if not body.get("ok"):
                raise RuntimeError(f"Telegram getUpdates error: {body}")
            return body.get("result") or []

    async def download_file_text(self, file_id: str) -> str:
        async with httpx.AsyncClient(timeout=30.0) as client:
            meta_resp = await client.get(f"{self._base_url}/getFile", params={"file_id": file_id})
            meta_resp.raise_for_status()
            meta_body = meta_resp.json()
            if not meta_body.get("ok"):
                raise RuntimeError(f"Telegram getFile error: {meta_body}")
            file_path = meta_body["result"]["file_path"]

            file_resp = await client.get(f"{self._file_base_url}/{file_path}")
            file_resp.raise_for_status()
            return file_resp.text

    @staticmethod
    def _build_caption(story: StoryItem) -> str:
        ts = (
            datetime.fromtimestamp(story.created_at).strftime("%Y-%m-%d %H:%M:%S")
            if story.created_at
            else "unknown time"
        )
        lines = [f"New TikTok Story from @{story.username}", f"Time: {ts}", f"ID: {story.story_id}"]
        if story.description:
            lines.append(story.description[:300])
        return "\n".join(lines)

    async def send_story(self, story: StoryItem, file_paths: list[Path]) -> None:
        caption = self._build_caption(story)
        async with httpx.AsyncClient(timeout=120.0) as client:
            for idx, path in enumerate(file_paths):
                item_caption = caption if idx == 0 else None
                if story.is_photo:
                    endpoint = f"{self._base_url}/sendPhoto"
                    field_name = "photo"
                elif path.stat().st_size <= _TELEGRAM_VIDEO_LIMIT_BYTES:
                    endpoint = f"{self._base_url}/sendVideo"
                    field_name = "video"
                else:
                    endpoint = f"{self._base_url}/sendDocument"
                    field_name = "document"

                data = {"chat_id": self.chat_id}
                if item_caption:
                    data["caption"] = item_caption

                with path.open("rb") as fh:
                    resp = await client.post(
                        endpoint,
                        data=data,
                        files={field_name: (path.name, fh)},
                    )
                resp.raise_for_status()
                body = resp.json()
                if not body.get("ok"):
                    raise RuntimeError(f"Telegram API error: {body}")
