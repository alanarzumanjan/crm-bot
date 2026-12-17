"""Parsing of master command arguments. Pure functions, ValueError on bad input."""

import re
from dataclasses import dataclass
from datetime import date, time
from decimal import Decimal, InvalidOperation

WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def parse_weekday(text: str) -> int:
    key = text.strip().lower()[:3]
    if key not in WEEKDAYS:
        raise ValueError(f"unknown weekday: {text}")
    return WEEKDAYS.index(key)


def parse_time(text: str) -> time:
    m = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?", text.strip())
    if not m:
        raise ValueError(f"bad time: {text}")
    hour, minute = int(m[1]), int(m[2] or 0)
    if hour > 23 or minute > 59:
        raise ValueError(f"bad time: {text}")
    return time(hour, minute)


def parse_time_range(text: str) -> tuple[time, time]:
    parts = re.split(r"\s*-\s*", text.strip())
    if len(parts) != 2:
        raise ValueError(f"bad range: {text}")
    start, end = parse_time(parts[0]), parse_time(parts[1])
    if start >= end:
        raise ValueError("start must be before end")
    return start, end


def parse_date(text: str, today: date) -> date:
    """DD.MM or DD.MM.YYYY. Without a year, the next such date from today."""
    m = re.fullmatch(r"(\d{1,2})\.(\d{1,2})(?:\.(\d{4}))?", text.strip())
    if not m:
        raise ValueError(f"bad date: {text}")
    day, month = int(m[1]), int(m[2])
    if m[3]:
        return date(int(m[3]), month, day)
    candidate = date(today.year, month, day)
    return candidate if candidate >= today else date(today.year + 1, month, day)


@dataclass(frozen=True)
class DayOffArgs:
    date_from: date
    date_to: date
    note: str | None


def parse_day_off(text: str, today: date) -> DayOffArgs:
    """"20.01", "20.01-22.01" or either followed by a note."""
    if not text.strip():
        raise ValueError("date is required")
    head, _, note = text.strip().partition(" ")
    first, _, last = head.partition("-")
    date_from = parse_date(first, today)
    date_to = parse_date(last, date_from) if last else date_from
    if date_to < date_from:
        raise ValueError("end date is before start date")
    return DayOffArgs(date_from, date_to, note.strip() or None)


def parse_price(text: str) -> Decimal:
    try:
        price = Decimal(text.strip().replace(",", "."))
    except InvalidOperation:
        raise ValueError(f"bad price: {text}") from None
    if price < 0 or price != price.quantize(Decimal("0.01")):
        raise ValueError(f"bad price: {text}")
    return price


def parse_duration(text: str) -> int:
    if not text.strip().isdigit() or int(text) <= 0:
        raise ValueError(f"bad duration: {text}")
    return int(text)


def parse_names(text: str) -> tuple[str, str, str]:
    """"Haircut | Griezums | Стрижка" -> (en, lv, ru)."""
    names = tuple(part.strip() for part in text.split("|"))
    if len(names) != 3 or not all(names):
        raise ValueError("names must be: English | Latvian | Russian")
    return names


@dataclass(frozen=True)
class NewService:
    duration_min: int
    price: Decimal
    name_en: str
    name_lv: str
    name_ru: str


def parse_new_service(text: str) -> NewService:
    """"30 15 Haircut | Griezums | Стрижка"."""
    parts = text.strip().split(maxsplit=2)
    if len(parts) != 3:
        raise ValueError("usage: minutes price English | Latvian | Russian")
    en, lv, ru = parse_names(parts[2])
    return NewService(parse_duration(parts[0]), parse_price(parts[1]), en, lv, ru)


def parse_id(text: str) -> int:
    value = text.strip().lstrip("#")
    if not value.isdigit():
        raise ValueError(f"bad id: {text}")
    return int(value)


@dataclass(frozen=True)
class HoursArgs:
    weekday: int
    # None when the day is closed
    hours: tuple[time, time] | None
    pause: tuple[time, time] | None = None


def parse_hours(text: str) -> HoursArgs:
    """"mon off", "mon 10:00-19:00" or "mon 10:00-19:00 break 13:00-14:00"."""
    day_text, _, rest = text.strip().partition(" ")
    weekday = parse_weekday(day_text)
    rest = rest.strip()
    if rest.lower() == "off":
        return HoursArgs(weekday, None)
    hours_text, _, break_text = rest.partition(" break ")
    hours = parse_time_range(hours_text)
    pause = parse_time_range(break_text) if break_text else None
    if pause and not (hours[0] <= pause[0] and pause[1] <= hours[1]):
        raise ValueError("break must be inside working hours")
    return HoursArgs(weekday, hours, pause)


def parse_contact(text: str) -> tuple[str | None, str | None]:
    """"Anna +371 2000 0000" -> ("Anna", "+37120000000"). Both parts optional."""
    text = text.strip()
    m = re.search(r"(\+?\d[\d\s-]{5,}\d)$", text)
    if not m:
        return text or None, None
    phone = re.sub(r"[\s-]", "", m[1])
    name = text[: m.start()].strip()
    return name or None, phone


@dataclass(frozen=True)
class ManualBooking:
    day: date
    start: time
    service_id: int
    name: str | None
    phone: str | None


def parse_manual_booking(text: str, today: date) -> ManualBooking:
    """"18.12 14:00 1 Anna +37120000000"."""
    parts = text.strip().split(maxsplit=3)
    if len(parts) < 3:
        raise ValueError("usage: date time service_id [name] [phone]")
    name, phone = parse_contact(parts[3]) if len(parts) == 4 else (None, None)
    return ManualBooking(
        parse_date(parts[0], today), parse_time(parts[1]), parse_id(parts[2]), name, phone
    )


@dataclass(frozen=True)
class BlockArgs:
    day: date
    start: time
    end: time
    note: str | None


def parse_block(text: str, today: date) -> BlockArgs:
    """"18.12 13:00-14:00 lunch"."""
    parts = text.strip().split(maxsplit=2)
    if len(parts) < 2:
        raise ValueError("usage: date start-end [note]")
    start, end = parse_time_range(parts[1])
    return BlockArgs(parse_date(parts[0], today), start, end, parts[2].strip() if len(parts) == 3 else None)
