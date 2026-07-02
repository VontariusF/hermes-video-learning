"""Cadence helpers for the Monday/Wednesday/Friday control loop."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Dict, Iterable, List, Optional


WEEKLY_CADENCE = {
    0: "expand-prioritize-topic-map",
    2: "midweek-quality-check",
    4: "weekly-digest-and-drift-review",
}


def cadence_for_day(day: date) -> Optional[str]:
    return WEEKLY_CADENCE.get(day.weekday())


def should_run(day: date) -> bool:
    return day.weekday() in WEEKLY_CADENCE


def next_cadence_day(day: date) -> date:
    for offset in range(1, 8):
        candidate = day + timedelta(days=offset)
        if should_run(candidate):
            return candidate
    return day + timedelta(days=7)


def timer_oncalendar(hour: int = 9, minute: int = 0, second: int = 0, timezone: str = "America/New_York") -> str:
    """Return a systemd OnCalendar expression for Mon/Wed/Fri."""
    return f"Mon,Wed,Fri *-*-* {hour:02d}:{minute:02d}:{second:02d} {timezone}"


def weekly_message_for_day(day: date) -> str:
    cadence = cadence_for_day(day)
    if cadence == "expand-prioritize-topic-map":
        return "Monday: expand and prioritize the topic map."
    if cadence == "midweek-quality-check":
        return "Wednesday: quality check and backlog adjustment."
    if cadence == "weekly-digest-and-drift-review":
        return "Friday: digest, drift review, and next-week proposals."
    return "No scheduled control message for this day."

