"""Inline keyboards and their callback data. Telegram limits callback data
to 64 bytes, so it carries ids and timestamps only."""

from datetime import date, datetime, timezone

from aiogram.filters.callback_data import CallbackData
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
)
from aiogram.utils.keyboard import InlineKeyboardBuilder

from crm_bot.i18n import LANGUAGE_NAMES, fmt_date, fmt_price, fmt_time, t
from crm_bot.models import LANGUAGES, Service


class Lang(CallbackData, prefix="lang"):
    code: str


class Menu(CallbackData, prefix="menu"):
    action: str  # book, language


class Svc(CallbackData, prefix="svc"):
    id: int


class Day(CallbackData, prefix="day"):
    svc: int
    day: str  # YYYYMMDD


class Slot(CallbackData, prefix="slot"):
    svc: int
    ts: int  # unix seconds


class Confirm(CallbackData, prefix="ok"):
    svc: int
    ts: int


class Delete(CallbackData, prefix="del"):
    confirm: bool


def day_key(day: date) -> str:
    return day.strftime("%Y%m%d")


def parse_day(key: str) -> date:
    return datetime.strptime(key, "%Y%m%d").date()


def to_ts(moment: datetime) -> int:
    return int(moment.timestamp())


def from_ts(ts: int) -> datetime:
    return datetime.fromtimestamp(ts, tz=timezone.utc)


def languages() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for code in LANGUAGES:
        kb.button(text=LANGUAGE_NAMES[code], callback_data=Lang(code=code))
    kb.adjust(3)
    return kb.as_markup()


def menu(lang: str) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=t(lang, "btn_book"), callback_data=Menu(action="book"))
    kb.button(text=t(lang, "btn_language"), callback_data=Menu(action="language"))
    kb.adjust(1)
    return kb.as_markup()


def services(lang: str, items: list[Service], currency: str) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for s in items:
        label = t(
            lang,
            "service_button",
            name=s.name(lang),
            duration=s.duration_min,
            price=fmt_price(s.price, currency),
        )
        kb.button(text=label, callback_data=Svc(id=s.id))
    kb.adjust(1)
    return kb.as_markup()


def days(lang: str, service_id: int, items: list[date]) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for d in items:
        kb.button(text=fmt_date(lang, d), callback_data=Day(svc=service_id, day=day_key(d)))
    kb.adjust(3)
    kb.row(back_button(lang, Menu(action="book")))
    return kb.as_markup()


def times(lang: str, service_id: int, items: list[datetime]) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for moment in items:
        kb.button(text=fmt_time(moment), callback_data=Slot(svc=service_id, ts=to_ts(moment)))
    kb.adjust(4)
    kb.row(back_button(lang, Svc(id=service_id)))
    return kb.as_markup()


def confirm(lang: str, service_id: int, ts: int, day: date) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=t(lang, "btn_confirm"), callback_data=Confirm(svc=service_id, ts=ts))
    kb.button(text=t(lang, "btn_back"), callback_data=Day(svc=service_id, day=day_key(day)))
    kb.adjust(1)
    return kb.as_markup()


def delete(lang: str) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=t(lang, "btn_delete"), callback_data=Delete(confirm=True))
    kb.button(text=t(lang, "btn_cancel"), callback_data=Delete(confirm=False))
    kb.adjust(2)
    return kb.as_markup()


def share_contact(lang: str) -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text=t(lang, "btn_share_contact"), request_contact=True)]],
        resize_keyboard=True,
        one_time_keyboard=True,
    )


def back_button(lang: str, target: CallbackData) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=t(lang, "btn_back"), callback_data=target.pack())
