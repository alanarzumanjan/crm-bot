from datetime import datetime

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from crm_bot.models import Base


async def seed(conn) -> None:
    await conn.execute(text("INSERT INTO clients (telegram_id) VALUES (1), (2)"))
    await conn.execute(
        text(
            "INSERT INTO services (name_lv, name_ru, name_en, duration_min, price) "
            "VALUES ('Griezums', 'Стрижка', 'Haircut', 30, 15)"
        )
    )


async def book(conn, client: int, start: str, end: str, status: str = "active") -> None:
    await conn.execute(
        text(
            "INSERT INTO bookings (client_id, service_id, starts_at, ends_at, status) "
            "VALUES (:c, 1, :s, :e, :st)"
        ),
        {
            "c": client,
            "s": datetime.fromisoformat(start),
            "e": datetime.fromisoformat(end),
            "st": status,
        },
    )


async def test_overlapping_active_bookings_are_rejected(conn):
    await seed(conn)
    await book(conn, 1, "2027-01-10T10:00+02:00", "2027-01-10T10:30+02:00")
    with pytest.raises(IntegrityError, match="no_overlap"):
        await book(conn, 2, "2027-01-10T10:15+02:00", "2027-01-10T10:45+02:00")


async def test_back_to_back_bookings_are_allowed(conn):
    await seed(conn)
    await book(conn, 1, "2027-01-10T10:00+02:00", "2027-01-10T10:30+02:00")
    await book(conn, 2, "2027-01-10T10:30+02:00", "2027-01-10T11:00+02:00")


async def test_canceled_booking_frees_the_slot(conn):
    await seed(conn)
    await book(conn, 1, "2027-01-10T10:00+02:00", "2027-01-10T10:30+02:00", "canceled_by_client")
    await book(conn, 2, "2027-01-10T10:00+02:00", "2027-01-10T10:30+02:00")


async def test_unknown_status_is_rejected(conn):
    await seed(conn)
    with pytest.raises(IntegrityError, match="status_known"):
        await book(conn, 1, "2027-01-10T10:00+02:00", "2027-01-10T10:30+02:00", "done")


async def test_reminder_is_recorded_once(conn):
    await seed(conn)
    await book(conn, 1, "2027-01-10T10:00+02:00", "2027-01-10T10:30+02:00")
    await conn.execute(text("INSERT INTO reminders (booking_id, kind) VALUES (1, '24h')"))
    with pytest.raises(IntegrityError):
        await conn.execute(text("INSERT INTO reminders (booking_id, kind) VALUES (1, '24h')"))


async def test_deleting_client_removes_their_data(conn):
    await seed(conn)
    await book(conn, 1, "2027-01-10T10:00+02:00", "2027-01-10T10:30+02:00")
    await conn.execute(text("INSERT INTO reminders (booking_id, kind) VALUES (1, '24h')"))
    await conn.execute(text("DELETE FROM clients WHERE id = 1"))
    left = await conn.scalar(text("SELECT count(*) FROM bookings"))
    assert left == 0


async def test_models_match_migrations(conn):
    diff = await conn.run_sync(
        lambda sync: compare_metadata(MigrationContext.configure(sync), Base.metadata)
    )
    assert diff == []


def test_downgrade_and_upgrade_again(migrated):
    command.downgrade(migrated, "base")
    command.upgrade(migrated, "head")
