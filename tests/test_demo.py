from datetime import datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from crm_bot.booking import Rules
from crm_bot.config import Settings
from crm_bot.demo import seed
from tests.conftest import URL
from tests.fake_telegram import RIGA


async def test_demo_seeds_once(conn):
    rules = Rules.from_settings(Settings(_env_file=None, bot_token="1:x", admin_ids="1", database_url=URL))
    friday_evening = datetime(2027, 1, 15, 20, tzinfo=RIGA)
    engine = create_async_engine(URL)
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as session:
            assert await seed(session, rules, friday_evening)
            assert not await seed(session, rules, friday_evening)
    finally:
        await engine.dispose()

    assert await conn.scalar(text("SELECT count(*) FROM services")) == 4
    assert await conn.scalar(text("SELECT count(*) FROM working_hours")) == 6
    # Friday evening: the sample visits land on Monday and Tuesday, skipping the weekend
    days = (await conn.execute(text(
        "SELECT DISTINCT (starts_at AT TIME ZONE 'Europe/Riga')::date FROM bookings ORDER BY 1"
    ))).scalars().all()
    assert [d.isoformat() for d in days] == ["2027-01-18", "2027-01-19"]
    assert await conn.scalar(text("SELECT count(*) FROM bookings WHERE source = 'master'")) == 3
