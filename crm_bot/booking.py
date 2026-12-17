"""Booking rules on top of the database: what can be booked and booking it."""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from crm_bot import repo
from crm_bot.config import Settings
from crm_bot.models import ACTIVE, CANCELED_BY_CLIENT, Booking, Client, Service
from crm_bot.slots import Schedule, days_with_slots, free_slots, overlaps


class SlotUnavailable(Exception):
    """The service or time can no longer be booked."""


class BookingNotFound(Exception):
    """No active upcoming booking with this id."""


class TooLate(Exception):
    """Less than the notice period is left before the visit."""


class TooManyBookings(Exception):
    """The client already holds the maximum number of upcoming bookings."""


@dataclass(frozen=True)
class Rules:
    tz: ZoneInfo
    horizon_days: int
    lead: timedelta
    step: timedelta
    notice: timedelta = timedelta(hours=2)
    max_active: int = 0  # 0 means no limit

    @classmethod
    def from_settings(cls, s: Settings) -> "Rules":
        return cls(
            tz=s.tz,
            horizon_days=s.booking_days,
            lead=timedelta(minutes=s.min_lead_minutes),
            step=timedelta(minutes=s.slot_step_minutes),
            notice=timedelta(minutes=s.cancel_notice_minutes),
            max_active=s.max_active_bookings,
        )

    def today(self, now: datetime) -> date:
        return now.astimezone(self.tz).date()

    def day_bounds(self, day: date) -> tuple[datetime, datetime]:
        start = datetime.combine(day, datetime.min.time(), tzinfo=self.tz)
        end = datetime.combine(day + timedelta(days=1), datetime.min.time(), tzinfo=self.tz)
        return start, end


async def schedule(session: AsyncSession, rules: Rules, now: datetime) -> Schedule:
    rows = await repo.working_hours(session)
    return Schedule(
        hours={r.weekday: (r.start_time, r.end_time) for r in rows},
        breaks={r.weekday: (r.break_start, r.break_end) for r in rows if r.break_start},
        tz=rules.tz,
        days_off=await repo.days_off(session, rules.today(now)),
        step=rules.step,
    )


async def _active_service(session: AsyncSession, service_id: int) -> Service:
    service = await repo.get_service(session, service_id)
    if service is None or not service.active:
        raise SlotUnavailable
    return service


async def available_days(
    session: AsyncSession, rules: Rules, service_id: int, now: datetime, exclude_id: int | None = None
) -> list[date]:
    service = await _active_service(session, service_id)
    first = rules.today(now)
    start, _ = rules.day_bounds(first)
    _, end = rules.day_bounds(first + timedelta(days=rules.horizon_days - 1))
    return days_with_slots(
        await schedule(session, rules, now),
        first,
        rules.horizon_days,
        timedelta(minutes=service.duration_min),
        await repo.busy_intervals(session, start, end, exclude_id),
        now + rules.lead,
    )


async def available_times(
    session: AsyncSession,
    rules: Rules,
    service_id: int,
    day: date,
    now: datetime,
    exclude_id: int | None = None,
) -> list[datetime]:
    service = await _active_service(session, service_id)
    if not rules.today(now) <= day < rules.today(now) + timedelta(days=rules.horizon_days):
        return []
    start, end = rules.day_bounds(day)
    return free_slots(
        await schedule(session, rules, now),
        day,
        timedelta(minutes=service.duration_min),
        await repo.busy_intervals(session, start, end, exclude_id),
        now + rules.lead,
    )


async def book(
    session: AsyncSession,
    rules: Rules,
    client: Client,
    service_id: int,
    starts_at: datetime,
    now: datetime,
) -> tuple[Booking, Service]:
    """Creates an active booking or raises SlotUnavailable.

    The slot is checked against the current schedule first. Two clients
    racing for the same time are stopped by the no_overlap constraint.
    """
    service = await _active_service(session, service_id)
    # lock the client row so two quick confirms cannot both pass the limit
    await session.execute(select(Client.id).where(Client.id == client.id).with_for_update())
    await check_limit(session, rules, client.id, now)
    day = starts_at.astimezone(rules.tz).date()
    if starts_at not in await available_times(session, rules, service_id, day, now):
        raise SlotUnavailable

    booking = Booking(
        client_id=client.id,
        service_id=service.id,
        starts_at=starts_at,
        ends_at=starts_at + timedelta(minutes=service.duration_min),
    )
    try:
        async with session.begin_nested():
            session.add(booking)
    except IntegrityError as e:
        if "no_overlap" in str(e.orig):
            raise SlotUnavailable from e
        raise
    return booking, service


async def cancel(
    session: AsyncSession, booking_id: int, status: str, now: datetime
) -> tuple[Booking, Client, Service]:
    """Marks an active upcoming booking as canceled with `status`."""
    found = await repo.get_booking(session, booking_id)
    if found is None:
        raise BookingNotFound
    booking, client, service = found
    if booking.status != ACTIVE or booking.starts_at <= now:
        raise BookingNotFound
    booking.status = status
    await session.flush()
    return booking, client, service


async def client_booking(
    session: AsyncSession, client_id: int, booking_id: int, now: datetime
) -> tuple[Booking, Client, Service]:
    """An active upcoming booking that belongs to the client."""
    found = await repo.get_booking(session, booking_id)
    if found is None:
        raise BookingNotFound
    b = found[0]
    if b.client_id != client_id or b.status != ACTIVE or b.starts_at <= now:
        raise BookingNotFound
    return found


async def client_cancel(
    session: AsyncSession, rules: Rules, client_id: int, booking_id: int, now: datetime
) -> tuple[Booking, Client, Service]:
    found = await client_booking(session, client_id, booking_id, now)
    if found[0].starts_at - now < rules.notice:
        raise TooLate
    found[0].status = CANCELED_BY_CLIENT
    await session.flush()
    return found


async def reschedule(
    session: AsyncSession,
    rules: Rules,
    client: Client,
    booking_id: int,
    new_start: datetime,
    now: datetime,
) -> tuple[Booking, Booking, Service]:
    """Cancels the old booking and books the new time in one step. If the new
    time is taken, nothing changes and SlotUnavailable is raised."""
    async with session.begin_nested():
        old, _, _ = await client_cancel(session, rules, client.id, booking_id, now)
        new, service = await book(session, rules, client, old.service_id, new_start, now)
    return old, new, service


async def master_times(session: AsyncSession, rules: Rules, service_id: int, day: date, now: datetime) -> list[datetime]:
    """Free start times for a booking the master makes: no lead time and no
    booking horizon, the rest as for clients."""
    service = await repo.get_service(session, service_id)
    if service is None:
        raise SlotUnavailable
    start, end = rules.day_bounds(day)
    return free_slots(
        await schedule(session, rules, now),
        day,
        timedelta(minutes=service.duration_min),
        await repo.busy_intervals(session, start, end),
        now,
    )


async def master_book(
    session: AsyncSession,
    rules: Rules,
    service_id: int,
    starts_at: datetime,
    name: str | None,
    phone: str | None,
    now: datetime,
) -> tuple[Booking, Client, Service]:
    """A booking the master makes by hand, for a phone call or a walk-in.

    Working hours are not enforced, the master may stay late. Overlaps with
    other bookings and blocked time are refused. Earlier today is allowed, so
    a walk-in can be recorded after the fact."""
    service = await repo.get_service(session, service_id)
    if service is None:
        raise SlotUnavailable
    if starts_at.astimezone(rules.tz).date() < rules.today(now):
        raise SlotUnavailable
    ends_at = starts_at + timedelta(minutes=service.duration_min)
    if overlaps(starts_at, ends_at, await repo.busy_intervals(session, starts_at, ends_at)):
        raise SlotUnavailable

    client = await repo.offline_client(session, name, phone)
    booking = Booking(
        client_id=client.id, service_id=service.id, starts_at=starts_at, ends_at=ends_at, source="master"
    )
    try:
        async with session.begin_nested():
            session.add(booking)
    except IntegrityError as e:
        if "no_overlap" in str(e.orig):
            raise SlotUnavailable from e
        raise
    return booking, client, service


async def check_limit(session: AsyncSession, rules: Rules, client_id: int, now: datetime) -> None:
    """Raises TooManyBookings when the client is at the limit."""
    if rules.max_active and len(await repo.upcoming_bookings(session, client_id, now)) >= rules.max_active:
        raise TooManyBookings
