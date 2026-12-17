# crm-bot

Telegram-бот записи клиентов к мастеру: клиент выбирает услугу, день и время, мастер управляет записями в том же боте. Один бот и одна база на один бизнес.

Статус: шаг 1 из спецификации. Готовы каркас, схема базы и миграции. Бот пока отвечает только на `/start`.

## Стек

Python 3.13, aiogram 3, SQLAlchemy 2 (async) + asyncpg, Alembic, PostgreSQL 16, Docker Compose.

## Запуск

```bash
cp .env.example .env      # заполнить BOT_TOKEN, ADMIN_ID, пароль базы
chmod 600 .env
docker compose up -d --build
docker compose logs -f bot
```

При старте контейнер `bot` применяет миграции (`alembic upgrade head`) и запускает бота. Порт базы наружу не открыт.

## Схема

| Таблица | Назначение |
|---|---|
| `clients` | Telegram ID, имя, телефон, язык (lv, ru, en) |
| `services` | услуга на трёх языках, длительность, цена |
| `working_hours` | рабочий интервал на день недели (0 = понедельник) |
| `day_off` | выходные и отпуск, диапазон дат |
| `bookings` | запись: клиент, услуга, начало, конец, статус |
| `reminders` | отправленные напоминания (24h, 2h), без дублей |

Две активные записи не могут пересекаться по времени. Это гарантирует сама база через exclusion constraint `no_overlap` на `tstzrange(starts_at, ends_at)`, поэтому одновременные запросы двух клиентов не создадут двойную запись. Время хранится в UTC.

Удаление клиента (`/delete_me`, GDPR) удаляет его записи и напоминания каскадом.

## Тесты

Тесты схемы идут на настоящем PostgreSQL. Без `TEST_DATABASE_URL` они пропускаются. База при каждом запуске очищается, используй отдельную.

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
docker run -d --name crm-test-db -e POSTGRES_PASSWORD=test -p 5433:5432 postgres:16-alpine
TEST_DATABASE_URL=postgresql+asyncpg://postgres:test@localhost:5433/postgres pytest
```

Проверяется: пересечения отклоняются, запись встык разрешена, отменённая запись освобождает время, неизвестный статус отклоняется, напоминание пишется один раз, удаление клиента чистит его данные, модели совпадают с миграциями, миграция откатывается и накатывается заново.

## Новая миграция

```bash
alembic revision -m "описание"
```

Миграции пишутся вручную, модели в `crm_bot/models.py` должны им соответствовать (это проверяет тест `test_models_match_migrations`).
