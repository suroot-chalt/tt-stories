"""Load TikTok session cookies from JSON or Netscape cookies.txt for Playwright."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


_SAME_SITE_MAP = {
    "strict": "Strict",
    "lax": "Lax",
    "none": "None",
    "no_restriction": "None",
    "unspecified": "Lax",
}


def _normalize_same_site(raw: str | None) -> str:
    if not raw:
        return "Lax"
    return _SAME_SITE_MAP.get(str(raw).strip().lower(), "Lax")


def _load_json_cookies(raw_text: str) -> list[dict[str, Any]]:
    data = json.loads(raw_text)
    if isinstance(data, dict) and "cookies" in data:
        data = data["cookies"]
    if not isinstance(data, list):
        raise ValueError("JSON cookies file must contain a list of cookie objects.")

    cookies: list[dict[str, Any]] = []
    for item in data:
        name = item.get("name")
        value = item.get("value")
        domain = item.get("domain")
        if not (name and value is not None and domain):
            continue

        cookie: dict[str, Any] = {
            "name": str(name),
            "value": str(value),
            "domain": str(domain),
            "path": str(item.get("path") or "/"),
            "httpOnly": bool(item.get("httpOnly", False)),
            "secure": bool(item.get("secure", True)),
            "sameSite": _normalize_same_site(item.get("sameSite")),
        }
        expires = item.get("expirationDate") or item.get("expires")
        if isinstance(expires, (int, float)) and expires > 0:
            cookie["expires"] = int(expires)
        cookies.append(cookie)
    return cookies


def _load_netscape_cookies(raw_text: str) -> list[dict[str, Any]]:
    cookies: list[dict[str, Any]] = []
    for line in raw_text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) < 7:
            continue
        domain, _flag, path, secure, expires, name, value = parts[:7]
        cookie: dict[str, Any] = {
            "name": name,
            "value": value.rstrip("\r\n"),
            "domain": domain,
            "path": path or "/",
            "secure": secure.upper() == "TRUE",
            "sameSite": "Lax",
        }
        try:
            exp_int = int(float(expires))
            if exp_int > 0:
                cookie["expires"] = exp_int
        except ValueError:
            pass
        cookies.append(cookie)
    return cookies


def parse_playwright_cookies_text(raw_text: str, source_name: str = "cookies") -> list[dict[str, Any]]:
    """Parse cookies from JSON or Netscape cookies.txt text into Playwright format."""
    cleaned = raw_text.strip()
    if not cleaned:
        raise ValueError(f"Cookies content is empty ({source_name})")

    if cleaned.startswith("[") or cleaned.startswith("{"):
        cookies = _load_json_cookies(cleaned)
    else:
        cookies = _load_netscape_cookies(cleaned)

    if not cookies:
        raise ValueError(f"No valid cookies parsed from {source_name}")
    return cookies


def load_playwright_cookies(cookies_path: Path) -> list[dict[str, Any]]:
    """Parse cookies from JSON or Netscape cookies.txt into Playwright format."""
    if not cookies_path.exists():
        raise FileNotFoundError(
            f"Cookies file not found: {cookies_path}. "
            "Export your logged-in TikTok cookies to this path to access private/follower-only stories."
        )

    raw_text = cookies_path.read_text(encoding="utf-8")
    return parse_playwright_cookies_text(raw_text, source_name=str(cookies_path))
