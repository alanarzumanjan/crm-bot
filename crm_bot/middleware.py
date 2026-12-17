from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import TelegramObject
from sqlalchemy.ext.asyncio import async_sessionmaker

from crm_bot import repo


class DbMiddleware(BaseMiddleware):
    """One session per update, committed after the handler.

    Also loads the client for the sender, so handlers get `session`,
    `client`, `is_new` and `lang`."""

    def __init__(self, sessionmaker: async_sessionmaker) -> None:
        self.sessionmaker = sessionmaker

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        async with self.sessionmaker() as session:
            data["session"] = session
            user = data.get("event_from_user")
            if user is not None:
                client, created = await repo.get_or_create_client(
                    session, user.id, user.language_code
                )
                data["client"] = client
                data["is_new"] = created
                data["lang"] = client.language
            result = await handler(event, data)
            await session.commit()
            return result
