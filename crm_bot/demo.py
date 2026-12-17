"""Fills an empty database with a sample barbershop, for a demo bot.

    docker compose exec bot python -m crm_bot.demo

Does nothing if services already exist, so it cannot touch a real business."""

import asyncio
from datetime import datetime, time, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from crm_bot import clock, repo
from crm_bot.booking import Rules, SlotUnavailable, master_book
from crm_bot.config import get_settings
from crm_bot.db import make_engine, make_sessionmaker
from crm_bot.models import Service

SERVICES = [
    # en, lv, ru, minutes, EUR
    ("Men's haircut", "Vīriešu matu griezums", "Мужская стрижка", 45, 20),
    ("Beard trim", "Bārdas korekcija", "Коррекция бороды", 30, 15),
    ("Haircut and beard", "Matu griezums un bārda", "Стрижка и борода", 75, 32),
    ("Kids haircut", "Bērnu matu griezums", "Детская стрижка", 30, 15),
]
# Mon-Fri 10-19 with a lunch break, Sat 10-16, Sunday closed
WEEKDAY_HOURS = (time(10), time(19), time(13), time(14))
SATURDAY_HOURS = (time(10), time(16), None, None)
# sample visits on the next two working days: (day offset, hour, service number, name)
VISITS = [(0, 11, 1, "Jānis (demo)"), (0, 15, 3, "Artūrs (demo)"), (1, 10, 2, "Dmitrijs (demo)")]


async def seed(session: AsyncSession, rules: Rules, now: datetime) -> bool:
    if await session.scalar(select(func.count()).select_from(Service)):
        return False
    for en, lv, ru, minutes, price in SERVICES:
        await repo.add_service(
            session, name_en=en, name_lv=lv, name_ru=ru, duration_min=minutes, price=price
        )
    for weekday in range(5):
        await repo.set_working_hours(session, weekday, *WEEKDAY_HOURS)
    await repo.set_working_hours(session, 5, *SATURDAY_HOURS)

    days = []
    day = rules.today(now) + timedelta(days=1)
    while len(days) < 2:
        if day.weekday() < 5:
            days.append(day)
        day += timedelta(days=1)
    for offset, hour, service_id, name in VISITS:
        starts = datetime.combine(days[offset], time(hour), tzinfo=rules.tz)
        try:
            await master_book(session, rules, service_id, starts, name, None, now)
        except SlotUnavailable:
            pass
    await session.commit()
    return True


async def main() -> None:
    settings = get_settings()
    engine = make_engine(settings.database_url)
    try:
        async with make_sessionmaker(engine)() as session:
            done = await seed(session, Rules.from_settings(settings), clock.now())
    finally:
        await engine.dispose()
    print("demo data added" if done else "services already exist, nothing changed")


if __name__ == "__main__":
    asyncio.run(main())
