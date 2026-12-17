import asyncio
import logging

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import BotCommand, BotCommandScopeChat, BotCommandScopeDefault
from sqlalchemy import text

from crm_bot import reminders
from crm_bot.app import build_dispatcher
from crm_bot.booking import Rules
from crm_bot.config import get_settings
from crm_bot.db import make_engine, make_sessionmaker
from crm_bot.storage import make_storage

log = logging.getLogger("crm_bot")

CLIENT_COMMANDS = [
    BotCommand(command="start", description="Book"),
    BotCommand(command="privacy", description="How my data is used"),
    BotCommand(command="delete_me", description="Delete my data"),
]
MASTER_COMMANDS = [
    BotCommand(command="start", description="Menu"),
    BotCommand(command="today", description="Bookings today"),
    BotCommand(command="tomorrow", description="Bookings tomorrow"),
    BotCommand(command="week", description="Bookings for 7 days"),
    BotCommand(command="hours", description="Working hours"),
    BotCommand(command="off", description="Days off"),
    BotCommand(command="services", description="Services"),
    BotCommand(command="help", description="All commands"),
]


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    settings = get_settings()

    engine = make_engine(settings.database_url)
    async with engine.connect() as conn:
        await conn.execute(text("SELECT 1"))
    log.info("database reachable")

    sessionmaker = make_sessionmaker(engine)
    storage = make_storage(settings.redis_url)
    if not settings.redis_url:
        log.warning("REDIS_URL is empty: conversations in progress are lost on restart")
    dp = build_dispatcher(settings, sessionmaker, storage)
    bot = Bot(settings.bot_token)
    await bot.set_my_commands(CLIENT_COMMANDS, scope=BotCommandScopeDefault())
    for admin_id in settings.admins:
        try:
            await bot.set_my_commands(MASTER_COMMANDS, scope=BotCommandScopeChat(chat_id=admin_id))
        except TelegramAPIError:
            # this master has not opened the bot yet; restart after they do
            log.warning("could not set master commands for %s", admin_id)
    reminder_task = asyncio.create_task(
        reminders.run(bot, sessionmaker, Rules.from_settings(settings), settings.business_address)
    )
    try:
        await dp.start_polling(bot)
    finally:
        reminder_task.cancel()
        await storage.close()
        await bot.session.close()
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
