"""Week and rollover utilities."""

from __future__ import annotations

from datetime import date, timedelta


def current_week_start_date(today: date | None = None) -> str:
    """Return the ISO date string for the current week's start (Monday)."""
    if today is None:
        today = date.today()

    # Monday=0 ... Sunday=6
    start = today - timedelta(days=today.weekday())
    return start.isoformat()


def label_for_week_start(week_start_iso: str) -> str:
    # Keep it simple and readable.
    return f"Week of {week_start_iso}"


def week_expires_at_iso(week_start_iso: str) -> str:
    """Return ISO datetime (UTC) when a week expires.

    Policy: expire exactly 7 days after week_start at 00:00.
    """
    start = date.fromisoformat(week_start_iso)
    expires = start + timedelta(days=7)
    # Store as UTC midnight for simplicity.
    return f"{expires.isoformat()}T00:00:00+00:00"
