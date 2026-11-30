"""Mission-clock helpers: parse scenario times, roll over midnight, format and check windows."""

import re
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

_TIME_RE = re.compile(r"^\s*(\d{1,2}):(\d{2})(?::(\d{2}))?\s*$")


def parse_clock(text: str) -> time:
    """'00:01' or '23:58:30' -> time. Raises ValueError on anything else."""
    m = _TIME_RE.match(text)
    if not m:
        raise ValueError(f"invalid time '{text}', expected HH:MM or HH:MM:SS")
    hh, mm, ss = int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)
    if hh > 23 or mm > 59 or ss > 59:
        raise ValueError(f"invalid time '{text}'")
    return time(hh, mm, ss)


class MissionClock:
    """Turns a sequence of wall-clock times into increasing datetimes.

    Scenario files give only times of day. When a time is earlier than the previous one
    by more than `rollover_threshold`, we assume midnight passed and move to the next day
    (23:58 -> 00:01 is +3 minutes, not -23 hours). Smaller backward steps are kept as
    out-of-order input so the caller can flag them.
    """

    def __init__(self, start_date: date, tz: ZoneInfo, rollover_threshold: timedelta = timedelta(hours=12)):
        self.day = start_date
        self.tz = tz
        self.threshold = rollover_threshold
        self.last: datetime | None = None

    def at(self, t: time) -> datetime:
        candidate = datetime.combine(self.day, t, tzinfo=self.tz)
        if self.last is not None and self.last - candidate > self.threshold:
            self.day = self.day + timedelta(days=1)
            candidate = datetime.combine(self.day, t, tzinfo=self.tz)
        if self.last is None or candidate > self.last:
            self.last = candidate
        return candidate


def hhmm(ts: datetime, tz: ZoneInfo) -> str:
    return ts.astimezone(tz).strftime("%H:%M")


def in_daily_window(ts: datetime, tz: ZoneInfo, start: time, end: time) -> bool:
    """True if the local time of `ts` is in [start, end). Handles windows that cross midnight."""
    local = ts.astimezone(tz).time()
    if start <= end:
        return start <= local < end
    return local >= start or local < end
