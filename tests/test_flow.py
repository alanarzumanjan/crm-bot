"""The client flow end to end through the dispatcher, with a fake Telegram API."""

from datetime import datetime

import pytest
from aiogram.types import Contact
from sqlalchemy import text

from crm_bot import clock, keyboards as kb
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
    assert api.texts_to(CLIENT.id)[-1] == "You are booked: Haircut, Mon 11.01 at 10:00."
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
    assert api.texts_to(CLIENT.id)[-1] == "Вы записаны: Стрижка, Пн 11.01 в 11:00."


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


async def client_with_booking(conn) -> None:
    await conn.execute(
        text("INSERT INTO clients (telegram_id, name, phone, language) VALUES (100, 'Anna', '+371', 'en')")
    )
    await conn.execute(
        text(
            "INSERT INTO bookings (client_id, service_id, starts_at, ends_at) "
            "VALUES (1, 1, :s, :e)"
        ),
        {"s": datetime(2027, 1, 11, 10, tzinfo=RIGA), "e": datetime(2027, 1, 11, 10, 30, tzinfo=RIGA)},
    )
    await conn.commit()


async def test_my_bookings_and_cancel(env):
    dp, bot, api, conn = env
    await client_with_booking(conn)

    await dp.feed_update(bot, press(kb.Menu(action="mine")))
    assert api.texts()[-1] == "Your bookings:"
    assert api.last_markup().inline_keyboard[0][0].text == "Mon 11.01 10:00, Haircut"

    await dp.feed_update(bot, press(kb.Mine(id=1)))
    assert api.texts()[-1] == "Haircut\nMon 11.01 at 10:00\n15 EUR"

    await dp.feed_update(bot, press(kb.CancelAsk(id=1)))
    assert api.texts()[-1] == "Cancel this booking?\nHaircut, Mon 11.01 at 10:00"

    await dp.feed_update(bot, press(kb.CancelDo(id=1)))
    assert api.texts_to(CLIENT.id)[-1].startswith("Booking canceled.")
    assert api.sent[-1].chat_id == ADMIN.id
    assert api.sent[-1].text == "Canceled by client: Haircut, Mon 11.01 at 10:00\nAnna, +371"
    assert await conn.scalar(text("SELECT status FROM bookings")) == "canceled_by_client"

    await dp.feed_update(bot, press(kb.Menu(action="mine")))
    assert api.texts()[-1] == "You have no upcoming bookings."


async def test_reschedule(env):
    dp, bot, api, conn = env
    await client_with_booking(conn)

    await dp.feed_update(bot, press(kb.Move(id=1)))
    assert api.texts()[-1] == "Haircut. Choose a day."
    await dp.feed_update(bot, press(kb.MoveDay(id=1, day="20270112")))
    assert api.texts()[-1] == "Haircut, Tue 12.01. Choose a time."

    ts = kb.to_ts(datetime(2027, 1, 12, 11, tzinfo=RIGA))
    await dp.feed_update(bot, press(kb.MoveSlot(id=1, ts=ts)))
    assert api.texts()[-1] == "Move your booking?\nHaircut\nFrom: Mon 11.01 at 10:00\nTo: Tue 12.01 at 11:00"

    await dp.feed_update(bot, press(kb.MoveDo(id=1, ts=ts)))
    assert api.texts_to(CLIENT.id)[-1] == "Booking moved: Haircut, Tue 12.01 at 11:00."
    assert api.sent[-1].text == "Moved by client: Haircut, from Mon 11.01 10:00 to Tue 12.01 11:00\nAnna, +371"
    rows = (await conn.execute(text("SELECT status FROM bookings ORDER BY id"))).scalars().all()
    assert rows == ["canceled_by_client", "active"]


async def test_too_late_to_cancel(env, monkeypatch):
    dp, bot, api, conn = env
    await client_with_booking(conn)
    monkeypatch.setattr(clock, "now", lambda: datetime(2027, 1, 11, 9, tzinfo=RIGA))
    await dp.feed_update(bot, press(kb.CancelAsk(id=1)))
    assert api.texts()[-1].startswith("Less than 2 hours are left")
    await dp.feed_update(bot, press(kb.CancelDo(id=1)))
    assert await conn.scalar(text("SELECT status FROM bookings")) == "active"


async def test_cannot_touch_someone_elses_booking(env):
    dp, bot, api, conn = env
    await conn.execute(text("INSERT INTO clients (telegram_id) VALUES (555)"))
    await conn.execute(
        text("INSERT INTO bookings (client_id, service_id, starts_at, ends_at) VALUES (1, 1, :s, :e)"),
        {"s": datetime(2027, 1, 11, 10, tzinfo=RIGA), "e": datetime(2027, 1, 11, 10, 30, tzinfo=RIGA)},
    )
    await conn.commit()
    await dp.feed_update(bot, press(kb.CancelDo(id=1)))
    assert api.texts()[-1] == "This booking is no longer active."
    assert await conn.scalar(text("SELECT status FROM bookings")) == "active"


@pytest.fixture
async def env_with_contacts(migrated, conn, monkeypatch):
    contacts = {
        "business_name": "Fade Studio",
        "business_address": "Brivibas iela 1, Riga",
        "business_phone": "+37120000000",
    }
    async for dp, bot, api in bot_env(conn, monkeypatch, **contacts):
        yield dp, bot, api, conn


async def test_contacts_and_address_in_confirmation(env_with_contacts):
    dp, bot, api, conn = env_with_contacts
    await conn.execute(
        text("INSERT INTO clients (telegram_id, name, phone, language) VALUES (100, 'Anna', '+371', 'lv')")
    )
    await conn.commit()

    await dp.feed_update(bot, press(kb.Menu(action="contacts")))
    lines = api.texts()[-1].splitlines()
    assert lines[:3] == ["Fade Studio", "Brivibas iela 1, Riga", "+37120000000"]
    assert lines[4:6] == ["Darba laiks:", "P 10:00-12:00"]
    assert lines[-1] == "Sv slēgts"

    ts = kb.to_ts(datetime(2027, 1, 11, 11, tzinfo=RIGA))
    await dp.feed_update(bot, press(kb.Confirm(svc=1, ts=ts)))
    assert api.texts_to(CLIENT.id)[-1] == "Jūs esat pierakstīts: Griezums, P 11.01 plkst. 11:00.\nBrivibas iela 1, Riga"


@pytest.fixture
async def env_limit_one(migrated, conn, monkeypatch):
    async for dp, bot, api in bot_env(conn, monkeypatch, max_active_bookings=1):
        yield dp, bot, api, conn


async def test_limit_is_explained_before_booking(env_limit_one):
    dp, bot, api, conn = env_limit_one
    await client_with_booking(conn)
    await dp.feed_update(bot, press(kb.Menu(action="book")))
    assert api.texts()[-1].startswith("You have reached the limit of upcoming bookings (1).")


async def test_privacy_names_the_business(migrated, conn, monkeypatch):
    async for dp, bot, api in bot_env(conn, monkeypatch, business_name="Barber Jānis", business_phone="+37120000001"):
        await dp.feed_update(bot, command("/start"))
        await dp.feed_update(bot, press(kb.Lang(code="lv")))
        assert "/privacy" in api.texts()[-1]
        await dp.feed_update(bot, command("/privacy"))
        assert api.texts()[-1].startswith("Kas glabā jūsu datus: Barber Jānis, +37120000001.")


async def test_privacy_without_business_name(migrated, conn, monkeypatch):
    async for dp, bot, api in bot_env(conn, monkeypatch):
        await dp.feed_update(bot, command("/start"))
        await dp.feed_update(bot, press(kb.Lang(code="en")))
        await dp.feed_update(bot, command("/privacy"))
        assert api.texts()[-1].startswith("Who keeps your data: the master of this bot.")


async def test_commands_work_while_waiting_for_contact(env):
    dp, bot, api, conn = env
    ts = kb.to_ts(datetime(2027, 1, 11, 10, tzinfo=RIGA))
    await dp.feed_update(bot, command("/start"))
    await dp.feed_update(bot, press(kb.Lang(code="en")))
    await dp.feed_update(bot, press(kb.Svc(id=1)))
    await dp.feed_update(bot, press(kb.Day(svc=1, day="20270111")))
    await dp.feed_update(bot, press(kb.Slot(svc=1, ts=ts)))
    await dp.feed_update(bot, press(kb.Confirm(svc=1, ts=ts)))
    await dp.feed_update(bot, command("/privacy"))
    assert api.texts()[-1].startswith("Who keeps your data")
    await dp.feed_update(bot, command("/delete_me"))
    assert api.texts()[-1] == "Delete your data and all your bookings?"
