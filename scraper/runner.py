"""Orchestrates the full scrape pipeline using Playwright sync API."""
import logging
from dataclasses import dataclass
from typing import Callable, Optional, Dict

from playwright.sync_api import sync_playwright

import config
from .login import login
from .navigation import navigate_to_schedule
from .extract import extract_schedule_data

logger = logging.getLogger("shiftscrape")

StepCallback = Optional[Callable[[str], None]]


@dataclass
class ScrapeResult:
    success: bool
    schedule_data: Optional[Dict] = None
    error: Optional[str] = None


def _emit(cb: StepCallback, step: str) -> None:
    if cb is None:
        return
    try:
        cb(step)
    except Exception:
        logger.exception("on_step callback raised; ignoring")


def run_scrape(
    tm_id: str,
    tm_password: str,
    store_id: str,
    on_step: StepCallback = None,
) -> ScrapeResult:
    """Run end-to-end scrape. Returns a ScrapeResult — never raises.

    on_step is invoked with a phase name: 'launching', 'login', 'navigating',
    'extracting'. Errors in the callback are swallowed.
    """
    try:
        _emit(on_step, "launching")
        with sync_playwright() as p:
            browser = p.chromium.launch(
                headless=config.HEADLESS_MODE,
                args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu"],
            )
            try:
                context = browser.new_context(viewport={"width": 1920, "height": 1080})
                context.set_default_timeout(config.PAGE_LOAD_TIMEOUT * 1000)
                page = context.new_page()

                _emit(on_step, "login")
                logger.info("STEP 1: Login")
                if not login(page, tm_id, tm_password):
                    return ScrapeResult(success=False, error="Login failed")

                _emit(on_step, "navigating")
                logger.info("STEP 2: Navigate to schedule")
                if not navigate_to_schedule(page, store_id):
                    return ScrapeResult(success=False, error="Navigation to schedule failed")

                _emit(on_step, "extracting")
                logger.info("STEP 3: Extract schedule data")
                data = extract_schedule_data(page)
                if not data:
                    return ScrapeResult(success=False, error="Schedule extraction failed")

                logger.info("Scrape complete")
                return ScrapeResult(success=True, schedule_data=data)
            finally:
                browser.close()

    except Exception as e:
        logger.exception("Unexpected error during scrape")
        return ScrapeResult(success=False, error=f"{type(e).__name__}: {e}")
