"""Cross-platform safe browser & web search automation (Linux & Windows)."""

from __future__ import annotations

import logging
import os
import platform
import shutil
import subprocess
import urllib.parse
import webbrowser

logger = logging.getLogger("jarvis.automation.browser")

IS_WINDOWS = platform.system() == "Windows"

KNOWN_SITES: dict[str, str] = {
    "youtube": "https://www.youtube.com",
    "google": "https://www.google.com",
    "github": "https://github.com",
    "gmail": "https://mail.google.com",
    "chatgpt": "https://chatgpt.com",
    "wikipedia": "https://www.wikipedia.org",
    "stackoverflow": "https://stackoverflow.com",
}


def _open_url_safe(url: str) -> tuple[bool, str]:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return False, f"Blocked unsafe or invalid URL: {url}"

    try:
        if IS_WINDOWS:
            os.startfile(url)  # type: ignore[attr-defined]
            logger.info("Opened URL (Windows): %s", url)
            return True, f"Opened {url}"

        opener = shutil.which("xdg-open")
        if opener:
            subprocess.Popen(
                [opener, url],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            logger.info("Opened URL: %s", url)
            return True, f"Opened {url}"

        if webbrowser.open(url):
            return True, f"Opened {url}"
        return False, "No browser opener available on this system."
    except OSError as exc:
        return False, f"Failed to open URL: {exc}"


def open_website(target: str) -> tuple[bool, str]:
    """Open a well-known website keyword or validated http(s) URL."""
    cleaned = target.strip().rstrip(".,!?")
    lower = cleaned.lower()
    if lower in KNOWN_SITES:
        return _open_url_safe(KNOWN_SITES[lower])

    if not lower.startswith(("http://", "https://")) and "." in lower and " " not in lower:
        cleaned = f"https://{cleaned}"
    return _open_url_safe(cleaned)


def search_web(query: str, site: str = "google") -> tuple[bool, str]:
    """Open a safe URL-encoded search query in the default browser."""
    cleaned = query.strip()
    if not cleaned:
        return False, "Please provide a search query."
    encoded = urllib.parse.quote_plus(cleaned)
    if site.lower() == "youtube":
        url = f"https://www.youtube.com/results?search_query={encoded}"
    else:
        url = f"https://www.google.com/search?q={encoded}"
    ok, msg = _open_url_safe(url)
    if ok:
        return True, f"Searching {site.title()} for \"{cleaned}\"."
    return False, msg
