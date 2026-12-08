#!/usr/bin/env python3
"""One-shot CLI script to scrape TikTok stories and download any unseen ones."""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys

from src.config import Config
from src.sync import sync_all_users


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Fetch active TikTok stories for user(s) and download unseen ones."
    )
    parser.add_argument(
        "usernames",
        nargs="*",
        help="TikTok usernames (e.g. example_user or @example_user). Defaults to TIKTOK_USERNAMES in .env.",
    )
    parser.add_argument(
        "--telegram",
        action="store_true",
        help="Also send newly downloaded stories to Telegram.",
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
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Enable debug logging.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    config = Config.from_env(args.env)
    usernames = [u.lstrip("@").strip() for u in args.usernames if u.strip()] or config.usernames
    if not usernames:
        logging.error("No usernames provided. Pass usernames on CLI or set TIKTOK_USERNAMES in .env.")
        return 1

    keep_downloads = False if args.no_save else config.keep_downloads
    summary = asyncio.run(
        sync_all_users(
            config,
            usernames,
            send_telegram=args.telegram,
            keep_downloads=keep_downloads,
        )
    )
    for user, (found, downloaded) in summary.results.items():
        print(f"@{user}: found={found}, newly_downloaded={downloaded}")
    for user, err in summary.errors.items():
        print(f"@{user}: ERROR: {err}", file=sys.stderr)
    return 1 if summary.errors and not summary.results else 0


if __name__ == "__main__":
    sys.exit(main())
