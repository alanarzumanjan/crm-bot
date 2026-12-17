"""Free time slots for booking. Pure functions: no Telegram, no database.

All datetimes are timezone-aware. Working hours and days off are in the
master's local time (Schedule.tz); bookings can come in any zone (the
database returns UTC)."""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

Interval = tuple[datetime, datetime]


@dataclass(frozen=True)
class Schedule:
    # weekday (0 = Monday) -> (opening, closing); a missing weekday is a day off
    hours: Mapping[int, tuple[time, time]]
    tz: ZoneInfo
    # inclusive date ranges when the master does not work
    days_off: Sequence[tuple[date, date]] = field(default_factory=tuple)
    step: timedelta = timedelta(minutes=30)
    # weekday -> (break start, break end), e.g. lunch
    breaks: Mapping[int, tuple[time, time]] = field(default_factory=dict)

    def is_day_off(self, day: date) -> bool:
        return any(start <= day <= end for start, end in self.days_off)

    def working_interval(self, day: date) -> Interval | None:
        if self.is_day_off(day) or day.weekday() not in self.hours:
            return None
        opening, closing = self.hours[day.weekday()]
        return (
            datetime.combine(day, opening, tzinfo=self.tz),
            datetime.combine(day, closing, tzinfo=self.tz),
        )

    def break_interval(self, day: date) -> Interval | None:
        if day.weekday() not in self.breaks:
            return None
        start, end = self.breaks[day.weekday()]
        return datetime.combine(day, start, tzinfo=self.tz), datetime.combine(day, end, tzinfo=self.tz)


def overlaps(start: datetime, end: datetime, busy: Iterable[Interval]) -> bool:
    """Half-open intervals: a booking ending at 10:30 does not block 10:30."""
    return any(start < b_end and b_start < end for b_start, b_end in busy)


def free_slots(
    schedule: Schedule,
    day: date,
    duration: timedelta,
    busy: Iterable[Interval],
    earliest: datetime,
) -> list[datetime]:
    """Start times on `day` where a service of `duration` fits.

    Slots start at opening time and go every `schedule.step`. A slot is free
    when it ends by closing time, starts no earlier than `earliest` (now plus
    any lead time the caller wants) and does not overlap a busy interval.
    """
    if duration <= timedelta(0):
        raise ValueError("duration must be positive")

    interval = schedule.working_interval(day)
    if interval is None:
        return []
    opening, closing = interval

    busy = [(s, e) for s, e in busy if s < closing and opening < e]
    pause = schedule.break_interval(day)
    if pause:
        busy.append(pause)
    slots = []
    start = opening
    while start + duration <= closing:
        if start >= earliest and not overlaps(start, start + duration, busy):
            slots.append(start)
        start += schedule.step
    return slots


def days_with_slots(
    schedule: Schedule,
    first_day: date,
    count: int,
    duration: timedelta,
    busy: Iterable[Interval],
    earliest: datetime,
) -> list[date]:
    """Days among the next `count` days, starting at `first_day`, that have
    at least one free slot."""
    busy = list(busy)
    days = (first_day + timedelta(days=i) for i in range(count))
    return [d for d in days if free_slots(schedule, d, duration, busy, earliest)]
