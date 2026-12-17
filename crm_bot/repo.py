"""Database queries. Callers own the session and the transaction."""

from datetime import date, datetime, time, timedelta

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from crm_bot.models import (
    ACTIVE,
    LANGUAGES,
    Block,
    Booking,
    Client,
    DayOff,
    Reminder,
    Service,
    WorkingHours,
)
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


async def working_hours(session: AsyncSession) -> list[WorkingHours]:
    return list(await session.scalars(select(WorkingHours).order_by(WorkingHours.weekday)))


async def days_off(session: AsyncSession, since: date) -> list[tuple[date, date]]:
    rows = await session.scalars(select(DayOff).where(DayOff.date_to >= since))
    return [(r.date_from, r.date_to) for r in rows]


async def busy_intervals(
    session: AsyncSession, start: datetime, end: datetime, exclude_id: int | None = None
) -> list[Interval]:
    """Active bookings and blocked time overlapping [start, end).
    `exclude_id` leaves out the booking being rescheduled, so its own time
    is not shown as busy."""
    bookings = select(Booking.starts_at, Booking.ends_at).where(
        Booking.status == ACTIVE,
        Booking.starts_at < end,
        Booking.ends_at > start,
    )
    if exclude_id is not None:
        bookings = bookings.where(Booking.id != exclude_id)
    blocks = select(Block.starts_at, Block.ends_at).where(Block.starts_at < end, Block.ends_at > start)
    rows = await session.execute(bookings.union_all(blocks))
    return [(s, e) for s, e in rows]


async def upcoming_bookings(session: AsyncSession, client_id: int, now: datetime) -> list[Booking]:
    result = await session.scalars(
        select(Booking)
        .where(Booking.client_id == client_id, Booking.status == ACTIVE, Booking.starts_at > now)
        .order_by(Booking.starts_at)
    )
    return list(result)


async def bookings_between(
    session: AsyncSession, start: datetime, end: datetime
) -> list[tuple[Booking, Client, Service]]:
    """Active bookings starting in [start, end), with client and service."""
    rows = await session.execute(
        select(Booking, Client, Service)
        .join(Client, Booking.client_id == Client.id)
        .join(Service, Booking.service_id == Service.id)
        .where(Booking.status == ACTIVE, Booking.starts_at >= start, Booking.starts_at < end)
        .order_by(Booking.starts_at)
    )
    return [tuple(r) for r in rows]


async def get_booking(session: AsyncSession, booking_id: int) -> tuple[Booking, Client, Service] | None:
    row = (
        await session.execute(
            select(Booking, Client, Service)
            .join(Client, Booking.client_id == Client.id)
            .join(Service, Booking.service_id == Service.id)
            .where(Booking.id == booking_id)
        )
    ).first()
    return tuple(row) if row else None


async def set_working_hours(
    session: AsyncSession, weekday: int, start: time, end: time,
    break_start: time | None = None, break_end: time | None = None,
) -> None:
    stmt = insert(WorkingHours).values(
        weekday=weekday, start_time=start, end_time=end, break_start=break_start, break_end=break_end
    )
    await session.execute(
        stmt.on_conflict_do_update(
            index_elements=[WorkingHours.weekday],
            set_={
                "start_time": stmt.excluded.start_time,
                "end_time": stmt.excluded.end_time,
                "break_start": stmt.excluded.break_start,
                "break_end": stmt.excluded.break_end,
            },
        )
    )


async def close_weekday(session: AsyncSession, weekday: int) -> None:
    await session.execute(delete(WorkingHours).where(WorkingHours.weekday == weekday))


async def add_day_off(session: AsyncSession, date_from: date, date_to: date, note: str | None) -> DayOff:
    day_off = DayOff(date_from=date_from, date_to=date_to, note=note)
    session.add(day_off)
    await session.flush()
    return day_off


async def list_days_off(session: AsyncSession, since: date) -> list[DayOff]:
    result = await session.scalars(
        select(DayOff).where(DayOff.date_to >= since).order_by(DayOff.date_from)
    )
    return list(result)


async def delete_day_off(session: AsyncSession, day_off_id: int) -> bool:
    result = await session.execute(delete(DayOff).where(DayOff.id == day_off_id))
    return result.rowcount > 0


async def all_services(session: AsyncSession) -> list[Service]:
    result = await session.scalars(select(Service).order_by(Service.id))
    return list(result)


async def add_service(session: AsyncSession, **fields) -> Service:
    service = Service(**fields)
    session.add(service)
    await session.flush()
    return service


async def reminder_candidates(
    session: AsyncSession, now: datetime, horizon: timedelta
) -> tuple[list[tuple[int, datetime, datetime]], set[tuple[int, str]]]:
    """Active bookings starting in (now, now + horizon] as (id, starts_at,
    created_at), and the reminders already sent for them."""
    rows = (
        await session.execute(
            select(Booking.id, Booking.starts_at, Booking.created_at)
            .join(Client, Booking.client_id == Client.id)
            .where(
                Client.telegram_id.is_not(None),
                Booking.status == ACTIVE,
                Booking.starts_at > now,
                Booking.starts_at <= now + horizon,
            )
        )
    ).all()
    ids = [r[0] for r in rows]
    sent = set()
    if ids:
        sent = set(
            (await session.execute(
                select(Reminder.booking_id, Reminder.kind).where(Reminder.booking_id.in_(ids))
            )).all()
        )
    return [tuple(r) for r in rows], sent


async def claim_reminder(session: AsyncSession, booking_id: int, kind: str) -> bool:
    """Records a reminder as sent. False if it already was."""
    claimed = await session.scalar(
        insert(Reminder)
        .values(booking_id=booking_id, kind=kind)
        .on_conflict_do_nothing()
        .returning(Reminder.booking_id)
    )
    return claimed is not None


async def offline_client(session: AsyncSession, name: str | None, phone: str | None) -> Client:
    """A client without Telegram, for bookings the master makes by hand.
    Reuses the client with the same phone number, if there is one."""
    if phone:
        existing = await session.scalar(select(Client).where(Client.phone == phone).limit(1))
        if existing:
            if name and not existing.name:
                existing.name = name
            return existing
    client = Client(name=name, phone=phone)
    session.add(client)
    await session.flush()
    return client


async def add_block(session: AsyncSession, start: datetime, end: datetime, note: str | None) -> Block:
    block = Block(starts_at=start, ends_at=end, note=note)
    session.add(block)
    await session.flush()
    return block


async def blocks_between(session: AsyncSession, start: datetime, end: datetime) -> list[Block]:
    result = await session.scalars(
        select(Block).where(Block.starts_at < end, Block.ends_at > start).order_by(Block.starts_at)
    )
    return list(result)


async def delete_block(session: AsyncSession, block_id: int) -> bool:
    result = await session.execute(delete(Block).where(Block.id == block_id))
    return result.rowcount > 0
