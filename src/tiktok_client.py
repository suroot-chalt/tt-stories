"""TikTok story fetcher & downloader using Playwright (authenticated) + httpx CDN download.

Notes on story view ("mắt xem"):
- Opening a user's profile page and fetching `/api/story/item_list/` does NOT open
  the story player or call TikTok's view-tracking (`/aweme/stats/` or `/api/item/play/`).
- We also explicitly block telemetry/view-tracking routes in Playwright as a safeguard.
- Downloading the raw `.mp4` directly from the signed CDN URL (`webapp-sg.tiktok.com/...`)
  only fetches the media file from CDN and does not report a view.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import httpx
from playwright.async_api import BrowserContext, Page, Route, async_playwright

from .cookies import load_playwright_cookies

logger = logging.getLogger(__name__)

_TRACKING_URL_PATTERNS = (
    "/aweme/v1/aweme/stats",
    "/aweme/v2/aweme/stats",
    "/api/item/play",
    "mon.tiktokv.com",
    "mon-va.tiktokv.com",
    "mcs-sg.tiktokv.com",
    "mcs-va.tiktokv.com",
    "log.tiktokv.com",
    "mssdk",
)

_DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)


@dataclass(frozen=True)
class StoryItem:
    story_id: str
    username: str
    created_at: int
    media_urls: list[str]
    is_photo: bool = False
    description: str = ""


async def _block_view_tracking(route: Route) -> None:
    url = route.request.url.lower()
    if any(pattern in url for pattern in _TRACKING_URL_PATTERNS):
        await route.abort()
        return
    await route.continue_()


def _extract_user_ids_from_html(html: str, username: str) -> tuple[str | None, str | None]:
    """Extract (secUid, userId) from TikTok's __UNIVERSAL_DATA_FOR_REHYDRATION__ script."""
    match = re.search(
        r'<script[^>]+id="__UNIVERSAL_DATA_FOR_REHYDRATION__"[^>]*>(.*?)</script>',
        html,
        re.DOTALL,
    )
    if not match:
        return None, None

    try:
        data = json.loads(match.group(1))
    except json.JSONDecodeError:
        return None, None

    default_scope = data.get("__DEFAULT_SCOPE__", {})
    user_detail = default_scope.get("webapp.user-detail", {})
    user_info = user_detail.get("userInfo", {}).get("user", {})

    sec_uid = user_info.get("secUid")
    uid = user_info.get("id")
    if sec_uid:
        return str(sec_uid), (str(uid) if uid else None)

    # Fallback: search JSON string for uniqueId match
    pattern = re.compile(
        rf'"uniqueId"\s*:\s*"{re.escape(username)}"[^}}]{{0,500}}?"secUid"\s*:\s*"([^"]+)"',
        re.IGNORECASE,
    )
    fallback_match = pattern.search(match.group(1))
    if fallback_match:
        return fallback_match.group(1), None
    return None, None


def _parse_story_items(payload: dict[str, Any], username: str) -> list[StoryItem]:
    raw_items = payload.get("itemList") or payload.get("aweme_list") or []
    stories: list[StoryItem] = []

    for item in raw_items:
        story_id = str(item.get("id") or item.get("aweme_id") or "")
        if not story_id:
            continue

        created_at = int(item.get("createTime") or item.get("create_time") or 0)
        desc = str(item.get("desc") or "").strip()

        # Video story
        video = item.get("video") or {}
        urls: list[str] = []
        for key in ("playAddr", "downloadAddr"):
            val = video.get(key)
            if isinstance(val, str) and val.startswith("http"):
                urls.append(val)
        play_struct = video.get("PlayAddrStruct") or video.get("play_addr") or {}
        for u in play_struct.get("UrlList") or play_struct.get("url_list") or []:
            if isinstance(u, str) and u.startswith("http") and u not in urls:
                urls.append(u)

        if urls:
            stories.append(
                StoryItem(
                    story_id=story_id,
                    username=username,
                    created_at=created_at,
                    media_urls=urls,
                    is_photo=False,
                    description=desc,
                )
            )
            continue

        # Photo story fallback
        image_post = item.get("imagePost") or {}
        images = image_post.get("images") or []
        photo_urls: list[str] = []
        for img in images:
            img_url_list = (img.get("imageURL") or {}).get("urlList") or []
            if img_url_list:
                photo_urls.append(str(img_url_list[0]))
        if photo_urls:
            stories.append(
                StoryItem(
                    story_id=story_id,
                    username=username,
                    created_at=created_at,
                    media_urls=photo_urls,
                    is_photo=True,
                    description=desc,
                )
            )

    return stories


class TikTokStoryClient:
    """Fetches TikTok stories for public or followed private accounts."""

    def __init__(self, cookies_file: Path, headless: bool = True) -> None:
        self.cookies_file = cookies_file
        self.headless = headless

    def _load_optional_cookies(self) -> list[dict[str, Any]]:
        if not self.cookies_file.exists():
            logger.info(
                "Cookies file %s not found; continuing without login (public accounts only).",
                self.cookies_file,
            )
            return []
        return load_playwright_cookies(self.cookies_file)

    async def fetch_stories(self, username: str) -> list[StoryItem]:
        """Fetch active stories for `username` without triggering a story view."""
        username = username.lstrip("@").strip()
        cookies = self._load_optional_cookies()

        async with async_playwright() as p:
            browser = await p.chromium.launch(
                headless=self.headless,
                args=["--disable-blink-features=AutomationControlled"],
            )
            context: BrowserContext = await browser.new_context(
                user_agent=_DEFAULT_USER_AGENT,
                viewport={"width": 1280, "height": 800},
                locale="en-US",
            )
            if cookies:
                await context.add_cookies(cookies)
            page: Page = await context.new_page()
            await page.route("**/*", _block_view_tracking)

            captured_payloads: list[dict[str, Any]] = []

            async def _on_response(response: Any) -> None:
                if "/api/story/item_list" in response.url:
                    try:
                        data = await response.json()
                        if isinstance(data, dict):
                            captured_payloads.append(data)
                    except Exception:
                        pass

            page.on("response", _on_response)

            try:
                profile_url = f"https://www.tiktok.com/@{username}"
                logger.info("Loading profile page (without opening story): %s", profile_url)
                await page.goto(profile_url, wait_until="domcontentloaded", timeout=45000)
                await page.wait_for_timeout(2500)

                html = await page.content()
                sec_uid, uid = _extract_user_ids_from_html(html, username)
                if not sec_uid:
                    raise RuntimeError(
                        f"Could not resolve secUid for @{username}. "
                        "Cookies may be expired, account may not exist, or TikTok served a CAPTCHA."
                    )

                # If TikTok didn't auto-fetch story list, call the story API inside the browser context.
                if not captured_payloads:
                    params = {
                        "aid": "1988",
                        "app_language": "en",
                        "count": "30",
                        "cursor": "0",
                        "loadType": "1",
                        "secUid": sec_uid,
                    }
                    if uid:
                        params["authorId"] = uid
                    api_url = f"https://www.tiktok.com/api/story/item_list/?{urlencode(params)}"
                    api_result = await page.evaluate(
                        """async (url) => {
                            const resp = await fetch(url, { credentials: 'include' });
                            const text = await resp.text();
                            try {
                                return { status: resp.status, data: JSON.parse(text) };
                            } catch {
                                return { status: resp.status, raw: text.slice(0, 300) };
                            }
                        }""",
                        api_url,
                    )
                    if api_result.get("status") != 200 or "data" not in api_result:
                        raise RuntimeError(
                            f"TikTok story API returned status={api_result.get('status')}: "
                            f"{api_result.get('raw', 'unknown error')}"
                        )
                    captured_payloads.append(api_result["data"])

                all_stories: dict[str, StoryItem] = {}
                for payload in captured_payloads:
                    for story in _parse_story_items(payload, username):
                        all_stories[story.story_id] = story

                return sorted(all_stories.values(), key=lambda s: s.created_at)
            finally:
                await context.close()
                await browser.close()

    async def download_story(self, story: StoryItem, download_dir: Path) -> list[Path]:
        """Download story media directly from CDN URL(s) to disk."""
        user_dir = download_dir / story.username
        user_dir.mkdir(parents=True, exist_ok=True)

        cookies = self._load_optional_cookies()
        headers = {
            "User-Agent": _DEFAULT_USER_AGENT,
            "Referer": "https://www.tiktok.com/",
        }
        if cookies:
            headers["Cookie"] = "; ".join(f"{c['name']}={c['value']}" for c in cookies)

        saved_paths: list[Path] = []
        async with httpx.AsyncClient(headers=headers, follow_redirects=True, timeout=120.0) as client:
            if not story.is_photo:
                target = user_dir / f"{story.story_id}.mp4"
                last_err: Exception | None = None
                for url in story.media_urls:
                    try:
                        resp = await client.get(url)
                        resp.raise_for_status()
                        target.write_bytes(resp.content)
                        saved_paths.append(target)
                        break
                    except Exception as exc:
                        last_err = exc
                if not saved_paths:
                    raise RuntimeError(
                        f"Failed to download video story {story.story_id}: {last_err}"
                    )
            else:
                for idx, url in enumerate(story.media_urls, start=1):
                    target = user_dir / f"{story.story_id}_{idx}.jpg"
                    resp = await client.get(url)
                    resp.raise_for_status()
                    target.write_bytes(resp.content)
                    saved_paths.append(target)

        return saved_paths
