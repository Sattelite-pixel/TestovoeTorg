"""Playwright browser session for Ozon antibot bypass."""

from __future__ import annotations

import logging
import os
import random
import time
from pathlib import Path
from typing import Optional

from playwright.sync_api import BrowserContext, Page, Playwright, sync_playwright

logger = logging.getLogger(__name__)

DEFAULT_PROFILE_DIR = Path(".browser_profile")
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/122.0.0.0 Safari/537.36"
)


class OzonBrowserSession:
    """Manages a Playwright browser context with persistent cookies."""

    def __init__(
        self,
        profile_dir: Path | str = DEFAULT_PROFILE_DIR,
        headless: Optional[bool] = None,
        channel: Optional[str] = None,
    ) -> None:
        self.profile_dir = Path(profile_dir)
        self.headless = (
            headless
            if headless is not None
            else os.getenv("OZON_HEADLESS", "false").lower() in {"1", "true", "yes"}
        )
        self.channel = channel or os.getenv("OZON_BROWSER_CHANNEL") or "chrome"
        self._playwright: Optional[Playwright] = None
        self._context: Optional[BrowserContext] = None

    def __enter__(self) -> OzonBrowserSession:
        self.start()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    @property
    def context(self) -> BrowserContext:
        if self._context is None:
            raise RuntimeError("Browser session is not started")
        return self._context

    def start(self) -> None:
        if self._context is not None:
            return

        self.profile_dir.mkdir(parents=True, exist_ok=True)
        self._playwright = sync_playwright().start()

        launch_kwargs = {
            "user_data_dir": str(self.profile_dir),
            "headless": self.headless,
            "locale": "ru-RU",
            "timezone_id": "Europe/Moscow",
            "viewport": {"width": 1920, "height": 1080},
            "user_agent": USER_AGENT,
            "args": [
                "--disable-blink-features=AutomationControlled",
                "--disable-dev-shm-usage",
                "--no-sandbox",
            ],
            "extra_http_headers": {
                "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
            },
        }

        try:
            self._context = self._playwright.chromium.launch_persistent_context(
                channel=self.channel,
                **launch_kwargs,
            )
        except Exception as exc:
            logger.warning("Chrome channel unavailable (%s), falling back to bundled Chromium", exc)
            self._context = self._playwright.chromium.launch_persistent_context(**launch_kwargs)

        page = self._context.pages[0] if self._context.pages else self._context.new_page()
        self._warm_up(page)

    def _warm_up(self, page: Page) -> None:
        """Open homepage and wait until antibot challenge passes."""
        logger.info("Warming up Ozon session...")
        page.goto("https://www.ozon.ru/", wait_until="domcontentloaded", timeout=90_000)

        for attempt in range(30):
            title = page.title()
            blocked_markers = ("Antibot", "Подождите", "Challenge", "Доступ ограничен")
            if any(marker in title for marker in blocked_markers):
                delay = random.uniform(1.5, 2.5)
                logger.debug("Antibot page detected (%r), waiting %.1fs", title, delay)
                time.sleep(delay)
                continue

            if "Ozon" in title or "OZON" in title:
                logger.info("Session ready: %r", title)
                return

            time.sleep(2)

        raise RuntimeError(
            "Failed to pass Ozon antibot challenge. "
            "Try running with OZON_HEADLESS=false or delete .browser_profile and retry."
        )

    def close(self) -> None:
        if self._context is not None:
            try:
                self._context.close()
            except Exception:
                logger.exception("Error closing browser context")
            self._context = None

        if self._playwright is not None:
            try:
                self._playwright.stop()
            except Exception:
                logger.exception("Error stopping Playwright")
            self._playwright = None

    @staticmethod
    def human_delay(min_seconds: float = 1.5, max_seconds: float = 3.5) -> None:
        time.sleep(random.uniform(min_seconds, max_seconds))
