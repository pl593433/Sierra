"""Explicit exchange session calendars for point-in-time research."""
from bisect import bisect_right
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from core.local_data import user_file

_KEYS = {"exchange", "segment", "timezone", "source", "covered_from", "covered_through", "sessions"}


def iso_day(value):
    if not isinstance(value, str):
        raise ValueError("Supply an ISO date in YYYY-MM-DD form.")
    result = date.fromisoformat(value)
    if result.isoformat() != value:
        raise ValueError("Supply an ISO date in YYYY-MM-DD form.")
    return result


def utc_instant(value):
    if not isinstance(value, str) or len(value) > 50:
        raise ValueError("Supply a timezone-aware ISO timestamp.")
    stamp = datetime.fromisoformat(value)
    if stamp.utcoffset() is None:
        raise ValueError("Supply a timezone-aware ISO timestamp.")
    return stamp.astimezone(timezone.utc)


@dataclass(frozen=True, slots=True)
class Session:
    label: date
    opens: datetime
    closes: datetime


class SessionCalendar:
    """Dates omitted from declared coverage are treated as scheduled closures."""

    def __init__(self, data):
        if not isinstance(data, dict) or set(data) != _KEYS:
            raise ValueError("A calendar must supply exchange, segment, timezone, source, coverage dates and sessions.")
        self.exchange = self._label(data["exchange"], 16)
        self.segment = self._label(data["segment"], 32)
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", self.exchange + self.segment):
            raise ValueError("Use an exchange and segment code.")
        try:
            self.zone = ZoneInfo(self._label(data["timezone"], 80))
        except ZoneInfoNotFoundError as exc:
            raise ValueError("Unknown calendar time zone.") from exc
        self.source = self._label(data["source"], 240)
        self.first = iso_day(data["covered_from"])
        self.last = iso_day(data["covered_through"])
        if not 0 <= (self.last - self.first).days <= 3660:
            raise ValueError("Calendar coverage must span at most 3,661 dates.")
        rows = data["sessions"]
        if not isinstance(rows, list) or len(rows) > 3661:
            raise ValueError("Supply up to 3,661 session rows.")
        sessions = []
        for row in rows:
            if not isinstance(row, list) or len(row) != 3:
                raise ValueError("Use [session date, open instant, close instant] for each row.")
            label, opens, closes = iso_day(row[0]), utc_instant(row[1]), utc_instant(row[2])
            if not self.first <= label <= self.last or not timedelta(0) < closes - opens <= timedelta(days=1):
                raise ValueError("A session lies outside the declared date or duration bounds.")
            if closes.astimezone(self.zone).date() != label:
                raise ValueError("Session date must match the exchange-local close date.")
            sessions.append(Session(label, opens, closes))
        sessions.sort(key=lambda record: record.opens)
        self.sessions = tuple(sessions)
        self._by_date = {record.label: record for record in sessions}
        if len(self._by_date) != len(sessions) or any(
            a.closes > b.opens or a.label >= b.label for a, b in zip(sessions, sessions[1:])
        ):
            raise ValueError("The calendar contains duplicate or overlapping sessions.")
        self._opens = tuple(record.opens for record in sessions)

    @staticmethod
    def _label(value, size):
        if not isinstance(value, str) or not 0 < len(value.strip()) <= size or any(not c.isprintable() for c in value):
            raise ValueError("A calendar label is missing or invalid.")
        return value.strip()

    def _metadata(self):
        return {"exchange": self.exchange, "segment": self.segment,
                "timezone": self.zone.key, "source": self.source,
                "source_status": "caller_supplied_calendar",
                "covered_from": self.first.isoformat(), "covered_through": self.last.isoformat()}

    def inspect(self, value):
        instant = utc_instant(value)
        local_day = instant.astimezone(self.zone).date()
        position = bisect_right(self._opens, instant)
        recent = self.sessions[position - 1] if position else None
        active = recent is not None and instant < recent.closes
        if active:
            status = "scheduled_open"
        elif not self.first <= local_day <= self.last:
            status = "coverage_unknown"
        elif local_day in self._by_date:
            status = "outside_session_hours"
        else:
            status = "scheduled_closed"
        following = self.sessions[position] if position < len(self.sessions) else None
        return {**self._metadata(), "status": status,
                "at_utc": instant.isoformat(),
                "active_session": recent.label.isoformat() if active else None,
                "next_known_open_utc": following.opens.isoformat() if following else None,
                "limitation": "Scheduled hours only. Live halts, outages, and extraordinary changes are not verified."}

    def coverage(self, observed_days, start, end):
        if start > end or (end - start).days > 3660:
            raise ValueError("Calendar coverage range is invalid.")
        known_start, known_end = max(start, self.first), min(end, self.last)
        expected = {day for day in self._by_date if start <= day <= end}
        observed = set(observed_days)
        unexpected = {day for day in observed if known_start <= day <= known_end and day not in expected}
        return {**self._metadata(),
                "full_requested_range_covered": self.first <= start <= end <= self.last,
                "expected_session_count_in_coverage": len(expected),
                "missing_sessions_in_coverage": [day.isoformat() for day in sorted(expected - observed)],
                "unexpected_dates_in_coverage": [day.isoformat() for day in sorted(unexpected)],
                "observations_outside_coverage": [day.isoformat() for day in sorted(
                    day for day in observed if not known_start <= day <= known_end
                )]}


def load_calendar(name):
    """Read an explicitly supplied JSON schedule within Sierra user files."""
    if not isinstance(name, str) or not name.strip() or len(name) > 400 or Path(name).suffix.casefold() != ".json":
        raise ValueError("Select a calendar JSON file from Given Data or My Files.")
    path = user_file(name)
    with path.open("rb") as handle:
        content = handle.read(768_001)
    if len(content) > 768_000:
        raise ValueError("Calendar JSON exceeds the size limit.")
    try:
        return SessionCalendar(json.loads(content))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("Calendar file is not valid UTF JSON.") from exc
