crm-bot is a Telegram bot for booking appointments with a single master, such as a barber. Clients pick a service, a day and a time; the master gets a message for every booking. One bot and one database per business.

Status: MVP plus master tools (button menu, manual bookings, blocked time, breaks), a per-client booking limit, nightly backups, conversation state in Redis and health alerts. Running on the VPS for a test week.

Stack: Python 3.13, aiogram 3, SQLAlchemy 2 (async) with asyncpg, Alembic, PostgreSQL 16, Redis 7, Docker Compose.

Run it:

```bash
cp .env.example .env    # set BOT_TOKEN, ADMIN_IDS and the database password
chmod 600 .env
docker compose up -d --build
docker compose logs -f bot
```

The bot container applies migrations on start, then starts polling. The database and Redis ports are not exposed.

Redis holds conversations in progress, such as a client between choosing a time and sharing a phone number, so a deploy or restart does not drop them. They expire after a day. Without `REDIS_URL` the bot keeps them in memory and logs a warning.

Masters are the Telegram users listed in `ADMIN_IDS`, comma separated (`111,222`). Every master gets every booking notice. For a master /start opens a button menu instead of the booking flow, so test booking from another account. The older single `ADMIN_ID` still works.

The menu covers daily work without typing: today, tomorrow and the week with cancel buttons; adding a booking for a phone call or a walk-in (service, day, time, then name and phone or skip); blocking time (day, start, 30 min to until closing); closing a day. Setup and rare changes are commands:

```
/add 18.12 14:00 1 Anna +37120000000   book by hand, service #1, any time
/block 18.12 13:00-14:00 lunch         block time, /unblock 3 removes it
/cancel 12                             cancel booking #12
/hours mon 10:00-19:00 break 13:00-14:00
/hours sun off
/off 20.01-22.01 vacation              days off, /on 3 removes, /off lists
/services
/service_add 30 15 Haircut | Griezums | Стрижка
/service_price 1 20, /service_duration 1 45
/service_name 1 Haircut | Griezums | Стрижка
/service_hide 1, /service_show 1
/help                                  all of the above
```

Bookings the master makes are not limited by working hours, so a late client fits in, but they cannot overlap other bookings or blocked time. Clients without Telegram are stored with name and phone only; the same phone number reuses the same client. They get no messages, and the master is reminded to call them when canceling. Blocked time, breaks and days off hide those times from clients. Adding them does not cancel existing bookings; the master is shown which ones clash.

Contacts for clients come from `.env`: `BUSINESS_NAME`, `BUSINESS_ADDRESS`, `BUSINESS_PHONE`, `BUSINESS_MAP_URL`, written without quotes. The Contacts button shows them with the working hours, and the address is added to confirmations and reminders.

How booking works: /start, language, service, day, time, confirm, then the client shares a phone number once. Days and times come from `crm_bot/slots.py`, which takes working hours, days off, existing bookings and the service length, and returns start times on a 30-minute grid. Clients can book from one hour ahead up to 14 days ahead; both limits are in `.env`.

A client can hold at most `MAX_ACTIVE_BOOKINGS` upcoming bookings (2 by default, 0 for no limit). The limit does not apply to bookings the master makes.

Two active bookings can never overlap. The check runs in code, and the database enforces it as well with the exclusion constraint `no_overlap` on `tstzrange(starts_at, ends_at)`. If two clients confirm the same time at once, the second one is told the time is taken and sees the days again. Times are stored in UTC and shown in Europe/Riga.

My bookings lets a client cancel or reschedule until 2 hours before the visit (`CANCEL_NOTICE_MINUTES`). Rescheduling cancels the old booking and books the new time in one transaction: if the new time is taken, the old booking stays. The master gets a message either way.

Reminders go out 24 hours and 2 hours before a visit, in the client's language. A loop next to the poller checks every minute. A reminder is recorded before it is sent, so a restart never sends it twice. Reminders the client does not need are skipped: a booking made 5 hours ahead gets only the 2-hour one.

/delete_me removes the client together with their bookings and reminders. The master is told which upcoming bookings were dropped. /privacy says who keeps the data (`BUSINESS_NAME` and `BUSINESS_PHONE`), what is stored, why and for how long; the short version is shown after the language choice. Both commands work at any step of the booking.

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
  storage.py      Redis or in-memory conversation state
  demo.py         sample data for a demo bot
  middleware.py   one DB session per update, loads the client
  i18n.py         texts and formatting
migrations/       Alembic, written by hand
tests/
```

Alerts go to `ALERT_CHAT_ID` from `.env` (your own Telegram id, so the master does not get technical messages), or to every master when it is empty.

Backups. `scripts/backup.sh` dumps the database into `backups/` (mode 600, kept 14 days) and sends an alert if it fails. On the server it runs nightly at 03:30 from a systemd timer:

```bash
sudo cp deploy/crm-backup.service deploy/crm-backup.timer /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now crm-backup.timer
sudo systemctl start crm-backup && journalctl -u crm-backup -n 5
```

A backup on the same server does not survive losing the server, so copy them off it now and then from your own machine with `scripts/pull-backups.sh` (rsync over ssh). To restore: `scripts/restore.sh backups/crm-YYYY-MM-DD_HHMM.dump`; it asks for confirmation, stops the bot and replaces all data.

Health check. `scripts/healthcheck.sh` looks at the bot container every 5 minutes and sends one alert when it stops or crash-loops, one when it restarted by itself, and one when it is back:

```bash
sudo cp deploy/crm-health.service deploy/crm-health.timer /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now crm-health.timer
```

It runs on the same server, so it cannot report the server itself going down.

Docker logs are capped at 3 files of 10 MB per container.

Demo bot. A second copy of the repository in another folder with its own `.env` and bot token runs as a separate Compose project with its own database. `docker compose exec bot python -m crm_bot.demo` fills it with a sample barbershop: four services, hours Mon-Sat and three sample visits. It does nothing if services already exist.

Tests. Slot, text and keyboard tests run anywhere. Database and flow tests need a disposable PostgreSQL and are skipped without `TEST_DATABASE_URL`, the restart test without `TEST_REDIS_URL`; both are wiped on every run.

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
docker run -d --name crm-test-db -e POSTGRES_PASSWORD=test -p 5433:5432 postgres:16-alpine
docker run -d --name crm-test-redis -p 6390:6379 redis:7-alpine
TEST_DATABASE_URL=postgresql+asyncpg://postgres:test@localhost:5433/postgres \
  TEST_REDIS_URL=redis://localhost:6390/0 pytest
```

The flow tests drive the dispatcher with a fake Telegram API, so the whole booking path is covered without a real bot.

New migration: `alembic revision -m "message"`, then write it by hand. `test_models_match_migrations` fails if the models and migrations drift apart.
