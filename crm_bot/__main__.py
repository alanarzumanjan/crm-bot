"""Entry point. For now the bot only answers /start, so the deploy can be
checked end to end; the booking flow comes in step 3 of the spec."""

import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.filters import CommandStart
from aiogram.types import Message
from sqlalchemy import text

from crm_bot.config import get_settings
from crm_bot.db import make_engine

log = logging.getLogger("crm_bot")
dp = Dispatcher()


@dp.message(CommandStart())
async def start(message: Message) -> None:
    await message.answer("Бот работает. Запись появится в следующей версии.")


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    settings = get_settings()

    engine = make_engine(settings.database_url)
    async with engine.connect() as conn:
        await conn.execute(text("SELECT 1"))
    log.info("database reachable")

    bot = Bot(settings.bot_token)
    try:
        await dp.start_polling(bot)
    finally:
        await bot.session.close()
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
