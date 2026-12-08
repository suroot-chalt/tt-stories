#!/usr/bin/env python3
"""Open a browser window (or an existing Chrome profile) to get TikTok cookies."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

from playwright.async_api import async_playwright

from src.config import Config

_DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

_MAC_CHROME_USER_DATA = Path.home() / "Library" / "Application Support" / "Google" / "Chrome"


def list_chrome_profiles() -> list[tuple[str, str]]:
    """Return list of (directory_name, display_name) for local Chrome profiles on macOS."""
    if not _MAC_CHROME_USER_DATA.exists():
        return []
    profiles: list[tuple[str, str]] = []
    for entry in sorted(_MAC_CHROME_USER_DATA.iterdir()):
        if not entry.is_dir():
            continue
        if entry.name != "Default" and not entry.name.startswith("Profile "):
            continue
        display_name = entry.name
        prefs_file = entry / "Preferences"
        if prefs_file.exists():
            try:
                prefs = json.loads(prefs_file.read_text(encoding="utf-8"))
                name = prefs.get("profile", {}).get("name")
                accounts = prefs.get("account_info") or []
                email = accounts[0].get("email") if accounts else None
                if name and email:
                    display_name = f"{name} ({email})"
                elif name:
                    display_name = name
            except Exception:
                pass
        profiles.append((entry.name, display_name))
    return profiles


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Open TikTok in a browser so you can log in (or reuse an existing Chrome profile) and save cookies."
    )
    parser.add_argument(
        "--chrome-profile",
        default=None,
        help='Optional Chrome profile directory name (note: Chrome 136+ blocks remote debugging on the default User Data folder).',
    )
    parser.add_argument(
        "--list-profiles",
        action="store_true",
        help="List available local Chrome profiles and exit.",
    )
    parser.add_argument(
        "--out",
        default=None,
        help="Output cookies JSON path (defaults to COOKIES_FILE in .env or cookies.json).",
    )
    parser.add_argument(
        "--push",
        default=None,
        help="Optional scp destination to auto-upload cookies (overrides VPS_COOKIE_DEST in .env).",
    )
    parser.add_argument(
        "--env",
        default=None,
        help="Optional path to .env file.",
    )
    return parser.parse_args()


def _is_chrome_running() -> bool:
    """Check if Google Chrome is actively running on its default User Data dir.

    Cleans up stale Singleton* symlinks left behind by a killed/crashed Chrome process.
    """
    lock_file = _MAC_CHROME_USER_DATA / "SingletonLock"
    if not (lock_file.exists() or lock_file.is_symlink()):
        return False

    try:
        target = os.readlink(lock_file)
        pid_str = target.rsplit("-", 1)[-1]
        pid = int(pid_str)
        os.kill(pid, 0)
        return True
    except (OSError, ValueError):
        # Process is no longer alive; remove stale lock symlinks
        for name in ("SingletonLock", "SingletonCookie", "SingletonSocket"):
            stale = _MAC_CHROME_USER_DATA / name
            if stale.exists() or stale.is_symlink():
                stale.unlink(missing_ok=True)
        return False


async def interactive_login(output_path: Path, chrome_profile: str | None) -> None:
    async with async_playwright() as p:
        if chrome_profile:
            if not _MAC_CHROME_USER_DATA.exists():
                raise RuntimeError(f"Chrome user data dir not found: {_MAC_CHROME_USER_DATA}")
            if _is_chrome_running():
                raise RuntimeError(
                    "Google Chrome is currently running and locking its profile.\n"
                    "Please either:\n"
                    "  1) Quit Google Chrome completely (Cmd + Q) and run this command again, OR\n"
                    "  2) Run with --isolated to open a separate browser without closing Chrome:\n"
                    "     .venv/bin/python login.py --isolated"
                )
            print(f"Opening Google Chrome with profile '{chrome_profile}'...")
            try:
                context = await asyncio.wait_for(
                    p.chromium.launch_persistent_context(
                        user_data_dir=str(_MAC_CHROME_USER_DATA),
                        channel="chrome",
                        headless=False,
                        args=[
                            f"--profile-directory={chrome_profile}",
                            "--disable-blink-features=AutomationControlled",
                        ],
                    ),
                    timeout=20,
                )
            except asyncio.TimeoutError as exc:
                raise RuntimeError(
                    "Timed out opening Chrome profile. Make sure Chrome is completely quit (Cmd + Q) "
                    "or use: .venv/bin/python login.py --isolated"
                ) from exc
            except Exception as exc:
                raise RuntimeError(
                    f"Could not open Chrome profile '{chrome_profile}'. "
                    "Please quit Google Chrome completely (Cmd + Q) and try again."
                ) from exc
        else:
            local_profile = Path("data/browser_profile")
            local_profile.mkdir(parents=True, exist_ok=True)
            print("Opening Chromium with persistent profile (data/browser_profile)...")
            print("Please log in to your TikTok account in the browser window.")
            context = await p.chromium.launch_persistent_context(
                user_data_dir=str(local_profile),
                headless=False,
                user_agent=_DEFAULT_USER_AGENT,
                viewport={"width": 1280, "height": 850},
                args=["--disable-blink-features=AutomationControlled"],
            )

        page = context.pages[0] if context.pages else await context.new_page()
        await page.goto("https://www.tiktok.com/", wait_until="domcontentloaded")

        print("Checking/waiting for TikTok login cookie (sessionid)...")
        logged_in = False
        for idx in range(300):
            cookies = await context.cookies("https://www.tiktok.com")
            if any(c.get("name") == "sessionid" and c.get("value") for c in cookies):
                await page.wait_for_timeout(3000)
                logged_in = True
                break
            if idx == 2 and "/login" not in page.url:
                await page.goto("https://www.tiktok.com/login", wait_until="domcontentloaded")
            await asyncio.sleep(1)

        cookies = await context.cookies("https://www.tiktok.com")
        await context.close()

    if not logged_in:
        raise RuntimeError("Timed out waiting for TikTok login (sessionid cookie not found).")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(cookies, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Saved {len(cookies)} cookies to {output_path}")


def main() -> int:
    args = parse_args()
    if args.list_profiles:
        profiles = list_chrome_profiles()
        if not profiles:
            print("No local Chrome profiles found.")
        else:
            print("Available Chrome profiles:")
            for dir_name, display_name in profiles:
                print(f'  --chrome-profile "{dir_name}"  ->  {display_name}')
        return 0

    config = Config.from_env(args.env)
    output_path = Path(args.out) if args.out else config.cookies_file
    push_dest = args.push if args.push is not None else config.vps_cookie_dest
    try:
        asyncio.run(interactive_login(output_path, args.chrome_profile))
        if push_dest:
            print(f"Uploading {output_path} to {push_dest} via scp...")
            subprocess.run(["scp", str(output_path), push_dest], check=True)
            print("Uploaded cookies to VPS successfully.")
    except KeyboardInterrupt:
        print("\nCancelled.")
        return 1
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
