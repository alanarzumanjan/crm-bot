"""Master commands through the dispatcher."""

from datetime import datetime

import pytest
from sqlalchemy import text

from crm_bot.handlers.admin import CancelAsk, CancelDo
from crm_bot import keyboards as kb
from tests.fake_telegram import ADMIN, ADMIN2, CLIENT, RIGA, bot_env, command, press


@pytest.fixture
async def env(migrated, conn, monkeypatch):
    async for dp, bot, api in bot_env(conn, monkeypatch):
        yield dp, bot, api, conn


async def add_booking(conn, starts_utc: str, ends_utc: str, language: str = "ru") -> None:
    await conn.execute(
        text("INSERT INTO clients (telegram_id, name, phone, language) VALUES (100, 'Anna', '+371', :l)"),
        {"l": language},
    )
    await conn.execute(
        text(
            "INSERT INTO bookings (client_id, service_id, starts_at, ends_at) "
            "SELECT id, 1, :s, :e FROM clients WHERE telegram_id = 100"
        ),
        {"s": datetime.fromisoformat(starts_utc), "e": datetime.fromisoformat(ends_utc)},
    )
    await conn.commit()


async def test_client_cannot_use_master_commands(env):
    dp, bot, api, _ = env
    await dp.feed_update(bot, command("/today", CLIENT))
    await dp.feed_update(bot, command("/hours mon off", CLIENT))
    assert api.texts() == []


async def test_start_shows_menu_to_master(env):
    dp, bot, api, _ = env
    await dp.feed_update(bot, command("/start", ADMIN))
    assert api.texts()[-1] == "Menu"
    labels = [b.text for row in api.last_markup().inline_keyboard for b in row]
    assert labels[:6] == ["Today", "Tomorrow", "Week", "Add booking", "Block time", "Close a day"]


async def test_hours(env):
    dp, bot, api, conn = env
    await dp.feed_update(bot, command("/hours sat 10:00-15:00", ADMIN))
    await dp.feed_update(bot, command("/hours fri off", ADMIN))
    table = api.texts()[-1].splitlines()
    assert table[0] == "Mon 10:00-12:00"
    assert table[4:7] == ["Fri off", "Sat 10:00-15:00", "Sun off"]

    await dp.feed_update(bot, command("/hours mon 19-10", ADMIN))
    assert api.texts()[-1].startswith("start must be before end")


async def test_services(env):
    dp, bot, api, conn = env
    await dp.feed_update(bot, command("/service_add 60 25 Beard | Bārda | Борода", ADMIN))
    assert api.texts()[-1] == "Added: #2 Beard / Bārda / Борода, 60 min, 25 EUR"

    await dp.feed_update(bot, command("/service_price 2 27,50", ADMIN))
    await dp.feed_update(bot, command("/service_hide 2", ADMIN))
    assert api.texts()[-1] == "Updated: #2 Beard / Bārda / Борода, 60 min, 27.50 EUR (hidden)"

    await dp.feed_update(bot, command("/service_price 9 10", ADMIN))
    assert api.texts()[-1] == "No service #9."

    await dp.feed_update(bot, command("/services", ADMIN))
    assert api.texts()[-1].splitlines()[0] == "#1 Haircut / Griezums / Стрижка, 30 min, 15 EUR"
    assert await conn.scalar(text("SELECT active FROM services WHERE id = 2")) is False


async def test_day_off_warns_about_bookings(env):
    dp, bot, api, conn = env
    await add_booking(conn, "2027-01-12 08:00+00:00", "2027-01-12 08:30+00:00")
    await dp.feed_update(bot, command("/off 12.01-13.01 training", ADMIN))
    reply = api.texts()[-1]
    assert reply.startswith("Day off added: #1 12.01.2027-13.01.2027 training")
    assert "Tue 12.01 #1 10:00-10:30 Haircut, Anna, +371" in reply

    await dp.feed_update(bot, command("/off", ADMIN))
    assert api.texts()[-1].startswith("#1 12.01.2027-13.01.2027 training\n")
    await dp.feed_update(bot, command("/on 1", ADMIN))
    assert api.texts()[-1] == "Day off #1 removed."


async def test_tomorrow_and_cancel_tells_client(env):
    dp, bot, api, conn = env
    await add_booking(conn, "2027-01-11 08:00+00:00", "2027-01-11 08:30+00:00", language="ru")

    await dp.feed_update(bot, command("/tomorrow", ADMIN))
    assert api.texts()[-1] == "Mon 11.01\n#1 10:00-10:30 Haircut, Anna, +371"
    button = api.last_markup().inline_keyboard[0][0]
    assert button.callback_data == CancelAsk(id=1).pack()

    await dp.feed_update(bot, press(CancelAsk(id=1), ADMIN))
    assert api.texts()[-1].startswith("Cancel this booking?")
    await dp.feed_update(bot, press(CancelDo(id=1, yes=True), ADMIN))

    assert api.texts()[-1].startswith("Canceled.")
    to_client = api.messages()[-2]
    assert to_client.chat_id == CLIENT.id
    assert to_client.text.startswith("Мастер отменил вашу запись: Стрижка, Пн 11.01 в 10:00.")
    assert await conn.scalar(text("SELECT status FROM bookings WHERE id = 1")) == "canceled_by_master"

    await dp.feed_update(bot, command("/cancel 1", ADMIN))
    assert api.texts()[-1] == "No upcoming booking #1."


async def test_week(env):
    dp, bot, api, conn = env
    await dp.feed_update(bot, command("/week", ADMIN))
    assert api.texts()[-1] == "No bookings in the next 7 days."
    await add_booking(conn, "2027-01-12 08:00+00:00", "2027-01-12 08:30+00:00")
    await dp.feed_update(bot, command("/week", ADMIN))
    assert api.texts()[-1] == "Tue 12.01\n#1 10:00-10:30 Haircut, Anna, +371"


async def test_second_master_has_commands_and_gets_notices(env):
    dp, bot, api, conn = env
    await dp.feed_update(bot, command("/hours", ADMIN2))
    assert api.texts()[-1].startswith("Mon 10:00-12:00")

    await add_booking(conn, "2027-01-11 08:00+00:00", "2027-01-11 08:30+00:00", language="en")
    ts = kb.to_ts(datetime(2027, 1, 11, 11, tzinfo=RIGA))
    await dp.feed_update(bot, press(kb.Confirm(svc=1, ts=ts), CLIENT))
    notices = [(m.chat_id, m.text.splitlines()[0]) for m in api.messages()[-2:]]
    assert notices == [
        (ADMIN2.id, "New booking: Haircut, Mon 11.01 at 11:00"),
        (ADMIN.id, "New booking: Haircut, Mon 11.01 at 11:00"),
    ]
