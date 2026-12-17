"""Client side: language, booking flow, data deletion."""

import logging
from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message, ReplyKeyboardRemove
from sqlalchemy.ext.asyncio import AsyncSession

from crm_bot import booking, clock, keyboards as kb, repo
from crm_bot.booking import BookingNotFound, Rules, SlotUnavailable, TooLate, TooManyBookings
from crm_bot.config import Settings
from crm_bot.i18n import TEXTS, fmt_date, fmt_price, fmt_time, t, with_address
from crm_bot.models import LANGUAGES, Booking, Client, Service

log = logging.getLogger(__name__)


class ContactStep(StatesGroup):
    waiting = State()


async def edit(callback: CallbackQuery, text: str, markup: InlineKeyboardMarkup | None = None) -> None:
    try:
        await callback.message.edit_text(text, reply_markup=markup)
    except TelegramBadRequest as e:
        if "message is not modified" not in str(e):
            raise


async def notify_admin(bot: Bot, settings: Settings, text: str) -> None:
    """Sends to every master; one failing does not stop the others."""
    for admin_id in sorted(settings.admins):
        try:
            await bot.send_message(admin_id, text)
        except TelegramAPIError:
            log.exception("could not notify admin %s", admin_id)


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
    callback: CallbackQuery, session: AsyncSession, rules: Rules, client: Client, lang: str, settings: Settings
) -> None:
    try:
        await booking.check_limit(session, rules, client.id, clock.now())
    except TooManyBookings:
        await edit(callback, t(lang, "too_many", count=rules.max_active), kb.menu(lang))
        await callback.answer()
        return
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
        days = await booking.available_days(session, rules, service_id, clock.now())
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
        slots = await booking.available_times(session, rules, callback_data.svc, day, clock.now())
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
        created, service = await booking.book(session, rules, client, service_id, starts_at, clock.now())
    except TooManyBookings:
        await session.commit()  # keep the contact if it was just shared
        await message.answer(t(lang, "too_many", count=rules.max_active), reply_markup=ReplyKeyboardRemove())
        await message.answer(t(lang, "menu"), reply_markup=kb.menu(lang))
        return
    except SlotUnavailable:
        await session.commit()  # keep the contact if it was just shared
        await message.answer(t(lang, "slot_taken"), reply_markup=ReplyKeyboardRemove())
        try:
            days = await booking.available_days(session, rules, service_id, clock.now())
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
        with_address(
            t(lang, "booked", service=service.name(lang), date=fmt_date(lang, local), time=fmt_time(local)),
            settings.business_address,
        ),
        reply_markup=ReplyKeyboardRemove(),
    )
    await notify_admin(
        bot,
        settings,
        f"New booking: {service.name('en')}, {fmt_date('en', local)} at {fmt_time(local)}\n"
        f"{client.name or 'no name'}, {client.phone}",
    )


async def privacy(message: Message, lang: str, settings: Settings) -> None:
    owner = ", ".join(x for x in [settings.business_name, settings.business_phone] if x)
    await message.answer(t(lang, "privacy_full", business=owner or t(lang, "privacy_owner")))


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

    upcoming = await repo.upcoming_bookings(session, client.id, clock.now())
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



async def main_menu(callback: CallbackQuery, lang: str) -> None:
    await edit(callback, t(lang, "menu"), kb.menu(lang))
    await callback.answer()


def when(lang: str, b: Booking, rules: Rules) -> dict:
    local = b.starts_at.astimezone(rules.tz)
    return {"date": fmt_date(lang, local), "time": fmt_time(local)}


def notice_hours(rules: Rules) -> str:
    return f"{rules.notice.total_seconds() / 3600:g}"


def client_line(c: Client) -> str:
    return ", ".join(filter(None, [c.name or "no name", c.phone]))


async def my_bookings(
    callback: CallbackQuery, session: AsyncSession, rules: Rules, client: Client, lang: str
) -> None:
    await callback.answer()
    items = await repo.upcoming_bookings(session, client.id, clock.now())
    if not items:
        await edit(callback, t(lang, "no_bookings"), kb.menu(lang))
        return
    labels = []
    for b in items:
        service = await repo.get_service(session, b.service_id)
        labels.append((b.id, t(lang, "booking_button", service=service.name(lang), **when(lang, b, rules))))
    await edit(callback, t(lang, "my_bookings"), kb.my_bookings(lang, labels))


async def own_booking(
    callback: CallbackQuery, session: AsyncSession, client: Client, lang: str, booking_id: int,
    check_notice: Rules | None = None,
) -> tuple[Booking, Client, Service] | None:
    """The client's active booking, or None after telling them why not."""
    try:
        found = await booking.client_booking(session, client.id, booking_id, clock.now())
    except BookingNotFound:
        await edit(callback, t(lang, "booking_gone"), kb.menu(lang))
        return None
    if check_notice and found[0].starts_at - clock.now() < check_notice.notice:
        await edit(callback, t(lang, "too_late", hours=notice_hours(check_notice)), kb.menu(lang))
        return None
    return found


async def booking_details(
    callback: CallbackQuery, callback_data: kb.Mine, session: AsyncSession, rules: Rules,
    client: Client, lang: str, settings: Settings,
) -> None:
    await callback.answer()
    found = await own_booking(callback, session, client, lang, callback_data.id)
    if found:
        b, _, service = found
        text = t(lang, "booking_details", service=service.name(lang),
                 price=fmt_price(service.price, settings.currency), **when(lang, b, rules))
        await edit(callback, text, kb.booking_actions(lang, b.id))


async def cancel_ask(
    callback: CallbackQuery, callback_data: kb.CancelAsk, session: AsyncSession, rules: Rules,
    client: Client, lang: str,
) -> None:
    await callback.answer()
    found = await own_booking(callback, session, client, lang, callback_data.id, rules)
    if found:
        b, _, service = found
        text = t(lang, "cancel_confirm", service=service.name(lang), **when(lang, b, rules))
        await edit(callback, text, kb.cancel_booking(lang, b.id))


async def cancel_do(
    callback: CallbackQuery, callback_data: kb.CancelDo, session: AsyncSession, rules: Rules,
    client: Client, lang: str, settings: Settings, bot: Bot,
) -> None:
    await callback.answer()
    try:
        b, c, service = await booking.client_cancel(session, rules, client.id, callback_data.id, clock.now())
    except BookingNotFound:
        await edit(callback, t(lang, "booking_gone"), kb.menu(lang))
        return
    except TooLate:
        await edit(callback, t(lang, "too_late", hours=notice_hours(rules)), kb.menu(lang))
        return
    await session.commit()
    await edit(callback, f"{t(lang, 'canceled')}\n\n{t(lang, 'menu')}", kb.menu(lang))
    en = when("en", b, rules)
    await notify_admin(
        bot, settings,
        f"Canceled by client: {service.name_en}, {en['date']} at {en['time']}\n{client_line(c)}",
    )


async def move(
    callback: CallbackQuery, callback_data: kb.Move, session: AsyncSession, rules: Rules,
    client: Client, lang: str, prefix: str = "",
) -> None:
    await callback.answer()
    found = await own_booking(callback, session, client, lang, callback_data.id, rules)
    if not found:
        return
    b, _, service = found
    try:
        days = await booking.available_days(session, rules, service.id, clock.now(), exclude_id=b.id)
    except SlotUnavailable:
        days = []
    text = t(lang, "choose_day", service=service.name(lang)) if days else t(lang, "no_days", days=rules.horizon_days)
    await edit(callback, prefix + text, kb.move_days(lang, b.id, days))


async def move_day(
    callback: CallbackQuery, callback_data: kb.MoveDay, session: AsyncSession, rules: Rules,
    client: Client, lang: str,
) -> None:
    found = await own_booking(callback, session, client, lang, callback_data.id, rules)
    if not found:
        await callback.answer()
        return
    b, _, service = found
    day = kb.parse_day(callback_data.day)
    try:
        slots = await booking.available_times(session, rules, service.id, day, clock.now(), exclude_id=b.id)
    except SlotUnavailable:
        slots = []
    if not slots:
        await move(callback, kb.Move(id=b.id), session, rules, client, lang, t(lang, "slot_taken") + "\n\n")
        return
    await callback.answer()
    text = t(lang, "choose_time", service=service.name(lang), date=fmt_date(lang, day))
    await edit(callback, text, kb.move_times(lang, b.id, slots))


async def move_slot(
    callback: CallbackQuery, callback_data: kb.MoveSlot, session: AsyncSession, rules: Rules,
    client: Client, lang: str,
) -> None:
    await callback.answer()
    found = await own_booking(callback, session, client, lang, callback_data.id, rules)
    if not found:
        return
    b, _, service = found
    old = when(lang, b, rules)
    new_local = kb.from_ts(callback_data.ts).astimezone(rules.tz)
    text = t(lang, "move_confirm", service=service.name(lang), old_date=old["date"], old_time=old["time"],
             date=fmt_date(lang, new_local), time=fmt_time(new_local))
    await edit(callback, text, kb.move_confirm(lang, b.id, callback_data.ts, new_local.date()))


async def move_do(
    callback: CallbackQuery, callback_data: kb.MoveDo, session: AsyncSession, rules: Rules,
    client: Client, lang: str, settings: Settings, bot: Bot,
) -> None:
    try:
        old, new, service = await booking.reschedule(
            session, rules, client, callback_data.id, kb.from_ts(callback_data.ts), clock.now()
        )
    except SlotUnavailable:
        await move(callback, kb.Move(id=callback_data.id), session, rules, client, lang,
                   t(lang, "slot_taken") + "\n\n")
        return
    except BookingNotFound:
        await callback.answer()
        await edit(callback, t(lang, "booking_gone"), kb.menu(lang))
        return
    except TooLate:
        await callback.answer()
        await edit(callback, t(lang, "too_late", hours=notice_hours(rules)), kb.menu(lang))
        return
    await session.commit()
    await callback.answer()
    moved = t(lang, "moved", service=service.name(lang), **when(lang, new, rules))
    await edit(callback, with_address(moved, settings.business_address), kb.menu(lang))
    was, now_ = when("en", old, rules), when("en", new, rules)
    await notify_admin(
        bot, settings,
        f"Moved by client: {service.name_en}, from {was['date']} {was['time']} "
        f"to {now_['date']} {now_['time']}\n{client_line(client)}",
    )


async def contacts(callback: CallbackQuery, session: AsyncSession, lang: str, settings: Settings) -> None:
    lines = [x for x in [settings.business_name, settings.business_address,
                         settings.business_map_url, settings.business_phone] if x]
    rows = {r.weekday: r for r in await repo.working_hours(session)}
    weekdays = TEXTS.get(lang, TEXTS["en"])["weekdays"]
    hours = []
    for wd, name in enumerate(weekdays):
        r = rows.get(wd)
        hours.append(f"{name} {r.start_time:%H:%M}-{r.end_time:%H:%M}" if r else f"{name} {t(lang, 'closed')}")
    text = "\n".join(lines + ["", t(lang, "contacts_hours"), *hours]).strip()
    await edit(callback, text, kb.menu(lang))
    await callback.answer()

def build_router() -> Router:
    r = Router(name="client")
    r.message.register(start, CommandStart())
    # commands work at any step, so they come before the contact step catches all text
    r.message.register(privacy, Command("privacy"))
    r.message.register(delete_me, Command("delete_me"))
    r.callback_query.register(choose_language, kb.Lang.filter())
    r.callback_query.register(language_menu, kb.Menu.filter(F.action == "language"))
    r.callback_query.register(show_services, kb.Menu.filter(F.action == "book"))
    r.callback_query.register(main_menu, kb.Menu.filter(F.action == "start"))
    r.callback_query.register(my_bookings, kb.Menu.filter(F.action == "mine"))
    r.callback_query.register(contacts, kb.Menu.filter(F.action == "contacts"))
    r.callback_query.register(booking_details, kb.Mine.filter())
    r.callback_query.register(cancel_ask, kb.CancelAsk.filter())
    r.callback_query.register(cancel_do, kb.CancelDo.filter())
    r.callback_query.register(move, kb.Move.filter())
    r.callback_query.register(move_day, kb.MoveDay.filter())
    r.callback_query.register(move_slot, kb.MoveSlot.filter())
    r.callback_query.register(move_do, kb.MoveDo.filter())
    r.callback_query.register(choose_service, kb.Svc.filter())
    r.callback_query.register(choose_day, kb.Day.filter())
    r.callback_query.register(choose_time, kb.Slot.filter())
    r.callback_query.register(confirm, kb.Confirm.filter())
    r.message.register(got_contact, ContactStep.waiting, F.contact)
    r.message.register(contact_expected, ContactStep.waiting)
    r.callback_query.register(delete_confirmed, kb.Delete.filter())
    return r
