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
    action: str  # start, book, mine, contacts, language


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


class Mine(CallbackData, prefix="bk"):
    id: int


class CancelAsk(CallbackData, prefix="bkc"):
    id: int


class CancelDo(CallbackData, prefix="bkx"):
    id: int


class Move(CallbackData, prefix="mv"):
    id: int


class MoveDay(CallbackData, prefix="mvd"):
    id: int
    day: str


class MoveSlot(CallbackData, prefix="mvs"):
    id: int
    ts: int


class MoveDo(CallbackData, prefix="mvx"):
    id: int
    ts: int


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
    kb.button(text=t(lang, "btn_my_bookings"), callback_data=Menu(action="mine"))
    kb.button(text=t(lang, "btn_contacts"), callback_data=Menu(action="contacts"))
    kb.button(text=t(lang, "btn_language"), callback_data=Menu(action="language"))
    kb.adjust(1, 1, 2)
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


def my_bookings(lang: str, items: list[tuple[int, str]]) -> InlineKeyboardMarkup:
    """items: (booking id, button label)."""
    kb = InlineKeyboardBuilder()
    for booking_id, label in items:
        kb.button(text=label, callback_data=Mine(id=booking_id))
    kb.adjust(1)
    kb.row(back_button(lang, Menu(action="start")))
    return kb.as_markup()


def booking_actions(lang: str, booking_id: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=t(lang, "btn_reschedule"), callback_data=Move(id=booking_id))
    kb.button(text=t(lang, "btn_cancel_booking"), callback_data=CancelAsk(id=booking_id))
    kb.adjust(2)
    kb.row(back_button(lang, Menu(action="mine")))
    return kb.as_markup()


def cancel_booking(lang: str, booking_id: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=t(lang, "btn_yes_cancel"), callback_data=CancelDo(id=booking_id))
    kb.button(text=t(lang, "btn_back"), callback_data=Mine(id=booking_id))
    kb.adjust(1)
    return kb.as_markup()


def move_days(lang: str, booking_id: int, items: list[date]) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for d in items:
        kb.button(text=fmt_date(lang, d), callback_data=MoveDay(id=booking_id, day=day_key(d)))
    kb.adjust(3)
    kb.row(back_button(lang, Mine(id=booking_id)))
    return kb.as_markup()


def move_times(lang: str, booking_id: int, items: list[datetime]) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for moment in items:
        kb.button(text=fmt_time(moment), callback_data=MoveSlot(id=booking_id, ts=to_ts(moment)))
    kb.adjust(4)
    kb.row(back_button(lang, Move(id=booking_id)))
    return kb.as_markup()


def move_confirm(lang: str, booking_id: int, ts: int, day: date) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=t(lang, "btn_confirm"), callback_data=MoveDo(id=booking_id, ts=ts))
    kb.button(text=t(lang, "btn_back"), callback_data=MoveDay(id=booking_id, day=day_key(day)))
    kb.adjust(1)
    return kb.as_markup()


def share_contact(lang: str) -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text=t(lang, "btn_share_contact"), request_contact=True)]],
        resize_keyboard=True,
        one_time_keyboard=True,
    )


def back_button(lang: str, target: CallbackData) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=t(lang, "btn_back"), callback_data=target.pack())
