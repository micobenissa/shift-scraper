"""Playwright-based schedule extraction for the OWFG ESS4 portal."""
import logging
import re
from typing import Dict, List, Optional

from playwright.sync_api import Page

from .navigation import click_next_week

logger = logging.getLogger("shiftscrape")


def extract_single_week(page: Page) -> Optional[Dict]:
    """
    Extract a single week's schedule data from the current view.

    Args:
        page: Playwright Page on the schedule page.

    Returns:
        Dictionary containing single week's schedule data, or None on failure.
    """
    week_data: Dict = {
        "week_dates": [],
        "scheduled_hours": [],
        "punched_hours": [],
        "shifts": [],
        "total_scheduled": "0.00 hr",
        "total_punched": "0.00 hr",
    }

    try:
        tables = page.locator("table")
        table_count = tables.count()

        schedule_table = None
        for i in range(table_count):
            table = tables.nth(i)
            header_text = table.inner_text()
            if "Sun" in header_text or "Mon" in header_text or "Tue" in header_text:
                schedule_table = table
                break

        if schedule_table is None:
            return None

        # Extract column headers (dates)
        headers = schedule_table.locator("th, [role='columnheader']").all()
        for header in headers:
            text = header.inner_text().strip().replace("\n", " ")
            if text and any(day in text for day in ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]):
                week_data["week_dates"].append(text)

        # Extract rows
        rows = schedule_table.locator("tr, [role='row']").all()

        for row in rows:
            row_text = row.inner_text().strip()
            cells = row.locator("td, [role='cell']").all()

            if "Scheduled Hour" in row_text:
                cell_texts = [c.inner_text().strip().replace("\n", " ") for c in cells]
                for text in cell_texts:
                    if "hr" in text.lower():
                        week_data["total_scheduled"] = text
                        break
                week_data["scheduled_hours"] = cell_texts[1:] if len(cell_texts) > 1 else []

            elif "Punched Hour" in row_text:
                cell_texts = [c.inner_text().strip().replace("\n", " ") for c in cells]
                for text in cell_texts:
                    if "hr" in text.lower():
                        week_data["total_punched"] = text
                        break
                week_data["punched_hours"] = cell_texts[1:] if len(cell_texts) > 1 else []

            elif any(char.isdigit() for char in row_text) and (
                ":" in row_text or "AM" in row_text or "PM" in row_text
            ):
                shift_cells: List[str] = []
                for c in cells:
                    t = c.inner_text().strip().replace("\n", " ")
                    if t:
                        shift_cells.append(t)
                if shift_cells:
                    week_data["shifts"].append(shift_cells)

        return week_data

    except Exception as e:
        logger.error("Error extracting single week: %s", str(e))
        return None


def extract_schedule_data(page: Page, num_weeks: int = 3) -> Optional[Dict]:
    """
    Extract multiple weeks of schedule data from the ESS4 page.

    Args:
        page: Playwright Page on the schedule page.
        num_weeks: Number of weeks to extract (default 3).

    Returns:
        Dictionary containing schedule data or None if extraction fails.
    """
    try:
        logger.info("Extracting schedule data (%d weeks)...", num_weeks)

        weeks: List[Dict] = []

        for week_num in range(1, num_weeks + 1):
            if week_num == 1:
                logger.info("Extracting Week %d...", week_num)
                week = extract_single_week(page)
            else:
                logger.info("Navigating to Week %d...", week_num)
                if click_next_week(page):
                    page.wait_for_timeout(2 * 1000)  # Wait for content to load
                    week = extract_single_week(page)
                else:
                    logger.info("Could not navigate to Week %d", week_num)
                    week = None

            if week:
                logger.info("Week %d: %s", week_num, ", ".join(week["week_dates"]))
                weeks.append(week)
            elif week_num == 1:
                logger.error("Could not extract Week 1")
                return None

        # Combine the data
        schedule_data: Dict = {
            "weeks": weeks,
            "week_dates": [],
            "scheduled_hours": [],
            "punched_hours": [],
            "shifts": [],
        }

        # Also keep legacy week1/week2/week3 keys for compatibility
        for i, w in enumerate(weeks, 1):
            schedule_data[f"week{i}"] = w
            schedule_data["week_dates"] += w["week_dates"]
            schedule_data["scheduled_hours"] += w["scheduled_hours"]
            schedule_data["punched_hours"] += w["punched_hours"]
            schedule_data["shifts"] += w["shifts"]

        # Calculate combined totals
        def extract_hours(text: str) -> float:
            """Extract numeric hours from text like 'Scheduled Hours 7.50 hrs'."""
            matches = re.findall(r"(\d+\.?\d*)\s*hr", text.lower())
            if matches:
                return float(matches[-1])  # Get the last number before 'hr'
            return 0.0

        total_scheduled = sum(extract_hours(w["total_scheduled"]) for w in weeks)
        total_punched = sum(extract_hours(w["total_punched"]) for w in weeks)
        schedule_data["total_scheduled"] = f"{total_scheduled:.2f} hrs"
        schedule_data["total_punched"] = f"{total_punched:.2f} hrs"

        return schedule_data

    except Exception as e:
        logger.error("Failed to extract schedule data: %s", str(e))
        return None
