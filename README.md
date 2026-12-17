crm-bot is a Telegram bot for booking appointments with a single master, such as a barber. Clients pick a service, a day and a time; the master gets a message for every booking. One bot and one database per business.

Status: the MVP is feature complete: booking, cancellation and rescheduling by the client, reminders, master commands. Next is a test week on the VPS.

Stack: Python 3.13, aiogram 3, SQLAlchemy 2 (async) with asyncpg, Alembic, PostgreSQL 16, Docker Compose.

Run it:

```bash
cp .env.example .env    # set BOT_TOKEN, ADMIN_IDS and the database password
chmod 600 .env
docker compose up -d --build
docker compose logs -f bot
```

The bot container applies migrations on start, then starts polling. The database port is not exposed.

Masters are the Telegram users listed in `ADMIN_IDS`, comma separated (`111,222`). Every master can use the commands below and gets every booking notice. For a master /start shows the command list instead of the booking menu, so test booking from another account. The older single `ADMIN_ID` still works.

```
/today, /tomorrow, /week        bookings, with cancel buttons for a day
/cancel 12                      cancel booking #12, the client is told
/hours                          working hours for the week
/hours mon 10:00-19:00          set a day
/hours sun off                  close a weekday
/off                            planned days off
/off 20.01-22.01 vacation       add days off, lists bookings that clash
/on 3                           remove day off #3
/services
/service_add 30 15 Haircut | Griezums | Стрижка
/service_price 1 20
/service_duration 1 45
/service_name 1 Haircut | Griezums | Стрижка
/service_hide 1, /service_show 1
```

Adding a day off does not cancel bookings on it; the master decides. Changing a service's length does not touch existing bookings.

How booking works: /start, language, service, day, time, confirm, then the client shares a phone number once. Days and times come from `crm_bot/slots.py`, which takes working hours, days off, existing bookings and the service length, and returns start times on a 30-minute grid. Clients can book from one hour ahead up to 14 days ahead; both limits are in `.env`.

Two active bookings can never overlap. The check runs in code, and the database enforces it as well with the exclusion constraint `no_overlap` on `tstzrange(starts_at, ends_at)`. If two clients confirm the same time at once, the second one is told the time is taken and sees the days again. Times are stored in UTC and shown in Europe/Riga.

My bookings lets a client cancel or reschedule until 2 hours before the visit (`CANCEL_NOTICE_MINUTES`). Rescheduling cancels the old booking and books the new time in one transaction: if the new time is taken, the old booking stays. The master gets a message either way.

Reminders go out 24 hours and 2 hours before a visit, in the client's language. A loop next to the poller checks every minute. A reminder is recorded before it is sent, so a restart never sends it twice. Reminders the client does not need are skipped: a booking made 5 hours ahead gets only the 2-hour one.

/delete_me removes the client together with their bookings and reminders. The master is told which upcoming bookings were dropped.

Texts are in `crm_bot/locales` (lv, ru, en). A new client gets their Telegram language if it is one of these, otherwise English.

Layout:

```
crm_bot/
  slots.py        free slot calculation, no I/O
  reminders.py    reminder rules and the sending loop
  booking.py      booking rules on top of the database
  repo.py         queries
  handlers/       Telegram handlers, admin and client
  admin_parse.py  parsing of master command arguments
  keyboards.py    inline keyboards and callback data
  middleware.py   one DB session per update, loads the client
  i18n.py         texts and formatting
migrations/       Alembic, written by hand
tests/
```

Tests. Slot, text and keyboard tests run anywhere. Database and flow tests need a disposable PostgreSQL and are skipped without `TEST_DATABASE_URL`; the database is wiped on every run.

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
docker run -d --name crm-test-db -e POSTGRES_PASSWORD=test -p 5433:5432 postgres:16-alpine
TEST_DATABASE_URL=postgresql+asyncpg://postgres:test@localhost:5433/postgres pytest
```

The flow tests drive the dispatcher with a fake Telegram API, so the whole booking path is covered without a real bot.

New migration: `alembic revision -m "message"`, then write it by hand. `test_models_match_migrations` fails if the models and migrations drift apart.
