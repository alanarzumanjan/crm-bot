"""The client flow end to end through the dispatcher, with a fake Telegram API."""

from datetime import datetime

import pytest
from aiogram.types import Contact
from sqlalchemy import text

from crm_bot import keyboards as kb
from tests.fake_telegram import ADMIN, CLIENT, RIGA, bot_env, command, message, press


@pytest.fixture
async def env(migrated, conn, monkeypatch):
    async for dp, bot, api in bot_env(conn, monkeypatch):
        yield dp, bot, api, conn


async def test_new_client_books_a_haircut(env):
    dp, bot, api, conn = env
    monday_10 = datetime(2027, 1, 11, 10, tzinfo=RIGA)

    await dp.feed_update(bot, command("/start"))
    assert "Choose a language." in api.texts()[-1]

    await dp.feed_update(bot, press(kb.Lang(code="en")))
    assert api.texts()[-1].startswith("To make bookings")

    await dp.feed_update(bot, press(kb.Menu(action="book")))
    assert api.texts()[-1] == "Choose a service."

    await dp.feed_update(bot, press(kb.Svc(id=1)))
    assert api.texts()[-1] == "Haircut. Choose a day."

    await dp.feed_update(bot, press(kb.Day(svc=1, day="20270111")))
    assert api.texts()[-1] == "Haircut, Mon 11.01. Choose a time."
    labels = [b.text for row in api.last_markup().inline_keyboard for b in row]
    assert labels[:4] == ["10:00", "10:30", "11:00", "11:30"]

    ts = kb.to_ts(monday_10)
    await dp.feed_update(bot, press(kb.Slot(svc=1, ts=ts)))
    assert api.texts()[-1] == "Haircut\nMon 11.01 at 10:00\n15 EUR\n\nConfirm the booking?"

    await dp.feed_update(bot, press(kb.Confirm(svc=1, ts=ts)))
    assert api.texts()[-1].startswith("Share your phone number")

    someone_else = Contact(phone_number="+37100000000", first_name="Other", user_id=555)
    await dp.feed_update(bot, message(CLIENT, contact=someone_else))
    assert api.texts()[-1].startswith("Please share your own contact")

    own = Contact(phone_number="+37120000000", first_name="Anna", last_name="B", user_id=CLIENT.id)
    await dp.feed_update(bot, message(CLIENT, contact=own))
    assert api.texts()[-2] == "You are booked: Haircut, Mon 11.01 at 10:00."
    admin_msg = api.sent[-1]
    assert admin_msg.chat_id == ADMIN.id
    assert "Haircut, Mon 11.01 at 10:00" in admin_msg.text and "+37120000000" in admin_msg.text

    row = (await conn.execute(text("SELECT name, phone FROM clients WHERE telegram_id = 100"))).one()
    assert row == ("Anna B", "+37120000000")
    assert await conn.scalar(text("SELECT count(*) FROM bookings")) == 1


async def test_returning_client_with_phone_books_without_contact_step(env):
    dp, bot, api, conn = env
    await conn.execute(
        text("INSERT INTO clients (telegram_id, name, phone, language) VALUES (100, 'Anna', '+371', 'ru')")
    )
    await conn.commit()

    await dp.feed_update(bot, command("/start"))
    assert api.texts()[-1] == "Что хотите сделать?"

    ts = kb.to_ts(datetime(2027, 1, 11, 11, tzinfo=RIGA))
    await dp.feed_update(bot, press(kb.Confirm(svc=1, ts=ts)))
    assert api.texts()[-2] == "Вы записаны: Стрижка, Пн 11.01 в 11:00."


async def test_taken_time_shows_days_again(env):
    dp, bot, api, conn = env
    await conn.execute(text("INSERT INTO clients (telegram_id, phone) VALUES (200, '+1'), (100, '+2')"))
    await conn.execute(
        text(
            "INSERT INTO bookings (client_id, service_id, starts_at, ends_at) "
            "VALUES (1, 1, '2027-01-11 08:00+00', '2027-01-11 08:30+00')"
        )
    )
    await conn.commit()

    ts = kb.to_ts(datetime(2027, 1, 11, 10, tzinfo=RIGA))
    await dp.feed_update(bot, press(kb.Confirm(svc=1, ts=ts)))
    assert api.texts()[-2] == "That time is no longer available. Choose another one."
    assert api.texts()[-1] == "Haircut. Choose a day."


async def test_delete_me_removes_data_and_tells_admin(env):
    dp, bot, api, conn = env
    await conn.execute(text("INSERT INTO clients (telegram_id, name, phone) VALUES (100, 'Anna', '+2')"))
    await conn.execute(
        text(
            "INSERT INTO bookings (client_id, service_id, starts_at, ends_at) "
            "VALUES (1, 1, '2027-01-11 08:00+00', '2027-01-11 08:30+00')"
        )
    )
    await conn.commit()

    await dp.feed_update(bot, command("/delete_me"))
    await dp.feed_update(bot, press(kb.Delete(confirm=True)))
    assert "Your data has been deleted." in api.texts()
    assert api.sent[-1].chat_id == ADMIN.id
    assert api.sent[-1].text == "Anna deleted their data. Canceled: Mon 11.01 10:00"
    assert await conn.scalar(text("SELECT count(*) FROM clients")) == 0
