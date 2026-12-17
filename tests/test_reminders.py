from datetime import datetime, timedelta, timezone

import pytest
from aiogram import Bot
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from crm_bot.booking import Rules
from crm_bot.reminders import due, send_due
from tests.conftest import URL
from tests.fake_telegram import RIGA, FakeSession, seed_haircut_and_hours

START = datetime(2027, 1, 11, 10, tzinfo=RIGA)
EARLY = START - timedelta(days=3)
H = timedelta(hours=1)


def test_nothing_before_24h():
    assert due([(1, START, EARLY)], set(), START - 25 * H) == []


def test_24h_window():
    assert due([(1, START, EARLY)], set(), START - 24 * H) == [(1, "24h")]
    assert due([(1, START, EARLY)], set(), START - 3 * H) == [(1, "24h")]


def test_2h_window_replaces_24h():
    assert due([(1, START, EARLY)], set(), START - 2 * H) == [(1, "2h")]
    assert due([(1, START, EARLY)], set(), START - H) == [(1, "2h")]


def test_sent_reminders_are_not_repeated():
    assert due([(1, START, EARLY)], {(1, "24h")}, START - 10 * H) == []
    assert due([(1, START, EARLY)], {(1, "24h"), (1, "2h")}, START - H) == []


def test_late_booking_skips_reminders_it_does_not_need():
    booked_5h_before = START - 5 * H
    assert due([(1, START, booked_5h_before)], set(), START - 4 * H) == []
    assert due([(1, START, booked_5h_before)], set(), START - H) == [(1, "2h")]
    booked_1h_before = START - H
    assert due([(1, START, booked_1h_before)], set(), START - 30 * timedelta(minutes=1)) == []


def test_started_bookings_are_ignored():
    assert due([(1, START, EARLY)], set(), START) == []


RULES = Rules(tz=RIGA, horizon_days=14, lead=H, step=timedelta(minutes=30))


@pytest.fixture
async def env(migrated, conn):
    await seed_haircut_and_hours(conn)
    await conn.execute(text("INSERT INTO clients (telegram_id, language) VALUES (100, 'lv')"))
    await conn.execute(
        text(
            "INSERT INTO bookings (client_id, service_id, starts_at, ends_at, created_at) "
            "VALUES (1, 1, :s, :e, :c)"
        ),
        {"s": START, "e": START + 30 * timedelta(minutes=1), "c": EARLY},
    )
    await conn.commit()
    engine = create_async_engine(URL)
    api = FakeSession()
    yield Bot("1:test", session=api), api, async_sessionmaker(engine, expire_on_commit=False), conn
    await engine.dispose()


async def test_send_due_sends_once_in_client_language(env):
    bot, api, sm, conn = env
    now = (START - 20 * H).astimezone(timezone.utc)
    assert await send_due(bot, sm, RULES, now) == 1
    assert api.sent[-1].chat_id == 100
    assert api.sent[-1].text.startswith("Atgādinājums: Griezums, P 11.01 plkst. 10:00.")
    assert await send_due(bot, sm, RULES, now) == 0

    assert await send_due(bot, sm, RULES, START - H) == 1
    assert api.sent[-1].text == "Atgādinājums: Griezums, P 11.01 plkst. 10:00."


async def test_canceled_booking_gets_no_reminder(env):
    bot, api, sm, conn = env
    await conn.execute(text("UPDATE bookings SET status = 'canceled_by_client'"))
    await conn.commit()
    assert await send_due(bot, sm, RULES, START - 20 * H) == 0
