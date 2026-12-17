from aiogram import Dispatcher
from aiogram.fsm.storage.base import BaseStorage
from sqlalchemy.ext.asyncio import async_sessionmaker

from crm_bot.booking import Rules
from crm_bot.config import Settings
from crm_bot.handlers import build_routers
from crm_bot.middleware import DbMiddleware


def build_dispatcher(
    settings: Settings,
    sessionmaker: async_sessionmaker,
    storage: BaseStorage | None = None,
) -> Dispatcher:
    dp = Dispatcher(storage=storage, settings=settings, rules=Rules.from_settings(settings))
    dp.update.outer_middleware(DbMiddleware(sessionmaker))
    dp.include_routers(*build_routers())
    return dp
