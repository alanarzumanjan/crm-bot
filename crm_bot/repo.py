"""Database queries. Callers own the session and the transaction."""

from datetime import date, datetime

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from crm_bot.models import ACTIVE, LANGUAGES, Booking, Client, DayOff, Service, WorkingHours
from crm_bot.slots import Interval


async def get_or_create_client(
    session: AsyncSession, telegram_id: int, language: str | None = None
) -> tuple[Client, bool]:
    """Returns the client and whether it was created now. A new client gets
    `language` if it is supported, otherwise the database default (en)."""
    values = {"telegram_id": telegram_id}
    if language in LANGUAGES:
        values["language"] = language
    created_id = await session.scalar(
        insert(Client)
        .values(**values)
        .on_conflict_do_nothing(index_elements=[Client.telegram_id])
        .returning(Client.id)
    )
    client = await session.scalar(select(Client).where(Client.telegram_id == telegram_id))
    return client, created_id is not None


async def delete_client(session: AsyncSession, client_id: int) -> None:
    """Bookings and reminders go with the client (ON DELETE CASCADE)."""
    await session.execute(delete(Client).where(Client.id == client_id))


async def active_services(session: AsyncSession) -> list[Service]:
    result = await session.scalars(select(Service).where(Service.active).order_by(Service.id))
    return list(result)


async def get_service(session: AsyncSession, service_id: int) -> Service | None:
    return await session.get(Service, service_id)


async def working_hours(session: AsyncSession) -> dict[int, tuple]:
    rows = await session.scalars(select(WorkingHours))
    return {r.weekday: (r.start_time, r.end_time) for r in rows}


async def days_off(session: AsyncSession, since: date) -> list[tuple[date, date]]:
    rows = await session.scalars(select(DayOff).where(DayOff.date_to >= since))
    return [(r.date_from, r.date_to) for r in rows]


async def busy_intervals(session: AsyncSession, start: datetime, end: datetime) -> list[Interval]:
    rows = await session.execute(
        select(Booking.starts_at, Booking.ends_at).where(
            Booking.status == ACTIVE,
            Booking.starts_at < end,
            Booking.ends_at > start,
        )
    )
    return [(s, e) for s, e in rows]


async def upcoming_bookings(session: AsyncSession, client_id: int, now: datetime) -> list[Booking]:
    result = await session.scalars(
        select(Booking)
        .where(Booking.client_id == client_id, Booking.status == ACTIVE, Booking.starts_at > now)
        .order_by(Booking.starts_at)
    )
    return list(result)
