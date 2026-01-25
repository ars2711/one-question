"""Week and rollover utilities."""

from __future__ import annotations

import os
from datetime import date, timedelta


def _get_switch_date() -> date:
    # 5 weeks from Jan 25, 2026 is roughly March 1, 2026.
    # Allow overriding via env var.
    s = os.environ.get("DAILY_MODE_START_DATE", "2026-03-01")
    try:
        return date.fromisoformat(s)
    except ValueError:
        return date(2026, 3, 1)


def is_daily_mode(today: date | None = None) -> bool:
    if today is None:
        today = date.today()
    return today >= _get_switch_date()


def current_week_start_date(today: date | None = None) -> str:
    """Return the ISO date string for the current period's start.
    
    If in daily mode, returns today.
    If in weekly mode, returns Monday of the current week.
    """
    if today is None:
        today = date.today()

    if is_daily_mode(today):
        return today.isoformat()

    # Monday=0 ... Sunday=6
    start = today - timedelta(days=today.weekday())
    return start.isoformat()


def label_for_week_start(week_start_iso: str) -> str:
    """Return a display label for the period."""
    try:
        d = date.fromisoformat(week_start_iso)
        # Check if this date falls in the daily mode period for correct labeling
        # (Though simpler to just check if it looks like a Monday? No, daily can run on Monday).
        # We'll rely on the global switch date.
        if is_daily_mode(d):
            # Format: "Jan 25, 2026" or "Today" if today?
            # Let's stick to "January 25, 2026"
            return d.strftime("%B %d, %Y")
    except ValueError:
        pass
        
    return f"Week of {week_start_iso}"


def week_expires_at_iso(week_start_iso: str) -> str:
    """Return ISO datetime (UTC) when a period expires.

    Weekly: 7 days.
    Daily: 1 day (24 hours).
    """
    start = date.fromisoformat(week_start_iso)
    
    if is_daily_mode(start):
        expires = start + timedelta(days=1)
    else:
        expires = start + timedelta(days=7)
        
    # Store as UTC midnight for simplicity.
    return f"{expires.isoformat()}T00:00:00+00:00"
