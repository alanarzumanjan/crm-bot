"""Booking rules on top of the database: what can be booked and booking it."""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from crm_bot import repo
from crm_bot.config import Settings
from crm_bot.models import ACTIVE, Booking, Client, Service
from crm_bot.slots import Schedule, days_with_slots, free_slots


class SlotUnavailable(Exception):
    """The service or time can no longer be booked."""


class BookingNotFound(Exception):
    """No active upcoming booking with this id."""


@dataclass(frozen=True)
class Rules:
    tz: ZoneInfo
    horizon_days: int
    lead: timedelta
    step: timedelta

    @classmethod
    def from_settings(cls, s: Settings) -> "Rules":
        return cls(
            tz=s.tz,
            horizon_days=s.booking_days,
            lead=timedelta(minutes=s.min_lead_minutes),
            step=timedelta(minutes=s.slot_step_minutes),
        )

    def today(self, now: datetime) -> date:
        return now.astimezone(self.tz).date()

    def day_bounds(self, day: date) -> tuple[datetime, datetime]:
        start = datetime.combine(day, datetime.min.time(), tzinfo=self.tz)
        end = datetime.combine(day + timedelta(days=1), datetime.min.time(), tzinfo=self.tz)
        return start, end


async def _schedule(session: AsyncSession, rules: Rules, now: datetime) -> Schedule:
    return Schedule(
        hours=await repo.working_hours(session),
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
    session: AsyncSession, rules: Rules, service_id: int, now: datetime
) -> list[date]:
    service = await _active_service(session, service_id)
    first = rules.today(now)
    start, _ = rules.day_bounds(first)
    _, end = rules.day_bounds(first + timedelta(days=rules.horizon_days - 1))
    return days_with_slots(
        await _schedule(session, rules, now),
        first,
        rules.horizon_days,
        timedelta(minutes=service.duration_min),
        await repo.busy_intervals(session, start, end),
        now + rules.lead,
    )


async def available_times(
    session: AsyncSession, rules: Rules, service_id: int, day: date, now: datetime
) -> list[datetime]:
    service = await _active_service(session, service_id)
    if not rules.today(now) <= day < rules.today(now) + timedelta(days=rules.horizon_days):
        return []
    start, end = rules.day_bounds(day)
    return free_slots(
        await _schedule(session, rules, now),
        day,
        timedelta(minutes=service.duration_min),
        await repo.busy_intervals(session, start, end),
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
