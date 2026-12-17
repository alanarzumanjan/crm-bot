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
