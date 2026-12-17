from datetime import date, time
from decimal import Decimal

import pytest

from crm_bot.admin_parse import (
    parse_date,
    parse_day_off,
    parse_duration,
    parse_id,
    parse_new_service,
    parse_price,
    parse_time_range,
    parse_weekday,
)

TODAY = date(2027, 1, 11)


def test_weekday():
    assert parse_weekday("Mon") == 0
    assert parse_weekday("sunday") == 6
    with pytest.raises(ValueError):
        parse_weekday("xyz")


def test_time_range():
    assert parse_time_range("10:00-19:00") == (time(10), time(19))
    assert parse_time_range("9 - 18:30") == (time(9), time(18, 30))
    for bad in ["19:00-10:00", "10:00", "25:00-26:00", "10:61-11:00"]:
        with pytest.raises(ValueError):
            parse_time_range(bad)


def test_date_without_year_is_the_next_one():
    assert parse_date("20.01", TODAY) == date(2027, 1, 20)
    assert parse_date("05.01", TODAY) == date(2028, 1, 5)
    assert parse_date("11.01", TODAY) == TODAY
    assert parse_date("01.02.2027", TODAY) == date(2027, 2, 1)
    with pytest.raises(ValueError):
        parse_date("2027-01-20", TODAY)


def test_day_off():
    one = parse_day_off("20.01", TODAY)
    assert (one.date_from, one.date_to, one.note) == (date(2027, 1, 20), date(2027, 1, 20), None)
    span = parse_day_off("30.12-02.01 holidays", date(2027, 12, 1))
    assert (span.date_from, span.date_to, span.note) == (date(2027, 12, 30), date(2028, 1, 2), "holidays")
    with pytest.raises(ValueError):
        parse_day_off("", TODAY)
    with pytest.raises(ValueError):
        parse_day_off("22.01-20.01.2027", TODAY)


def test_price_and_duration():
    assert parse_price("15") == Decimal("15")
    assert parse_price("12,50") == Decimal("12.50")
    for bad in ["-1", "abc", "1.005"]:
        with pytest.raises(ValueError):
            parse_price(bad)
    assert parse_duration("45") == 45
    for bad in ["0", "-5", "1.5"]:
        with pytest.raises(ValueError):
            parse_duration(bad)


def test_new_service():
    s = parse_new_service("30 15 Haircut | Griezums | Стрижка")
    assert (s.duration_min, s.price, s.name_en, s.name_lv, s.name_ru) == (
        30, Decimal("15"), "Haircut", "Griezums", "Стрижка"
    )
    with pytest.raises(ValueError):
        parse_new_service("30 15 Haircut")
    with pytest.raises(ValueError):
        parse_new_service("30 15 Haircut | | Стрижка")


def test_id():
    assert parse_id("#12") == 12
    with pytest.raises(ValueError):
        parse_id("x")


def test_hours():
    from crm_bot.admin_parse import parse_hours

    assert parse_hours("sun off").hours is None
    h = parse_hours("mon 10:00-19:00 break 13:00-14:00")
    assert (h.weekday, h.hours, h.pause) == (0, (time(10), time(19)), (time(13), time(14)))
    assert parse_hours("tue 9-18").pause is None
    with pytest.raises(ValueError):
        parse_hours("mon 10:00-19:00 break 18:00-20:00")


def test_contact():
    from crm_bot.admin_parse import parse_contact

    assert parse_contact("Anna +371 2000 0000") == ("Anna", "+37120000000")
    assert parse_contact("Anna Berzina") == ("Anna Berzina", None)
    assert parse_contact("20000000") == (None, "20000000")
    assert parse_contact("") == (None, None)


def test_manual_booking_and_block():
    from crm_bot.admin_parse import parse_block, parse_manual_booking

    b = parse_manual_booking("18.01 14:00 1 Anna +37120000000", TODAY)
    assert (b.day, b.start, b.service_id, b.name, b.phone) == (
        date(2027, 1, 18), time(14), 1, "Anna", "+37120000000"
    )
    assert parse_manual_booking("18.01 14:00 2", TODAY).name is None
    with pytest.raises(ValueError):
        parse_manual_booking("18.01 14:00", TODAY)

    blk = parse_block("18.01 13:00-14:00 lunch", TODAY)
    assert (blk.day, blk.start, blk.end, blk.note) == (date(2027, 1, 18), time(13), time(14), "lunch")
    assert parse_block("18.01 13-14", TODAY).note is None
