"""Conversation state survives a restart when it lives in Redis (TEST_REDIS_URL)."""

import os
from datetime import datetime

import pytest
from aiogram import Bot
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.fsm.storage.redis import RedisStorage
from aiogram.types import Contact
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from crm_bot import keyboards as kb
from crm_bot.app import build_dispatcher
from crm_bot.storage import make_storage
from tests.conftest import URL
from tests.fake_telegram import CLIENT, RIGA, FakeSession, bot_env, command, message, press

REDIS_URL = os.environ.get("TEST_REDIS_URL")


def test_no_redis_url_means_memory():
    assert isinstance(make_storage(""), MemoryStorage)


@pytest.fixture
async def redis_storage():
    if not REDIS_URL:
        pytest.skip("TEST_REDIS_URL is not set")
    storage = make_storage(REDIS_URL)
    assert isinstance(storage, RedisStorage)
    await storage.redis.flushdb()
    yield storage
    await storage.close()


async def test_booking_continues_after_restart(migrated, conn, monkeypatch, redis_storage):
    monday_10 = kb.to_ts(datetime(2027, 1, 11, 10, tzinfo=RIGA))
    async for dp, bot, api in bot_env(conn, monkeypatch, storage=redis_storage):
        await dp.feed_update(bot, command("/start"))
        await dp.feed_update(bot, press(kb.Lang(code="en")))
        await dp.feed_update(bot, press(kb.Svc(id=1)))
        await dp.feed_update(bot, press(kb.Day(svc=1, day="20270111")))
        await dp.feed_update(bot, press(kb.Slot(svc=1, ts=monday_10)))
        await dp.feed_update(bot, press(kb.Confirm(svc=1, ts=monday_10)))
        assert api.texts()[-1].startswith("Share your phone number")
        settings = dp.workflow_data["settings"]

    # the process restarts: a fresh dispatcher and a fresh connection to the same Redis
    fresh = make_storage(REDIS_URL)
    engine = create_async_engine(URL)
    try:
        dp2 = build_dispatcher(settings, async_sessionmaker(engine, expire_on_commit=False), fresh)
        api2 = FakeSession()
        bot2 = Bot("1:test", session=api2)
        own = Contact(phone_number="+37120000000", first_name="Anna", user_id=CLIENT.id)
        await dp2.feed_update(bot2, message(CLIENT, contact=own))
        assert api2.texts_to(CLIENT.id)[-1] == "You are booked: Haircut, Mon 11.01 at 10:00."
        assert await conn.scalar(text("SELECT count(*) FROM bookings")) == 1
    finally:
        await fresh.close()
        await engine.dispose()
