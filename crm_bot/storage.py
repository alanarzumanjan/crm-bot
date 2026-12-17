from datetime import timedelta

from aiogram.fsm.storage.base import BaseStorage
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.fsm.storage.redis import DefaultKeyBuilder, RedisStorage

# a booking left half-way is forgotten after a day
STATE_TTL = timedelta(hours=24)


def make_storage(redis_url: str) -> BaseStorage:
    """Redis keeps conversation state across restarts; memory is for tests and local runs."""
    if not redis_url:
        return MemoryStorage()
    return RedisStorage.from_url(
        redis_url,
        # the bot id in the key lets two bots share one Redis without mixing states
        key_builder=DefaultKeyBuilder(with_bot_id=True),
        state_ttl=STATE_TTL,
        data_ttl=STATE_TTL,
    )
