#!/usr/bin/env python3
"""Continuous polling server to detect new TikTok stories and forward them to Telegram.

Also listens for Telegram commands/uploads:
- Send a new cookies.json / cookies.txt file directly in Telegram chat to update cookies remotely.
- Send /status or /check to inspect status or trigger an immediate scan.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import random
import signal
import sys
import time
from pathlib import Path

from src.config import Config
from src.cookies import parse_playwright_cookies_text
from src.sync import sync_all_users
from src.telegram_notifier import TelegramNotifier

_ALERT_COOLDOWN_SECONDS = 4 * 3600  # Avoid spamming Telegram more than once every 4 hours


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Continuously watch TikTok users for new stories and send them to Telegram."
    )
    parser.add_argument(
        "usernames",
        nargs="*",
        help="TikTok usernames (e.g. example_user). Defaults to TIKTOK_USERNAMES in .env.",
    )
    parser.add_argument(
        "--interval",
        type=int,
        default=None,
        help="Polling interval in seconds (overrides POLL_INTERVAL_SECONDS).",
    )
    parser.add_argument(
        "--no-telegram",
        action="store_true",
        help="Download only; do not send to Telegram.",
    )
    parser.add_argument(
        "--no-save",
        action="store_true",
        help="Delete local video/photo files after sending to Telegram.",
    )
    parser.add_argument(
        "--env",
        default=None,
        help="Optional path to .env file.",
    )
    return parser.parse_args()


def _cookies_status_text(cookies_file: Path) -> str:
    if not cookies_file.exists():
        return f"Missing ({cookies_file})"
    try:
        cookies = parse_playwright_cookies_text(cookies_file.read_text(encoding="utf-8"))
        has_session = any(c.get("name") == "sessionid" and c.get("value") for c in cookies)
        return f"OK ({len(cookies)} cookies, sessionid={'yes' if has_session else 'no'})"
    except Exception as exc:
        return f"Invalid ({exc})"


async def _handle_telegram_document(
    notifier: TelegramNotifier,
    cookies_file: Path,
    document: dict,
    wake_event: asyncio.Event,
    alert_state: dict[str, float],
) -> None:
    file_id = document.get("file_id")
    file_name = document.get("file_name") or "cookies.json"
    file_size = int(document.get("file_size") or 0)
    if not file_id:
        return

    # Ignore non-cookie documents (e.g. PDFs, videos, archives sent in a group)
    if not file_name.lower().endswith((".json", ".txt")):
        return
    if file_size > 512 * 1024:
        return

    try:
        raw_text = await notifier.download_file_text(file_id)
        parsed = parse_playwright_cookies_text(raw_text, source_name=file_name)
    except Exception as exc:
        await notifier.send_text(f"Khong doc duoc file cookie ({file_name}): {exc}")
        return

    cookies_file.parent.mkdir(parents=True, exist_ok=True)
    # Normalize to JSON so Playwright loads fast and consistently
    cookies_file.write_text(json.dumps(parsed, indent=2, ensure_ascii=False), encoding="utf-8")

    has_session = any(c.get("name") == "sessionid" and c.get("value") for c in parsed)
    alert_state["last_alert_at"] = 0.0
    wake_event.set()

    if has_session:
        await notifier.send_text(
            f"Da cap nhat {len(parsed)} cookies vao {cookies_file.name}. Dang quet lai story ngay..."
        )
    else:
        await notifier.send_text(
            f"Da luu {len(parsed)} cookies nhung KHONG thay 'sessionid' (co the chua dang nhap). "
            "Van se thu quet lai..."
        )


async def telegram_listener_loop(
    config: Config,
    usernames: list[str],
    interval: int,
    notifier: TelegramNotifier,
    stop_event: asyncio.Event,
    wake_event: asyncio.Event,
    alert_state: dict[str, float],
) -> None:
    offset: int | None = None
    allowed_chat_id = str(config.telegram_chat_id)
    logging.info("Telegram bot listener started (waiting for /status, /check, or cookies file)...")

    while not stop_event.is_set():
        try:
            updates = await notifier.get_updates(offset=offset, timeout=25)
            for upd in updates:
                offset = upd["update_id"] + 1
                msg = upd.get("message") or {}
                chat_id = str((msg.get("chat") or {}).get("id", ""))
                if chat_id != allowed_chat_id:
                    continue

                if "document" in msg:
                    await _handle_telegram_document(
                        notifier=notifier,
                        cookies_file=config.cookies_file,
                        document=msg["document"],
                        wake_event=wake_event,
                        alert_state=alert_state,
                    )
                    continue

                text = (msg.get("text") or "").strip().lower()
                if text.startswith("/check"):
                    wake_event.set()
                    await notifier.send_text("Dang kich hoat quet story ngay...")
                elif text.startswith("/status") or text.startswith("/help"):
                    await notifier.send_text(
                        "\n".join(
                            [
                                "TikTok Story Watcher đang chạy",
                                f"Theo dõi: {', '.join('@' + u for u in usernames)}",
                                f"Chu kỳ: {interval}s",
                                f"Cookies: {_cookies_status_text(config.cookies_file)}",
                                "",
                                "Lệnh: /check (quét ngay), /status",
                                "Hoặc gửi trực tiếp file cookies.json vào đây để cập nhật cookie.",
                            ]
                        )
                    )
        except asyncio.CancelledError:
            break
        except Exception as exc:
            logging.warning("Telegram listener error: %s", exc)
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=10)
            except asyncio.TimeoutError:
                pass


async def watcher_loop(
    config: Config,
    usernames: list[str],
    interval: int,
    send_telegram: bool,
    keep_downloads: bool,
    notifier: TelegramNotifier | None,
    stop_event: asyncio.Event,
    wake_event: asyncio.Event,
    alert_state: dict[str, float],
) -> None:
    while not stop_event.is_set():
        wake_event.clear()
        try:
            summary = await sync_all_users(
                config,
                usernames,
                send_telegram=send_telegram,
                keep_downloads=keep_downloads,
            )
            if not summary.errors:
                alert_state["last_alert_at"] = 0.0
            elif notifier is not None:
                now = time.time()
                if now - alert_state["last_alert_at"] >= _ALERT_COOLDOWN_SECONDS:
                    alert_state["last_alert_at"] = now
                    err_lines = "\n".join(f"- @{u}: {msg}" for u, msg in summary.errors.items())
                    await notifier.send_text(
                        "⚠️ Lỗi khi quét TikTok Story (có thể cookie đã hết hạn hoặc bị CAPTCHA):\n"
                        f"{err_lines}\n\n"
                        "👉 Chạy `make login` trên máy tính rồi gửi thẳng file `cookies.json` vào đây để cập nhật."
                    )
        except Exception as exc:
            logging.exception("Unexpected error in polling cycle: %s", exc)

        # Wait for `interval + jitter`, or wake up early on stop_event / wake_event
        sleep_seconds = interval + random.uniform(0, 15)
        logging.info("Next check in %.0fs...", sleep_seconds)
        wait_stop = asyncio.create_task(stop_event.wait())
        wait_wake = asyncio.create_task(wake_event.wait())
        try:
            await asyncio.wait(
                {wait_stop, wait_wake},
                timeout=sleep_seconds,
                return_when=asyncio.FIRST_COMPLETED,
            )
        finally:
            wait_stop.cancel()
            wait_wake.cancel()


async def run_server(
    config: Config,
    usernames: list[str],
    interval: int,
    send_telegram: bool,
    keep_downloads: bool,
) -> None:
    stop_event = asyncio.Event()
    wake_event = asyncio.Event()
    alert_state = {"last_alert_at": 0.0}
    loop = asyncio.get_running_loop()

    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop_event.set)

    notifier = (
        TelegramNotifier(config.telegram_bot_token, config.telegram_chat_id)
        if send_telegram
        else None
    )

    logging.info(
        "Starting TikTok story watcher for %s (interval=%ds, telegram=%s, keep_downloads=%s)",
        ", ".join(f"@{u}" for u in usernames),
        interval,
        send_telegram,
        keep_downloads,
    )

    tasks = [
        asyncio.create_task(
            watcher_loop(
                config=config,
                usernames=usernames,
                interval=interval,
                send_telegram=send_telegram,
                keep_downloads=keep_downloads,
                notifier=notifier,
                stop_event=stop_event,
                wake_event=wake_event,
                alert_state=alert_state,
            )
        )
    ]
    if notifier is not None:
        tasks.append(
            asyncio.create_task(
                telegram_listener_loop(
                    config=config,
                    usernames=usernames,
                    interval=interval,
                    notifier=notifier,
                    stop_event=stop_event,
                    wake_event=wake_event,
                    alert_state=alert_state,
                )
            )
        )

    await stop_event.wait()
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    logging.info("Watcher stopped gracefully.")


def main() -> int:
    args = parse_args()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    config = Config.from_env(args.env)
    usernames = [u.lstrip("@").strip() for u in args.usernames if u.strip()] or config.usernames
    if not usernames:
        logging.error("No usernames provided. Pass usernames on CLI or set TIKTOK_USERNAMES in .env.")
        return 1

    interval = max(30, args.interval) if args.interval else config.poll_interval_seconds
    keep_downloads = False if args.no_save else config.keep_downloads
    asyncio.run(
        run_server(
            config=config,
            usernames=usernames,
            interval=interval,
            send_telegram=not args.no_telegram,
            keep_downloads=keep_downloads,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
