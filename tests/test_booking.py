from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from crm_bot import booking, repo
from crm_bot.booking import BookingNotFound, Rules, SlotUnavailable, TooLate, TooManyBookings

RIGA = ZoneInfo("Europe/Riga")
RULES = Rules(tz=RIGA, horizon_days=7, lead=timedelta(hours=1), step=timedelta(minutes=30))
# Sunday evening before the test week; Monday 2027-01-11 is the first working day
NOW = datetime(2027, 1, 10, 18, tzinfo=RIGA)
MONDAY = date(2027, 1, 11)


def at(day: date, hh: int, mm: int = 0) -> datetime:
    return datetime(day.year, day.month, day.day, hh, mm, tzinfo=RIGA)


@pytest.fixture
async def session(conn):
    async with AsyncSession(bind=conn, expire_on_commit=False) as s:
        await s.execute(
            text(
                "INSERT INTO services (name_lv, name_ru, name_en, duration_min, price) VALUES "
                "('Griezums', 'Стрижка', 'Haircut', 30, 15), "
                "('Bārda', 'Борода', 'Beard', 60, 10)"
            )
        )
        for weekday in range(5):
            await s.execute(
                text("INSERT INTO working_hours VALUES (:d, :s, :e)"),
                {"d": weekday, "s": time(10), "e": time(12)},
            )
        await s.commit()
        yield s


async def client(session, telegram_id=100):
    c, _ = await repo.get_or_create_client(session, telegram_id)
    return c


async def test_get_or_create_client_is_idempotent(session):
    first, created = await repo.get_or_create_client(session, 7)
    again, created_again = await repo.get_or_create_client(session, 7)
    assert created and not created_again
    assert first.id == again.id


async def test_available_days_skip_weekend_and_days_off(session):
    await session.execute(text("INSERT INTO day_off (date_from, date_to) VALUES ('2027-01-13', '2027-01-13')"))
    days = await booking.available_days(session, RULES, 1, NOW)
    assert days == [MONDAY, date(2027, 1, 12), date(2027, 1, 14), date(2027, 1, 15)]


async def test_book_and_time_disappears(session):
    c = await client(session)
    created, service = await booking.book(session, RULES, c, 1, at(MONDAY, 10), NOW)
    assert service.name_en == "Haircut"
    assert created.ends_at == at(MONDAY, 10, 30)
    times = await booking.available_times(session, RULES, 1, MONDAY, NOW)
    assert at(MONDAY, 10) not in times


async def test_taken_time_is_rejected(session):
    await booking.book(session, RULES, await client(session, 1), 1, at(MONDAY, 10), NOW)
    with pytest.raises(SlotUnavailable):
        await booking.book(session, RULES, await client(session, 2), 2, at(MONDAY, 10), NOW)


async def test_time_outside_hours_is_rejected(session):
    with pytest.raises(SlotUnavailable):
        await booking.book(session, RULES, await client(session), 1, at(MONDAY, 12), NOW)


async def test_time_within_lead_is_rejected(session):
    now = at(MONDAY, 9, 30)
    with pytest.raises(SlotUnavailable):
        await booking.book(session, RULES, await client(session), 1, at(MONDAY, 10), now)


async def test_time_beyond_horizon_is_rejected(session):
    with pytest.raises(SlotUnavailable):
        await booking.book(session, RULES, await client(session), 1, at(MONDAY + timedelta(days=7), 10), NOW)


async def test_inactive_service_is_rejected(session):
    await session.execute(text("UPDATE services SET active = false WHERE id = 1"))
    with pytest.raises(SlotUnavailable):
        await booking.book(session, RULES, await client(session), 1, at(MONDAY, 10), NOW)


async def test_race_is_stopped_by_constraint(session, monkeypatch):
    """Simulates a second client passing the check before the first commits."""
    await booking.book(session, RULES, await client(session, 1), 1, at(MONDAY, 10), NOW)

    async def stale_times(*args, **kwargs):
        return [at(MONDAY, 10)]

    monkeypatch.setattr(booking, "available_times", stale_times)
    with pytest.raises(SlotUnavailable):
        await booking.book(session, RULES, await client(session, 2), 1, at(MONDAY, 10), NOW)
    # the outer transaction is still usable after the failed savepoint
    assert await session.scalar(text("SELECT count(*) FROM bookings")) == 1


async def test_utc_start_time_is_accepted(session):
    utc = at(MONDAY, 10).astimezone(timezone.utc)
    created, _ = await booking.book(session, RULES, await client(session), 1, utc, NOW)
    assert created.starts_at == at(MONDAY, 10)


async def test_delete_client_removes_bookings(session):
    c = await client(session)
    await booking.book(session, RULES, c, 1, at(MONDAY, 10), NOW)
    assert len(await repo.upcoming_bookings(session, c.id, NOW)) == 1
    await repo.delete_client(session, c.id)
    assert await session.scalar(text("SELECT count(*) FROM bookings")) == 0


async def test_new_client_takes_supported_telegram_language(session):
    ru, _ = await repo.get_or_create_client(session, 301, "ru")
    other, _ = await repo.get_or_create_client(session, 302, "de")
    await session.refresh(other)
    assert ru.language == "ru"
    assert other.language == "en"


async def test_client_cancel(session):
    owner, stranger = await client(session, 1), await client(session, 2)
    created, _ = await booking.book(session, RULES, owner, 1, at(MONDAY, 10), NOW)

    with pytest.raises(BookingNotFound):
        await booking.client_cancel(session, RULES, stranger.id, created.id, NOW)
    with pytest.raises(TooLate):
        await booking.client_cancel(session, RULES, owner.id, created.id, at(MONDAY, 8, 30))

    await booking.client_cancel(session, RULES, owner.id, created.id, NOW)
    assert created.status == "canceled_by_client"
    with pytest.raises(BookingNotFound):
        await booking.client_cancel(session, RULES, owner.id, created.id, NOW)


async def test_reschedule_moves_the_booking(session):
    c = await client(session)
    old, _ = await booking.book(session, RULES, c, 2, at(MONDAY, 10), NOW)  # 60 min
    # 10:30 overlaps the old booking itself, which must not block the move
    times = await booking.available_times(session, RULES, 2, MONDAY, NOW, exclude_id=old.id)
    assert at(MONDAY, 10, 30) in times

    _, new, _ = await booking.reschedule(session, RULES, c, old.id, at(MONDAY, 10, 30), NOW)
    assert old.status == "canceled_by_client"
    assert new.starts_at == at(MONDAY, 10, 30) and new.status == "active"


async def test_reschedule_to_taken_time_keeps_old_booking(session):
    c, other = await client(session, 1), await client(session, 2)
    old, _ = await booking.book(session, RULES, c, 1, at(MONDAY, 10), NOW)
    await booking.book(session, RULES, other, 1, at(MONDAY, 11), NOW)
    with pytest.raises(SlotUnavailable):
        await booking.reschedule(session, RULES, c, old.id, at(MONDAY, 11), NOW)
    await session.refresh(old)
    assert old.status == "active"
    assert await session.scalar(text("SELECT count(*) FROM bookings WHERE status = 'active'")) == 2


async def test_limit_of_active_bookings(session):
    rules = Rules(tz=RIGA, horizon_days=7, lead=timedelta(hours=1), step=timedelta(minutes=30), max_active=2)
    c = await client(session)
    first, _ = await booking.book(session, rules, c, 1, at(MONDAY, 10), NOW)
    await booking.book(session, rules, c, 1, at(MONDAY, 11), NOW)
    with pytest.raises(TooManyBookings):
        await booking.book(session, rules, c, 1, at(MONDAY, 11, 30), NOW)

    # moving a booking is fine at the limit
    _, moved, _ = await booking.reschedule(session, rules, c, first.id, at(MONDAY, 10, 30), NOW)
    # a canceled booking frees a place
    await booking.client_cancel(session, rules, c.id, moved.id, NOW)
    await booking.book(session, rules, c, 1, at(MONDAY, 11, 30), NOW)


async def test_master_bookings_are_not_limited(session):
    rules = Rules(tz=RIGA, horizon_days=7, lead=timedelta(hours=1), step=timedelta(minutes=30), max_active=1)
    for hour in (10, 11):
        await booking.master_book(session, rules, 1, at(MONDAY, hour), "Anna", "+371", NOW)
    assert await session.scalar(text("SELECT count(*) FROM bookings")) == 2
