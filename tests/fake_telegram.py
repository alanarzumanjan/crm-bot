"""A fake Telegram API and update builders for driving the dispatcher in tests."""

from datetime import datetime, time
from itertools import count
from zoneinfo import ZoneInfo

from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.methods import AnswerCallbackQuery, EditMessageText, SendMessage
from aiogram.types import CallbackQuery, Chat, Message, MessageEntity, Update, User
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from crm_bot import clock
from crm_bot.app import build_dispatcher
from crm_bot.config import Settings
from tests.conftest import URL

RIGA = ZoneInfo("Europe/Riga")
NOW = datetime(2027, 1, 10, 18, tzinfo=RIGA)  # Sunday
CLIENT = User(id=100, is_bot=False, first_name="Anna")
ADMIN = User(id=999, is_bot=False, first_name="Master")
# a second master; its id sorts first, so the last notice goes to ADMIN
ADMIN2 = User(id=500, is_bot=False, first_name="Second")
ids = count(1)


class FakeSession(BaseSession):
    def __init__(self):
        super().__init__()
        self.sent: list = []

    async def make_request(self, bot, method, timeout=None):
        self.sent.append(method)
        if isinstance(method, (SendMessage, EditMessageText)):
            chat_id = getattr(method, "chat_id", None) or 0
            return Message(
                message_id=next(ids), date=NOW, chat=Chat(id=chat_id, type="private"), text=method.text
            )
        if isinstance(method, AnswerCallbackQuery):
            return True
        raise AssertionError(f"unexpected method {type(method).__name__}")

    async def stream_content(self, *args, **kwargs):
        raise NotImplementedError

    async def close(self):
        pass

    def messages(self) -> list:
        return [m for m in self.sent if isinstance(m, (SendMessage, EditMessageText))]

    def texts(self) -> list[str]:
        return [m.text for m in self.messages()]

    def texts_to(self, chat_id: int) -> list[str]:
        return [m.text for m in self.messages() if m.chat_id == chat_id]

    def last_markup(self):
        return self.messages()[-1].reply_markup


def chat(user: User) -> Chat:
    return Chat(id=user.id, type="private")


def message(user: User = CLIENT, **kwargs) -> Update:
    msg = Message(message_id=next(ids), date=NOW, chat=chat(user), from_user=user, **kwargs)
    return Update(update_id=next(ids), message=msg)


def command(text_: str, user: User = CLIENT) -> Update:
    name = text_.split()[0]
    entity = MessageEntity(type="bot_command", offset=0, length=len(name))
    return message(user, text=text_, entities=[entity])


def press(data, user: User = CLIENT) -> Update:
    packed = data if isinstance(data, str) else data.pack()
    host = Message(message_id=next(ids), date=NOW, chat=chat(user), from_user=user, text="x")
    query = CallbackQuery(id=str(next(ids)), from_user=user, chat_instance="c", data=packed, message=host)
    return Update(update_id=next(ids), callback_query=query)


async def seed_haircut_and_hours(conn) -> None:
    await conn.execute(
        text(
            "INSERT INTO services (name_lv, name_ru, name_en, duration_min, price) "
            "VALUES ('Griezums', 'Стрижка', 'Haircut', 30, 15)"
        )
    )
    for weekday in range(5):
        await conn.execute(
            text("INSERT INTO working_hours VALUES (:d, :s, :e)"),
            {"d": weekday, "s": time(10), "e": time(12)},
        )
    await conn.commit()


async def bot_env(conn, monkeypatch, storage=None, **settings_kwargs):
    """Seeds data, fixes the clock and yields (dispatcher, bot, fake api)."""
    await seed_haircut_and_hours(conn)
    monkeypatch.setattr(clock, "now", lambda: NOW)
    engine = create_async_engine(URL)
    settings = Settings(
        bot_token="1:test", admin_ids=f"{ADMIN.id},{ADMIN2.id}", database_url=URL, **settings_kwargs
    )
    dp = build_dispatcher(settings, async_sessionmaker(engine, expire_on_commit=False), storage)
    api = FakeSession()
    try:
        yield dp, Bot("1:test", session=api), api
    finally:
        await engine.dispose()
