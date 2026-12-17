"""Manual bookings, blocked time, breaks, closing a day, contacts."""

from datetime import datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from crm_bot import booking, keyboards as kb
from crm_bot.handlers.admin import (
    AddDay,
    AddSvc,
    AddTime,
    AMenu,
    BlkDay,
    BlkDo,
    BlkStart,
    CancelDo,
    CloseDay,
    CloseDo,
)
from crm_bot.reminders import send_due
from tests.conftest import URL
from tests.fake_telegram import ADMIN, CLIENT, RIGA, bot_env, command, message, press

MONDAY_10 = datetime(2027, 1, 11, 10, tzinfo=RIGA)


@pytest.fixture
async def env(migrated, conn, monkeypatch):
    async for dp, bot, api in bot_env(conn, monkeypatch):
        yield dp, bot, api, conn


def labels(api) -> list[str]:
    return [b.text for row in api.last_markup().inline_keyboard for b in row]


async def client_times(dp, bot, api) -> list[str]:
    await dp.feed_update(bot, press(kb.Day(svc=1, day="20270111"), CLIENT))
    return [x for x in labels(api) if x[0].isdigit()]


async def test_add_booking_with_buttons(env):
    dp, bot, api, conn = env
    await dp.feed_update(bot, press(AMenu(action="add"), ADMIN))
    assert api.texts()[-1] == "New booking. Choose a service."
    await dp.feed_update(bot, press(AddSvc(svc=1), ADMIN))
    await dp.feed_update(bot, press(AddDay(svc=1, day="20270111"), ADMIN))
    # no lead time for the master: 10:00 is offered at 18:00 the day before
    assert labels(api)[0] == "10:00"

    await dp.feed_update(bot, press(AddTime(svc=1, ts=kb.to_ts(MONDAY_10)), ADMIN))
    assert "Send the client's name and phone" in api.texts()[-1]
    await dp.feed_update(bot, message(ADMIN, text="Janis +371 2611 1111"))
    assert api.texts()[-1] == "Booked Mon 11.01\n#1 10:00-10:30 Haircut, Janis, +37126111111 (by hand)"

    row = (
        await conn.execute(
            text("SELECT c.telegram_id, b.source FROM bookings b JOIN clients c ON c.id = b.client_id")
        )
    ).one()
    assert row == (None, "master")
    assert "10:00" not in await client_times(dp, bot, api)


async def test_add_booking_skip_contact(env):
    dp, bot, api, conn = env
    await dp.feed_update(bot, press(AddTime(svc=1, ts=kb.to_ts(MONDAY_10)), ADMIN))
    await dp.feed_update(bot, press(AMenu(action="add_skip"), ADMIN))
    assert api.texts()[-1].endswith("Haircut, no name (by hand)")


async def test_add_command_outside_hours_and_overlap(env):
    dp, bot, api, conn = env
    await dp.feed_update(bot, command("/add 11.01 19:30 1 Late Guy", ADMIN))
    assert api.texts()[-1].startswith("Booked Mon 11.01\n#1 19:30-20:00 Haircut, Late Guy")
    await dp.feed_update(bot, command("/add 11.01 19:45 1", ADMIN))
    assert api.texts()[-1].startswith("That time overlaps")
    await dp.feed_update(bot, command("/add 11.01", ADMIN))
    assert api.texts()[-1].startswith("usage:")


async def test_same_phone_reuses_client(env):
    dp, bot, api, conn = env
    await dp.feed_update(bot, command("/add 11.01 10:00 1 Anna +37120000000", ADMIN))
    await dp.feed_update(bot, command("/add 12.01 10:00 1 +37120000000", ADMIN))
    assert api.texts()[-1].endswith("Haircut, Anna, +37120000000 (by hand)")
    assert await conn.scalar(text("SELECT count(*) FROM clients WHERE telegram_id IS NULL")) == 1


async def test_block_with_buttons_hides_time_from_clients(env):
    dp, bot, api, conn = env
    await dp.feed_update(bot, press(AMenu(action="block"), ADMIN))
    await dp.feed_update(bot, press(BlkDay(day="20270111"), ADMIN))
    assert labels(api)[:4] == ["10:00", "10:30", "11:00", "11:30"]
    await dp.feed_update(bot, press(BlkStart(ts=kb.to_ts(MONDAY_10)), ADMIN))
    await dp.feed_update(bot, press(BlkDo(ts=kb.to_ts(MONDAY_10), minutes=60), ADMIN))
    assert api.texts()[-1] == "Blocked #1 10:00-11:00, Mon 11.01"

    assert await client_times(dp, bot, api) == ["11:00", "11:30"]

    await dp.feed_update(bot, command("/today", ADMIN))  # Sunday, nothing
    await dp.feed_update(bot, command("/tomorrow", ADMIN))
    assert api.texts()[-1] == "Mon 11.01\nBlocked #1 10:00-11:00"
    await dp.feed_update(bot, command("/unblock 1", ADMIN))
    assert api.texts()[-1] == "Block #1 removed."


async def test_block_until_closing_and_clash_warning(env):
    dp, bot, api, conn = env
    await dp.feed_update(bot, command("/add 11.01 11:00 1 Anna", ADMIN))
    start = datetime(2027, 1, 11, 10, 30, tzinfo=RIGA)
    await dp.feed_update(bot, press(BlkDo(ts=kb.to_ts(start), minutes=0), ADMIN))
    reply = api.texts()[-1]
    assert reply.startswith("Blocked #1 10:30-12:00, Mon 11.01")
    assert "#1 11:00-11:30 Haircut, Anna (by hand)" in reply


async def test_block_command(env):
    dp, bot, api, conn = env
    await dp.feed_update(bot, command("/block 11.01 10:00-12:00 dentist", ADMIN))
    assert api.texts()[-1] == "Blocked #1 10:00-12:00 dentist, Mon 11.01"
    assert await client_times(dp, bot, api) == []


async def test_break_in_working_hours(env):
    dp, bot, api, conn = env
    await dp.feed_update(bot, command("/hours mon 10:00-12:00 break 10:30-11:30", ADMIN))
    assert api.texts()[-1].startswith("Mon 10:00-12:00, break 10:30-11:30")
    assert await client_times(dp, bot, api) == ["10:00", "11:30"]


async def test_close_a_day(env):
    dp, bot, api, conn = env
    await dp.feed_update(bot, press(AMenu(action="close"), ADMIN))
    await dp.feed_update(bot, press(CloseDay(day="20270111"), ADMIN))
    assert api.texts()[-1] == "Clients will not be able to book on Mon 11.01."
    await dp.feed_update(bot, press(CloseDo(day="20270111"), ADMIN))
    assert api.texts()[-1] == "Day off added: #1 11.01.2027"
    await dp.feed_update(bot, press(kb.Svc(id=1), CLIENT))
    assert "Mon 11.01" not in labels(api)
    assert "Tue 12.01" in labels(api)


async def test_master_cancel_of_offline_client_says_to_call(env):
    dp, bot, api, conn = env
    await dp.feed_update(bot, command("/add 11.01 10:00 1 Anna +371", ADMIN))
    sent_before = len(api.sent)
    await dp.feed_update(bot, press(CancelDo(id=1, yes=True), ADMIN))
    assert api.texts()[-1].endswith("The client was not messaged, contact them directly.")
    assert all(getattr(m, "chat_id", ADMIN.id) == ADMIN.id for m in api.sent[sent_before:])


async def test_offline_client_gets_no_reminders(env):
    dp, bot, api, conn = env
    await dp.feed_update(bot, command("/add 11.01 10:00 1 Anna +371", ADMIN))
    engine = create_async_engine(URL)
    rules = booking.Rules(tz=RIGA, horizon_days=14, lead=timedelta(hours=1), step=timedelta(minutes=30))
    assert await send_due(bot, async_sessionmaker(engine), rules, MONDAY_10 - timedelta(hours=1)) == 0
    await engine.dispose()
