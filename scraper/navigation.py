"""Playwright-based navigation helpers for the OWFG ESS4 schedule page."""
import logging
from typing import List

from playwright.sync_api import Page, Locator

logger = logging.getLogger("shiftscrape")

# URL template for the ESS4 schedule page. The {store_id} placeholder is filled
# from the per-user `store_id` parameter passed into navigate_to_schedule.
# Callers MUST validate store_id is digits-only/short before passing it in —
# this string is interpolated into a URL.
ESS_SCHEDULE_URL_TEMPLATE = "https://star.owfg.com/ess/rp/{store_id}/ESS4#Taskflow.ESS-four:mtSchedule"


def navigate_to_schedule(page: Page, store_id: str) -> bool:
    """
    Navigate to the ESS4 schedule page for the given store.

    Args:
        page: Logged-in Playwright Page instance.
        store_id: 4-digit store identifier (per-user). Callers MUST validate
            this is digits-only and short before calling — it is interpolated
            into the ESS URL.

    Returns:
        True if navigation successful, False otherwise.
    """
    # Auto-accept any JS dialogs (e.g. session/alert popups) the portal may raise.
    # Playwright dedupes listeners per-page, so re-registering across attempts is safe.
    page.on("dialog", lambda d: d.accept())

    url = ESS_SCHEDULE_URL_TEMPLATE.format(store_id=store_id)

    for attempt in range(3):
        try:
            logger.info("Navigating to ESS4 schedule page (attempt %d)...", attempt + 1)
            page.goto(url, wait_until="domcontentloaded")

            # Give any alert popups a moment to surface and auto-dismiss.
            page.wait_for_timeout(2 * 1000)

            page.locator("table").first.wait_for(state="visible", timeout=20_000)

            # Allow the schedule grid to finish rendering.
            page.wait_for_timeout(6 * 1000)

            logger.info("Schedule page loaded successfully")
            return True

        except Exception as e:
            logger.warning("Attempt %d failed: %s", attempt + 1, str(e))
            if attempt < 2:
                page.wait_for_timeout(3 * 1000)

    logger.error("Failed to navigate to schedule page after 3 attempts")
    return False


def click_next_week(page: Page) -> bool:
    """
    Click the next week button to navigate to the following week.

    Args:
        page: Playwright Page on the schedule page.

    Returns:
        True if a next-week control was clicked, False otherwise.
    """
    try:
        # Primary: try common selectors for a "next" affordance.
        primary = page.locator(
            "button[title*='next' i], a[title*='next' i], "
            "button[aria-label*='next' i], "
            "[class*='next'], [class*='forward'], [class*='right-arrow']"
        )

        candidates: List[Locator] = []
        primary_count = primary.count()
        for i in range(primary_count):
            candidates.append(primary.nth(i))

        # Fallback: scan all buttons / links for arrow glyphs or "Next" text.
        if primary_count == 0:
            all_clickable = page.locator("button, a")
            for i in range(all_clickable.count()):
                btn = all_clickable.nth(i)
                try:
                    btn_text = btn.inner_text().strip()
                except Exception:
                    continue
                if btn_text in [">", "›", "»", "Next", "→"] or "next" in btn_text.lower():
                    candidates.append(btn)

        for btn in candidates:
            try:
                if btn.is_visible() and btn.is_enabled():
                    btn.click()
                    page.wait_for_timeout(2 * 1000)  # Wait for page to update
                    return True
            except Exception:
                continue

        return False

    except Exception as e:
        logger.error("Error clicking next week: %s", str(e))
        return False
