"""India time, used by the emails and the website."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

# India has no daylight-saving time, so a fixed +05:30 offset is always right
# (and needs no extra timezone package on Windows).
IST = timezone(timedelta(hours=5, minutes=30), "IST")


def today_in_india() -> date:
    return datetime.now(IST).date()


def ago(then: date, today: date) -> str:
    """"today", "3 days ago", "2 weeks ago", "5 months ago"."""
    days = max(0, (today - then).days)
    if days == 0:
        return "today"
    if days == 1:
        return "yesterday"
    if days < 14:
        return f"{days} days ago"
    if days < 60:
        return f"{days // 7} weeks ago"
    if days < 365:
        return f"{days // 30} months ago"
    return "over a year ago"
