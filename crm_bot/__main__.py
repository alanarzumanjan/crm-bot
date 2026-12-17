import asyncio
import logging

from aiogram import Bot
from sqlalchemy import text

from crm_bot.app import build_dispatcher
from crm_bot.config import get_settings
from crm_bot.db import make_engine, make_sessionmaker

log = logging.getLogger("crm_bot")


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    settings = get_settings()

    engine = make_engine(settings.database_url)
    async with engine.connect() as conn:
        await conn.execute(text("SELECT 1"))
    log.info("database reachable")

    dp = build_dispatcher(settings, make_sessionmaker(engine))
    bot = Bot(settings.bot_token)
    try:
        await dp.start_polling(bot)
    finally:
        await bot.session.close()
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
