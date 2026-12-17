"""Client side: language, booking flow, data deletion."""

import logging
from datetime import datetime, timezone

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message, ReplyKeyboardRemove
from sqlalchemy.ext.asyncio import AsyncSession

from crm_bot import booking, keyboards as kb, repo
from crm_bot.booking import Rules, SlotUnavailable
from crm_bot.config import Settings
from crm_bot.i18n import TEXTS, fmt_date, fmt_price, fmt_time, t
from crm_bot.models import LANGUAGES, Client

log = logging.getLogger(__name__)


class ContactStep(StatesGroup):
    waiting = State()


def now() -> datetime:
    return datetime.now(timezone.utc)


async def edit(callback: CallbackQuery, text: str, markup: InlineKeyboardMarkup | None = None) -> None:
    try:
        await callback.message.edit_text(text, reply_markup=markup)
    except TelegramBadRequest as e:
        if "message is not modified" not in str(e):
            raise


async def notify_admin(bot: Bot, settings: Settings, text: str) -> None:
    try:
        await bot.send_message(settings.admin_id, text)
    except TelegramAPIError:
        log.exception("could not notify admin")


def all_languages_prompt() -> str:
    return "\n".join(TEXTS[code]["choose_language"] for code in LANGUAGES)


async def start(message: Message, is_new: bool, lang: str, state: FSMContext) -> None:
    await state.clear()
    if is_new:
        await message.answer(all_languages_prompt(), reply_markup=kb.languages())
    else:
        await message.answer(t(lang, "menu"), reply_markup=kb.menu(lang))


async def choose_language(callback: CallbackQuery, callback_data: kb.Lang, client: Client) -> None:
    lang = callback_data.code if callback_data.code in LANGUAGES else "en"
    client.language = lang
    await edit(callback, f"{t(lang, 'privacy')}\n\n{t(lang, 'menu')}", kb.menu(lang))
    await callback.answer()


async def language_menu(callback: CallbackQuery) -> None:
    await edit(callback, all_languages_prompt(), kb.languages())
    await callback.answer()


async def show_services(
    callback: CallbackQuery, session: AsyncSession, lang: str, settings: Settings
) -> None:
    items = await repo.active_services(session)
    if items:
        await edit(callback, t(lang, "choose_service"), kb.services(lang, items, settings.currency))
    else:
        await edit(callback, t(lang, "no_services"), kb.menu(lang))
    await callback.answer()


async def show_days(
    callback: CallbackQuery, session: AsyncSession, rules: Rules, lang: str, service_id: int,
    prefix: str = "",
) -> None:
    try:
        days = await booking.available_days(session, rules, service_id, now())
    except SlotUnavailable:
        await edit(callback, t(lang, "no_services"), kb.menu(lang))
        return
    service = await repo.get_service(session, service_id)
    if days:
        text = t(lang, "choose_day", service=service.name(lang))
    else:
        text = t(lang, "no_days", days=rules.horizon_days)
    await edit(callback, prefix + text, kb.days(lang, service_id, days))


async def choose_service(
    callback: CallbackQuery, callback_data: kb.Svc, session: AsyncSession, rules: Rules, lang: str
) -> None:
    await show_days(callback, session, rules, lang, callback_data.id)
    await callback.answer()


async def choose_day(
    callback: CallbackQuery, callback_data: kb.Day, session: AsyncSession, rules: Rules, lang: str
) -> None:
    day = kb.parse_day(callback_data.day)
    try:
        slots = await booking.available_times(session, rules, callback_data.svc, day, now())
    except SlotUnavailable:
        slots = []
    if not slots:
        await show_days(callback, session, rules, lang, callback_data.svc, t(lang, "slot_taken") + "\n\n")
    else:
        service = await repo.get_service(session, callback_data.svc)
        text = t(lang, "choose_time", service=service.name(lang), date=fmt_date(lang, day))
        await edit(callback, text, kb.times(lang, callback_data.svc, slots))
    await callback.answer()


async def choose_time(
    callback: CallbackQuery,
    callback_data: kb.Slot,
    session: AsyncSession,
    rules: Rules,
    lang: str,
    settings: Settings,
) -> None:
    service = await repo.get_service(session, callback_data.svc)
    if service is None or not service.active:
        await edit(callback, t(lang, "no_services"), kb.menu(lang))
        await callback.answer()
        return
    moment = kb.from_ts(callback_data.ts).astimezone(rules.tz)
    text = t(
        lang,
        "confirm",
        service=service.name(lang),
        date=fmt_date(lang, moment),
        time=fmt_time(moment),
        price=fmt_price(service.price, settings.currency),
    )
    await edit(callback, text, kb.confirm(lang, service.id, callback_data.ts, moment.date()))
    await callback.answer()


async def confirm(
    callback: CallbackQuery,
    callback_data: kb.Confirm,
    session: AsyncSession,
    rules: Rules,
    client: Client,
    lang: str,
    settings: Settings,
    bot: Bot,
    state: FSMContext,
) -> None:
    await callback.answer()
    if not client.phone:
        await state.set_state(ContactStep.waiting)
        await state.update_data(svc=callback_data.svc, ts=callback_data.ts)
        await callback.message.answer(t(lang, "ask_contact"), reply_markup=kb.share_contact(lang))
        return
    await finish_booking(
        callback.message, session, rules, client, lang, settings, bot, callback_data.svc, callback_data.ts
    )


async def got_contact(
    message: Message,
    session: AsyncSession,
    rules: Rules,
    client: Client,
    lang: str,
    settings: Settings,
    bot: Bot,
    state: FSMContext,
) -> None:
    contact = message.contact
    if contact.user_id != message.from_user.id:
        await message.answer(t(lang, "wrong_contact"), reply_markup=kb.share_contact(lang))
        return
    client.phone = contact.phone_number
    client.name = " ".join(filter(None, [contact.first_name, contact.last_name])) or None
    data = await state.get_data()
    await state.clear()
    await finish_booking(message, session, rules, client, lang, settings, bot, data["svc"], data["ts"])


async def contact_expected(message: Message, lang: str) -> None:
    await message.answer(t(lang, "wrong_contact"), reply_markup=kb.share_contact(lang))


async def finish_booking(
    message: Message,
    session: AsyncSession,
    rules: Rules,
    client: Client,
    lang: str,
    settings: Settings,
    bot: Bot,
    service_id: int,
    ts: int,
) -> None:
    starts_at = kb.from_ts(ts)
    try:
        created, service = await booking.book(session, rules, client, service_id, starts_at, now())
    except SlotUnavailable:
        await session.commit()  # keep the contact if it was just shared
        await message.answer(t(lang, "slot_taken"), reply_markup=ReplyKeyboardRemove())
        try:
            days = await booking.available_days(session, rules, service_id, now())
        except SlotUnavailable:
            await message.answer(t(lang, "menu"), reply_markup=kb.menu(lang))
            return
        service = await repo.get_service(session, service_id)
        await message.answer(
            t(lang, "choose_day", service=service.name(lang)),
            reply_markup=kb.days(lang, service_id, days),
        )
        return
    await session.commit()

    local = created.starts_at.astimezone(rules.tz)
    await message.answer(
        t(lang, "booked", service=service.name(lang), date=fmt_date(lang, local), time=fmt_time(local)),
        reply_markup=ReplyKeyboardRemove(),
    )
    await notify_admin(
        bot,
        settings,
        f"New booking: {service.name('en')}, {fmt_date('en', local)} at {fmt_time(local)}\n"
        f"{client.name or 'no name'}, {client.phone}",
    )


async def delete_me(message: Message, lang: str) -> None:
    await message.answer(t(lang, "delete_confirm"), reply_markup=kb.delete(lang))


async def delete_confirmed(
    callback: CallbackQuery,
    callback_data: kb.Delete,
    session: AsyncSession,
    rules: Rules,
    client: Client,
    lang: str,
    settings: Settings,
    bot: Bot,
    state: FSMContext,
) -> None:
    await callback.answer()
    if not callback_data.confirm:
        await edit(callback, t(lang, "menu"), kb.menu(lang))
        return

    upcoming = await repo.upcoming_bookings(session, client.id, now())
    name = client.name or "A client"
    await repo.delete_client(session, client.id)
    await session.commit()
    await state.clear()
    await edit(callback, t(lang, "deleted"))

    if upcoming:
        when = ", ".join(
            f"{fmt_date('en', b.starts_at.astimezone(rules.tz))} {fmt_time(b.starts_at.astimezone(rules.tz))}"
            for b in upcoming
        )
        await notify_admin(bot, settings, f"{name} deleted their data. Canceled: {when}")


def build_router() -> Router:
    r = Router(name="client")
    r.message.register(start, CommandStart())
    r.callback_query.register(choose_language, kb.Lang.filter())
    r.callback_query.register(language_menu, kb.Menu.filter(F.action == "language"))
    r.callback_query.register(show_services, kb.Menu.filter(F.action == "book"))
    r.callback_query.register(choose_service, kb.Svc.filter())
    r.callback_query.register(choose_day, kb.Day.filter())
    r.callback_query.register(choose_time, kb.Slot.filter())
    r.callback_query.register(confirm, kb.Confirm.filter())
    r.message.register(got_contact, ContactStep.waiting, F.contact)
    r.message.register(contact_expected, ContactStep.waiting)
    r.message.register(delete_me, Command("delete_me"))
    r.callback_query.register(delete_confirmed, kb.Delete.filter())
    return r
