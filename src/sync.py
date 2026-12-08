"""Shared sync orchestration for CLI and continuous polling server."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path

from .config import Config
from .storage import StoryStorage
from .telegram_notifier import TelegramNotifier
from .tiktok_client import TikTokStoryClient

logger = logging.getLogger(__name__)


@dataclass
class SyncSummary:
    results: dict[str, tuple[int, int]] = field(default_factory=dict)
    errors: dict[str, str] = field(default_factory=dict)


async def sync_user_stories(
    username: str,
    client: TikTokStoryClient,
    storage: StoryStorage,
    download_dir: Path,
    notifier: TelegramNotifier | None = None,
    keep_downloads: bool = True,
) -> tuple[int, int]:
    """Fetch stories for `username`, download unseen ones, and optionally notify Telegram.

    Returns (total_found, newly_downloaded).
    """
    stories = await client.fetch_stories(username)
    logger.info("@%s: found %d active story(ies)", username, len(stories))

    newly_downloaded = 0
    for story in stories:
        # When not keeping files locally, skip stories already sent to Telegram.
        if notifier is not None and not keep_downloads and storage.is_telegram_sent(story.story_id):
            logger.debug("Story %s already sent to Telegram, skipping", story.story_id)
            continue

        saved_paths: list[Path] | None = None

        if not storage.is_downloaded(story.story_id):
            logger.info("Downloading new story %s for @%s", story.story_id, username)
            saved_paths = await client.download_story(story, download_dir)
            storage.mark_downloaded(
                story_id=story.story_id,
                username=username,
                created_at=story.created_at,
                file_path=saved_paths[0],
            )
            newly_downloaded += 1
            logger.info("Saved story %s -> %s", story.story_id, saved_paths[0])
        else:
            logger.debug("Story %s already downloaded, skipping download", story.story_id)

        if notifier is not None and not storage.is_telegram_sent(story.story_id):
            if saved_paths is None:
                # Locate existing file(s) on disk if downloaded earlier without Telegram
                user_dir = download_dir / username
                if story.is_photo:
                    saved_paths = sorted(user_dir.glob(f"{story.story_id}_*.jpg"))
                else:
                    candidate = user_dir / f"{story.story_id}.mp4"
                    saved_paths = [candidate] if candidate.exists() else []

            if saved_paths:
                logger.info("Sending story %s to Telegram...", story.story_id)
                await notifier.send_story(story, saved_paths)
                storage.mark_telegram_sent(story.story_id)
                logger.info("Sent story %s to Telegram", story.story_id)

                if not keep_downloads:
                    for path in saved_paths:
                        path.unlink(missing_ok=True)
                    logger.info("Deleted local file(s) for story %s (keep_downloads=False)", story.story_id)

    return len(stories), newly_downloaded


async def sync_all_users(
    config: Config,
    usernames: list[str],
    send_telegram: bool = True,
    keep_downloads: bool | None = None,
) -> SyncSummary:
    """Run one sync pass across all target usernames."""
    client = TikTokStoryClient(cookies_file=config.cookies_file, headless=config.headless)
    storage = StoryStorage(config.state_db)
    notifier = (
        TelegramNotifier(config.telegram_bot_token, config.telegram_chat_id)
        if send_telegram
        else None
    )
    should_keep = config.keep_downloads if keep_downloads is None else keep_downloads

    summary = SyncSummary()
    try:
        for username in usernames:
            try:
                summary.results[username] = await sync_user_stories(
                    username=username,
                    client=client,
                    storage=storage,
                    download_dir=config.download_dir,
                    notifier=notifier,
                    keep_downloads=should_keep,
                )
            except Exception as exc:
                logger.exception("Failed syncing @%s: %s", username, exc)
                summary.errors[username] = str(exc)
    finally:
        storage.close()
    return summary
