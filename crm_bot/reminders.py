"""Reminders 24 hours and 2 hours before a visit.

A loop checks the database every minute. A reminder is recorded before it is
sent, so a restart never sends it twice; if sending fails, it is logged and
not retried."""

import asyncio
import logging
from collections.abc import Iterable
from datetime import datetime, timedelta

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from sqlalchemy.ext.asyncio import async_sessionmaker

from crm_bot import clock, repo
from crm_bot.booking import Rules
from crm_bot.i18n import fmt_date, fmt_time, t, with_address

log = logging.getLogger(__name__)

DAY = timedelta(hours=24)
SOON = timedelta(hours=2)


def due(
    bookings: Iterable[tuple[int, datetime, datetime]],
    sent: set[tuple[int, str]],
    now: datetime,
) -> list[tuple[int, str]]:
    """Which reminders to send now, from (id, starts_at, created_at).

    A reminder is skipped when the booking was made after its time: someone
    who books at noon for 15:00 needs neither. The 24h reminder is also
    skipped once the 2h window has started, so a client never gets both at
    once after downtime."""
    result = []
    for booking_id, starts_at, created_at in bookings:
        if starts_at <= now:
            continue
        if now >= starts_at - SOON:
            if created_at <= starts_at - SOON and (booking_id, "2h") not in sent:
                result.append((booking_id, "2h"))
        elif now >= starts_at - DAY:
            if created_at <= starts_at - DAY and (booking_id, "24h") not in sent:
                result.append((booking_id, "24h"))
    return result


async def send_due(
    bot: Bot, sessionmaker: async_sessionmaker, rules: Rules, now: datetime, address: str = ""
) -> int:
    async with sessionmaker() as session:
        bookings, sent = await repo.reminder_candidates(session, now, DAY)
        todo = due(bookings, sent, now)

    count = 0
    for booking_id, kind in todo:
        async with sessionmaker() as session:
            if not await repo.claim_reminder(session, booking_id, kind):
                continue
            b, c, s = await repo.get_booking(session, booking_id)
            await session.commit()

        local = b.starts_at.astimezone(rules.tz)
        text = t(
            c.language,
            f"reminder_{kind}",
            service=s.name(c.language),
            date=fmt_date(c.language, local),
            time=fmt_time(local),
        )
        text = with_address(text, address)
        try:
            await bot.send_message(c.telegram_id, text)
            count += 1
        except TelegramAPIError:
            log.exception("reminder %s for booking %s not delivered", kind, booking_id)
    return count


async def run(
    bot: Bot, sessionmaker: async_sessionmaker, rules: Rules, address: str = "", interval: float = 60
) -> None:
    while True:
        try:
            sent = await send_due(bot, sessionmaker, rules, clock.now(), address)
            if sent:
                log.info("sent %d reminders", sent)
        except Exception:
            log.exception("reminder check failed")
        await asyncio.sleep(interval)
