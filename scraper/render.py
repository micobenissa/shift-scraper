"""Pure render and formatting helpers for schedule data.

This module contains zero browser-driver dependencies. Everything here is a
pure data transformation: it takes a schedule_data dict produced by the
scraper and returns plain text or HTML for delivery (email today, PWA
endpoint tomorrow).

All scraped strings interpolated into HTML output are escaped with
html.escape(..., quote=True) to prevent XSS when this HTML is served to a
browser from a FastAPI endpoint.
"""

import re
import html
from typing import Dict


def get_schedule_as_text(schedule_data: Dict) -> str:
    """
    Convert schedule data to a readable text format.

    Args:
        schedule_data: Dictionary containing schedule information

    Returns:
        Formatted text representation of the schedule
    """
    if not schedule_data:
        return "No schedule data available"

    weeks = schedule_data.get("weeks", [])
    num_weeks = len(weeks)

    lines = []
    lines.append("=" * 60)
    lines.append(f"YOUR {num_weeks}-WEEK SCHEDULE")
    lines.append("=" * 60)
    lines.append("")

    # Total hours summary
    lines.append(f"Total Scheduled Hours ({num_weeks} weeks): {schedule_data['total_scheduled']}")
    lines.append(f"Total Punched Hours ({num_weeks} weeks): {schedule_data['total_punched']}")
    lines.append("")

    # Each week
    for week_num, week in enumerate(weeks, 1):
        if week and week["week_dates"]:
            lines.append("-" * 60)
            lines.append(f"WEEK {week_num}: " + " | ".join(week["week_dates"]))
            lines.append("-" * 60)
            lines.append(f"  Scheduled: {week['total_scheduled']}")

            for i, date in enumerate(week["week_dates"]):
                hours = week["scheduled_hours"][i] if i < len(week["scheduled_hours"]) else "-"
                lines.append(f"    {date}: {hours}")
            lines.append("")

    # Shift details
    if schedule_data["shifts"]:
        lines.append("-" * 60)
        lines.append("SHIFT DETAILS:")
        lines.append("-" * 40)
        for shift in schedule_data["shifts"]:
            lines.append(f"  {' | '.join(shift)}")

    lines.append("")
    lines.append("=" * 60)

    return "\n".join(lines)


def _parse_shift_cell(raw: str) -> str:
    """Parse a raw cell like '12:00 pm - 08:00 pm SOF-Produce-DS 1234 Example Store 7.50 hrs'
    into just the time range, or '-' if empty."""
    if not raw or not raw.strip():
        return ""
    m = re.search(r'(\d{1,2}:\d{2}\s*[ap]m\s*-\s*\d{1,2}:\d{2}\s*[ap]m)', raw, re.IGNORECASE)
    return m.group(1).strip() if m else ""


def _build_week_rows(week_data: Dict) -> str:
    """Build simple rows for one week."""
    if not week_data or not week_data["week_dates"]:
        return ""

    rows = ""
    for i, d in enumerate(week_data["week_dates"]):
        raw = week_data["scheduled_hours"][i] if i < len(week_data["scheduled_hours"]) else ""
        shift_time = _parse_shift_cell(raw)
        if shift_time:
            rows += f'<tr><td style="padding:10px 14px;border-bottom:1px solid #eee;color:#222;font-weight:bold;">{html.escape(d, quote=True)}</td>'
            rows += f'<td style="padding:10px 14px;border-bottom:1px solid #eee;color:#222;">{html.escape(shift_time, quote=True)}</td></tr>\n'
        else:
            rows += f'<tr><td style="padding:10px 14px;border-bottom:1px solid #eee;color:#999;">{html.escape(d, quote=True)}</td>'
            rows += '<td style="padding:10px 14px;border-bottom:1px solid #eee;color:#999;">-</td></tr>\n'
    return rows


def _calc_week_net_pay(week_data: Dict, hourly_wage: float, sunday_premium: float) -> float:
    """Estimate weekly take-home pay (Save-On-Foods AB, UFCW 401).
    Scraper hours already net of unpaid 30-min breaks.

    Args:
        week_data: Single week dict with `week_dates` and `scheduled_hours`.
        hourly_wage: Per-user base hourly wage in CAD.
        sunday_premium: Per-user extra-per-hour premium applied to Sunday hours.
    """
    if not week_data or not week_data.get("week_dates"):
        return 0.0

    reg_hours = 0.0
    sun_hours = 0.0
    for date_label, raw in zip(week_data["week_dates"], week_data["scheduled_hours"]):
        m = re.search(r'(\d+\.?\d*)\s*hr', raw.lower())
        if not m:
            continue
        hrs = float(m.group(1))
        if date_label.lower().startswith("sun"):
            sun_hours += hrs
        else:
            reg_hours += hrs

    total_hrs = reg_hours + sun_hours
    if total_hrs == 0:
        return 0.0

    gross = total_hrs * hourly_wage + sun_hours * sunday_premium
    union = 6.25 + 0.10 * total_hrs
    cpp = max(0.0, (gross - 67.31) * 0.0595)
    ei = gross * 0.0163
    return gross - union - cpp - ei


def get_schedule_as_html(schedule_data: Dict, hourly_wage: float = 15.00, sunday_premium: float = 1.00) -> str:
    """
    Convert schedule data to a clean, minimal HTML email.
    """
    if not schedule_data:
        return "<p>No schedule data available</p>"

    weeks = schedule_data.get("weeks", [])

    def get_hrs(week):
        if not week:
            return "0"
        m = re.findall(r'(\d+\.?\d*)\s*hr', week["total_scheduled"].lower())
        return m[-1] if m else "0"

    out = """<html><head></head>
<body style="font-family:Arial,Helvetica,sans-serif;background:#fff;color:#222;margin:0;padding:0;">
<div style="max-width:500px;margin:0 auto;padding:20px;">

<p style="font-size:22px;font-weight:bold;margin:0 0 4px 0;">My Schedule</p>
"""
    out += f'<p style="color:#888;font-size:14px;margin:0 0 24px 0;">{html.escape(schedule_data["total_scheduled"], quote=True)} total</p>\n'

    # Each week
    for week_num, week in enumerate(weeks, 1):
        if week and week["week_dates"]:
            out += f'<p style="font-size:14px;font-weight:bold;color:#888;margin:0 0 8px 0;text-transform:uppercase;letter-spacing:1px;">Week {week_num} &middot; {html.escape(get_hrs(week), quote=True)} hrs</p>\n'
            out += '<table style="width:100%;border-collapse:collapse;margin-bottom:4px;">\n'
            out += _build_week_rows(week)
            out += '</table>\n'
            net = _calc_week_net_pay(week, hourly_wage, sunday_premium)
            out += f'<p style="color:#888;font-size:12px;margin:0 0 24px 0;text-align:right;">Take Home: ${net:.2f}</p>\n'

    out += '</div></body></html>'
    return out
