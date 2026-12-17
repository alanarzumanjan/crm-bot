crm-bot is a Telegram bot for booking appointments with a single master, such as a barber. Clients pick a service, a day and a time; the master gets a message for every booking. One bot and one database per business.

Status: the client booking flow works. Master commands, cancellation, rescheduling and reminders are next.

Stack: Python 3.13, aiogram 3, SQLAlchemy 2 (async) with asyncpg, Alembic, PostgreSQL 16, Docker Compose.

Run it:

```bash
cp .env.example .env    # set BOT_TOKEN, ADMIN_ID and the database password
chmod 600 .env
docker compose up -d --build
docker compose logs -f bot
```

The bot container applies migrations on start, then starts polling. The database port is not exposed.

Until the master commands exist, services and working hours are added with SQL:

```bash
docker compose exec db psql -U crm_bot crm_bot
```

```sql
INSERT INTO services (name_lv, name_ru, name_en, duration_min, price)
VALUES ('Griezums', 'Стрижка', 'Haircut', 30, 15);

-- weekday 0 is Monday; no row means a day off
INSERT INTO working_hours VALUES (0, '10:00', '19:00'), (1, '10:00', '19:00');
```

How booking works: /start, language, service, day, time, confirm, then the client shares a phone number once. Days and times come from `crm_bot/slots.py`, which takes working hours, days off, existing bookings and the service length, and returns start times on a 30-minute grid. Clients can book from one hour ahead up to 14 days ahead; both limits are in `.env`.

Two active bookings can never overlap. The check runs in code, and the database enforces it as well with the exclusion constraint `no_overlap` on `tstzrange(starts_at, ends_at)`. If two clients confirm the same time at once, the second one is told the time is taken and sees the days again. Times are stored in UTC and shown in Europe/Riga.

/delete_me removes the client together with their bookings and reminders. The master is told which upcoming bookings were dropped.

Texts are in `crm_bot/locales` (lv, ru, en). A new client gets their Telegram language if it is one of these, otherwise English.

Layout:

```
crm_bot/
  slots.py        free slot calculation, no I/O
  booking.py      booking rules on top of the database
  repo.py         queries
  handlers/       Telegram handlers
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
