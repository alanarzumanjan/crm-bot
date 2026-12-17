from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from crm_bot.slots import Schedule, days_with_slots, free_slots

RIGA = ZoneInfo("Europe/Riga")
MIN30 = timedelta(minutes=30)
HOUR = timedelta(hours=1)

# Monday 2027-01-11 .. Sunday 2027-01-17
MONDAY = date(2027, 1, 11)
SATURDAY = date(2027, 1, 16)
LONG_AGO = datetime(2000, 1, 1, tzinfo=timezone.utc)

WEEKDAYS_10_14 = {wd: (time(10), time(14)) for wd in range(5)}


def at(day: date, hh: int, mm: int = 0) -> datetime:
    return datetime(day.year, day.month, day.day, hh, mm, tzinfo=RIGA)


def hhmm(slots: list[datetime]) -> list[str]:
    return [s.astimezone(RIGA).strftime("%H:%M") for s in slots]


def schedule(**kwargs) -> Schedule:
    return Schedule(hours=kwargs.pop("hours", WEEKDAYS_10_14), tz=RIGA, **kwargs)


def test_empty_day_gives_full_grid():
    slots = free_slots(schedule(), MONDAY, MIN30, [], LONG_AGO)
    assert hhmm(slots) == ["10:00", "10:30", "11:00", "11:30", "12:00", "12:30", "13:00", "13:30"]


def test_service_must_end_by_closing():
    slots = free_slots(schedule(), MONDAY, HOUR, [], LONG_AGO)
    assert hhmm(slots)[-1] == "13:00"


def test_booking_blocks_overlapping_starts():
    busy = [(at(MONDAY, 11), at(MONDAY, 12))]
    slots = free_slots(schedule(), MONDAY, HOUR, busy, LONG_AGO)
    # 10:30 would end at 11:30, 11:30 would start inside the booking
    assert hhmm(slots) == ["10:00", "12:00", "12:30", "13:00"]


def test_back_to_back_is_free():
    busy = [(at(MONDAY, 10), at(MONDAY, 10, 30))]
    slots = free_slots(schedule(), MONDAY, MIN30, busy, LONG_AGO)
    assert hhmm(slots)[0] == "10:30"


def test_booking_in_utc_is_compared_correctly():
    # 09:00 UTC is 11:00 in Riga in winter
    busy = [(datetime(2027, 1, 11, 9, tzinfo=timezone.utc), datetime(2027, 1, 11, 9, 30, tzinfo=timezone.utc))]
    slots = free_slots(schedule(), MONDAY, MIN30, busy, LONG_AGO)
    assert "11:00" not in hhmm(slots)
    assert "10:30" in hhmm(slots) and "11:30" in hhmm(slots)


def test_past_slots_are_hidden():
    slots = free_slots(schedule(), MONDAY, MIN30, [], earliest=at(MONDAY, 12, 10))
    assert hhmm(slots) == ["12:30", "13:00", "13:30"]


def test_weekday_without_hours_is_closed():
    assert free_slots(schedule(), SATURDAY, MIN30, [], LONG_AGO) == []


def test_day_off_range_is_closed():
    s = schedule(days_off=[(date(2027, 1, 12), date(2027, 1, 13))])
    assert free_slots(s, date(2027, 1, 12), MIN30, [], LONG_AGO) == []
    assert free_slots(s, date(2027, 1, 13), MIN30, [], LONG_AGO) == []
    assert free_slots(s, date(2027, 1, 14), MIN30, [], LONG_AGO) != []


def test_service_longer_than_day_has_no_slots():
    assert free_slots(schedule(), MONDAY, timedelta(hours=5), [], LONG_AGO) == []


def test_non_positive_duration_is_an_error():
    with pytest.raises(ValueError):
        free_slots(schedule(), MONDAY, timedelta(0), [], LONG_AGO)


def test_custom_step():
    s = schedule(step=timedelta(minutes=15))
    assert hhmm(free_slots(s, MONDAY, MIN30, [], LONG_AGO))[:3] == ["10:00", "10:15", "10:30"]


def test_opening_not_on_grid_starts_from_opening():
    s = schedule(hours={0: (time(9, 45), time(11))})
    assert hhmm(free_slots(s, MONDAY, MIN30, [], LONG_AGO)) == ["09:45", "10:15"]


def test_summer_time_is_handled():
    # Riga is UTC+3 in summer: 10:00 local is 07:00 UTC
    summer_monday = date(2027, 6, 7)
    first = free_slots(schedule(), summer_monday, MIN30, [], LONG_AGO)[0]
    assert first.astimezone(timezone.utc).hour == 7


def test_days_with_slots_skips_full_and_closed_days():
    full_tuesday = [(at(date(2027, 1, 12), 10), at(date(2027, 1, 12), 14))]
    days = days_with_slots(schedule(), MONDAY, 7, MIN30, full_tuesday, LONG_AGO)
    assert days == [MONDAY, date(2027, 1, 13), date(2027, 1, 14), date(2027, 1, 15)]


def test_days_with_slots_drops_today_when_it_is_over():
    days = days_with_slots(schedule(), MONDAY, 2, MIN30, [], earliest=at(MONDAY, 13, 45))
    assert days == [date(2027, 1, 12)]


def test_break_is_not_bookable():
    s = schedule(breaks={0: (time(12), time(13))}, hours={0: (time(10), time(14))})
    slots = hhmm(free_slots(s, MONDAY, HOUR, [], LONG_AGO))
    # 11:30 would run into the break, 12:00 and 12:30 are inside it
    assert slots == ["10:00", "10:30", "11:00", "13:00"]


def test_break_applies_only_to_its_weekday():
    s = schedule(breaks={1: (time(11), time(12))})
    assert "11:00" in hhmm(free_slots(s, MONDAY, MIN30, [], LONG_AGO))
