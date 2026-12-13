"""Login to OWFG TM Portal via Playwright."""
import logging
from playwright.sync_api import Page, TimeoutError as PlaywrightTimeoutError

import config

logger = logging.getLogger("shiftscrape")


def _dump_state(page: Page, label: str) -> None:
    """Log page URL + truncated HTML for post-mortem of a login failure."""
    try:
        url = page.url
    except Exception:
        url = "<unavailable>"
    try:
        body = page.content()
        snippet = body[:1200].replace("\n", " ").replace("\r", " ")
    except Exception as exc:  # noqa: BLE001
        snippet = f"<page.content() failed: {exc}>"
    logger.error("LOGIN DIAG [%s] url=%s body[0:1200]=%s", label, url, snippet)


def login(page: Page, tm_id: str, password: str) -> bool:
    try:
        logger.info("Navigating to TM Portal login page...")
        page.goto(config.TM_PORTAL_LOGIN_URL, wait_until="domcontentloaded")

        tm_id_field = page.locator("input[type='text']").first
        tm_id_field.wait_for(state="visible", timeout=15_000)
        tm_id_field.fill(tm_id)
        logger.info("Entered Team Member ID: %s", tm_id)

        password_field = page.locator("input[type='password']").first
        if password_field.count() == 0:
            inputs = page.locator("input[type='text']")
            if inputs.count() < 2:
                logger.error("Could not find password field")
                _dump_state(page, "no-password-field")
                return False
            password_field = inputs.nth(1)

        password_field.fill(password)
        logger.info("Entered password")

        password_field.press("Enter")
        logger.info("Submitted login form")

        # Use a predicate, not a glob. Playwright's URL globs don't reliably
        # match query-string segments like "?id=my-profile" across all SDK
        # versions; a lambda compares against the live page.url and works
        # whether the redirect fired before or after we armed the watcher.
        try:
            page.wait_for_url(
                lambda url: "my-profile" in url,
                timeout=45_000,
            )
        except PlaywrightTimeoutError:
            _dump_state(page, "no-my-profile-redirect")
            raise

        logger.info("Login successful! Redirected to profile page.")
        return True

    except PlaywrightTimeoutError as e:
        logger.error("Login timed out: %s", e)
        return False
    except Exception as e:
        logger.error("Login failed: %s", e)
        return False
