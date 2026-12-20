"""Launching browsers with Playwright, with fallbacks to installed Chrome / Edge."""
from __future__ import annotations

import os
import sys
import threading
from contextlib import contextmanager

from playwright.sync_api import sync_playwright

from ..config import BROWSER_PROFILE_DIR
from ..settings import get_settings


def win_event_loop_fix() -> None:
    """Playwright needs the Proactor event loop on Windows to start the browser process."""
    if sys.platform == "win32":
        import asyncio
        try:
            asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
        except Exception:  # noqa: BLE001
            pass


def _channels() -> list[str | None]:
    pref = (get_settings().get("browser_channel") or "").strip() or None
    order = [pref, None, "chrome", "msedge"]
    seen, out = set(), []
    for c in order:
        if c not in seen:
            seen.add(c)
            out.append(c)
    return out


def _launch_kwargs(channel: str | None) -> dict:
    kw: dict = {}
    exe = os.environ.get("IHUB_BROWSER_PATH")
    if exe:
        kw["executable_path"] = exe
    elif channel:
        kw["channel"] = channel
    return kw


def in_own_thread(fn):
    """Run fn in a fresh thread and return its result.

    Playwright's sync API allows only one session per thread, and an agent's thread already has one,
    so anything that opens a second browser (PDF export, reading a page) must run in its own thread."""
    box: dict = {}

    def work():
        try:
            box["value"] = fn()
        except BaseException as e:  # noqa: BLE001
            box["error"] = e

    t = threading.Thread(target=work, daemon=True, name="headless-browser")
    t.start()
    t.join()
    if "error" in box:
        raise box["error"]
    return box.get("value")


@contextmanager
def launch_headless():
    """A throwaway headless page for reading job pages and printing PDFs."""
    win_event_loop_fix()
    with sync_playwright() as pw:
        last = None
        browser = None
        for ch in _channels():
            try:
                browser = pw.chromium.launch(headless=True, **_launch_kwargs(ch))
                break
            except Exception as e:  # noqa: BLE001
                last = e
        if browser is None:
            raise RuntimeError(f"Could not start a browser. Run `python -m playwright install chromium`. ({last})")
        try:
            page = browser.new_page()
            yield page
        finally:
            browser.close()


def launch_agent_context(pw, profile_dir=None):
    """Persistent, visible browser so logins (e.g. Workday accounts) are remembered between runs."""
    s = get_settings()
    last = None
    for ch in _channels():
        try:
            return pw.chromium.launch_persistent_context(
                str(profile_dir or BROWSER_PROFILE_DIR),
                headless=bool(s.get("headless")),
                viewport={"width": 1280, "height": 900},
                accept_downloads=False,
                **_launch_kwargs(ch),
            )
        except Exception as e:  # noqa: BLE001
            last = e
    raise RuntimeError(f"Could not start a browser. Run `python -m playwright install chromium`. ({last})")
