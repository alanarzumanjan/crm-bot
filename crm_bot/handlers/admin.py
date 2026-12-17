"""Master commands. Only the user with ADMIN_ID reaches these handlers;
everything else falls through to the client router."""

import logging
from collections.abc import Callable
from datetime import date, timedelta

from aiogram import Bot, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.filters.callback_data import CallbackData
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message, TelegramObject
from aiogram.utils.keyboard import InlineKeyboardBuilder
from sqlalchemy.ext.asyncio import AsyncSession

from crm_bot import admin_parse as parse, booking, clock, repo
from crm_bot.booking import BookingNotFound, Rules
from crm_bot.config import Settings
from crm_bot.i18n import fmt_date, fmt_price, fmt_time, t
from crm_bot.models import ACTIVE, CANCELED_BY_MASTER, Booking, Client, Service

log = logging.getLogger(__name__)

HELP = """Bookings
/today, /tomorrow, /week
/cancel 12  cancel booking #12

Working hours
/hours  show the week
/hours mon 10:00-19:00
/hours sun off

Days off
/off  list
/off 20.01  or  /off 20.01-22.01 vacation
/on 3  remove day off #3

Services
/services
/service_add 30 15 Haircut | Griezums | Стрижка
/service_price 1 20
/service_duration 1 45
/service_name 1 Haircut | Griezums | Стрижка
/service_hide 1, /service_show 1"""


class CancelAsk(CallbackData, prefix="acx"):
    id: int


class CancelDo(CallbackData, prefix="acd"):
    id: int
    yes: bool


def is_admin(event: TelegramObject, settings: Settings) -> bool:
    user = getattr(event, "from_user", None)
    return user is not None and user.id == settings.admin_id


def booking_line(b: Booking, c: Client, s: Service, tz) -> str:
    start, end = b.starts_at.astimezone(tz), b.ends_at.astimezone(tz)
    who = ", ".join(filter(None, [c.name or "no name", c.phone]))
    return f"#{b.id} {fmt_time(start)}-{fmt_time(end)} {s.name_en}, {who}"


async def day_view(session: AsyncSession, rules: Rules, day: date) -> tuple[str, InlineKeyboardMarkup | None]:
    start, end = rules.day_bounds(day)
    rows = await repo.bookings_between(session, start, end)
    header = fmt_date("en", day)
    if not rows:
        return f"{header}\nNo bookings.", None
    lines = [booking_line(b, c, s, rules.tz) for b, c, s in rows]
    kb = InlineKeyboardBuilder()
    for b, _, _ in rows:
        kb.button(text=f"Cancel #{b.id} {fmt_time(b.starts_at.astimezone(rules.tz))}", callback_data=CancelAsk(id=b.id))
    kb.adjust(2)
    return "\n".join([header, *lines]), kb.as_markup()


async def today(message: Message, session: AsyncSession, rules: Rules) -> None:
    text, markup = await day_view(session, rules, rules.today(clock.now()))
    await message.answer(text, reply_markup=markup)


async def tomorrow(message: Message, session: AsyncSession, rules: Rules) -> None:
    text, markup = await day_view(session, rules, rules.today(clock.now()) + timedelta(days=1))
    await message.answer(text, reply_markup=markup)


async def week(message: Message, session: AsyncSession, rules: Rules) -> None:
    first = rules.today(clock.now())
    start, _ = rules.day_bounds(first)
    _, end = rules.day_bounds(first + timedelta(days=6))
    rows = await repo.bookings_between(session, start, end)
    if not rows:
        await message.answer("No bookings in the next 7 days.")
        return
    blocks: dict[date, list[str]] = {}
    for b, c, s in rows:
        blocks.setdefault(b.starts_at.astimezone(rules.tz).date(), []).append(booking_line(b, c, s, rules.tz))
    text = "\n\n".join("\n".join([fmt_date("en", d), *lines]) for d, lines in blocks.items())
    await message.answer(text)


async def ask_cancel(target: Message, session: AsyncSession, rules: Rules, booking_id: int) -> None:
    found = await repo.get_booking(session, booking_id)
    if found is None or found[0].status != ACTIVE or found[0].starts_at <= clock.now():
        await target.answer(f"No upcoming booking #{booking_id}.")
        return
    kb = InlineKeyboardBuilder()
    kb.button(text="Cancel it", callback_data=CancelDo(id=booking_id, yes=True))
    kb.button(text="Keep", callback_data=CancelDo(id=booking_id, yes=False))
    await target.answer(f"Cancel this booking? The client will be told.\n{booking_line(*found, rules.tz)}",
                        reply_markup=kb.as_markup())


async def cancel_command(message: Message, command: CommandObject, session: AsyncSession, rules: Rules) -> None:
    try:
        booking_id = parse.parse_id(command.args or "")
    except ValueError:
        await message.answer("Usage: /cancel 12")
        return
    await ask_cancel(message, session, rules, booking_id)


async def cancel_button(callback: CallbackQuery, callback_data: CancelAsk, session: AsyncSession, rules: Rules) -> None:
    await callback.answer()
    await ask_cancel(callback.message, session, rules, callback_data.id)


async def cancel_confirmed(
    callback: CallbackQuery,
    callback_data: CancelDo,
    session: AsyncSession,
    rules: Rules,
    bot: Bot,
) -> None:
    await callback.answer()
    if not callback_data.yes:
        await callback.message.edit_text("Kept.")
        return
    try:
        b, c, s = await booking.cancel(session, callback_data.id, CANCELED_BY_MASTER, clock.now())
    except BookingNotFound:
        await callback.message.edit_text(f"No upcoming booking #{callback_data.id}.")
        return
    await session.commit()
    await callback.message.edit_text(f"Canceled.\n{booking_line(b, c, s, rules.tz)}")

    local = b.starts_at.astimezone(rules.tz)
    try:
        await bot.send_message(
            c.telegram_id,
            t(c.language, "canceled_by_master", service=s.name(c.language),
              date=fmt_date(c.language, local), time=fmt_time(local)),
        )
    except TelegramAPIError:
        log.exception("could not notify client")
        await callback.message.answer("Could not message the client, contact them directly.")


def hours_table(hours: dict) -> str:
    lines = []
    for wd, name in enumerate(parse.WEEKDAYS):
        if wd in hours:
            start, end = hours[wd]
            lines.append(f"{name.title()} {start:%H:%M}-{end:%H:%M}")
        else:
            lines.append(f"{name.title()} off")
    return "\n".join(lines)


async def hours(message: Message, command: CommandObject, session: AsyncSession) -> None:
    if command.args:
        try:
            day_text, _, value = command.args.strip().partition(" ")
            weekday = parse.parse_weekday(day_text)
            if value.strip().lower() == "off":
                await repo.close_weekday(session, weekday)
            else:
                start, end = parse.parse_time_range(value)
                await repo.set_working_hours(session, weekday, start, end)
        except ValueError as e:
            await message.answer(f"{e}\nUsage: /hours mon 10:00-19:00 or /hours sun off")
            return
        await session.flush()
    await message.answer(hours_table(await repo.working_hours(session)))


def day_off_line(d) -> str:
    span = f"{d.date_from:%d.%m.%Y}" if d.date_from == d.date_to else f"{d.date_from:%d.%m.%Y}-{d.date_to:%d.%m.%Y}"
    return f"#{d.id} {span}" + (f" {d.note}" if d.note else "")


async def days_off(message: Message, command: CommandObject, session: AsyncSession, rules: Rules) -> None:
    today_ = rules.today(clock.now())
    if not command.args:
        items = await repo.list_days_off(session, today_)
        await message.answer("\n".join(day_off_line(d) for d in items) if items else "No days off planned.")
        return
    try:
        args = parse.parse_day_off(command.args, today_)
    except ValueError as e:
        await message.answer(f"{e}\nUsage: /off 20.01 or /off 20.01-22.01 vacation")
        return
    added = await repo.add_day_off(session, args.date_from, args.date_to, args.note)
    reply = [f"Day off added: {day_off_line(added)}"]

    start, _ = rules.day_bounds(args.date_from)
    _, end = rules.day_bounds(args.date_to)
    clashes = await repo.bookings_between(session, start, end)
    if clashes:
        reply.append("\nThese bookings are still active, cancel them if needed:")
        reply += [f"{fmt_date('en', b.starts_at.astimezone(rules.tz))} {booking_line(b, c, s, rules.tz)}"
                  for b, c, s in clashes]
    await message.answer("\n".join(reply))


async def day_on(message: Message, command: CommandObject, session: AsyncSession) -> None:
    try:
        day_off_id = parse.parse_id(command.args or "")
    except ValueError:
        await message.answer("Usage: /on 3")
        return
    if await repo.delete_day_off(session, day_off_id):
        await message.answer(f"Day off #{day_off_id} removed.")
    else:
        await message.answer(f"No day off #{day_off_id}.")


def service_line(s: Service, currency: str) -> str:
    hidden = " (hidden)" if not s.active else ""
    return f"#{s.id} {s.name_en} / {s.name_lv} / {s.name_ru}, {s.duration_min} min, {fmt_price(s.price, currency)}{hidden}"


async def services(message: Message, session: AsyncSession, settings: Settings) -> None:
    items = await repo.all_services(session)
    text = "\n".join(service_line(s, settings.currency) for s in items) if items else "No services yet."
    await message.answer(text)


async def service_add(message: Message, command: CommandObject, session: AsyncSession, settings: Settings) -> None:
    try:
        new = parse.parse_new_service(command.args or "")
    except ValueError as e:
        await message.answer(f"{e}\nUsage: /service_add 30 15 Haircut | Griezums | Стрижка")
        return
    service = await repo.add_service(
        session, name_en=new.name_en, name_lv=new.name_lv, name_ru=new.name_ru,
        duration_min=new.duration_min, price=new.price,
    )
    await message.answer(f"Added: {service_line(service, settings.currency)}")


def service_update(usage: str, apply: Callable[[Service, str], None]):
    """Builds a handler for "/command <id> <value>"."""

    async def handler(message: Message, command: CommandObject, session: AsyncSession, settings: Settings) -> None:
        id_text, _, value = (command.args or "").strip().partition(" ")
        try:
            service_id = parse.parse_id(id_text)
            service = await repo.get_service(session, service_id)
            if service is None:
                await message.answer(f"No service #{service_id}.")
                return
            apply(service, value)
        except ValueError as e:
            await message.answer(f"{e}\nUsage: {usage}")
            return
        await session.flush()
        await message.answer(f"Updated: {service_line(service, settings.currency)}")

    return handler


def set_price(s: Service, v: str) -> None:
    s.price = parse.parse_price(v)


def set_duration(s: Service, v: str) -> None:
    s.duration_min = parse.parse_duration(v)


def set_names(s: Service, v: str) -> None:
    s.name_en, s.name_lv, s.name_ru = parse.parse_names(v)


def set_active(active: bool) -> Callable[[Service, str], None]:
    def apply(s: Service, _: str) -> None:
        s.active = active
    return apply


async def help_(message: Message) -> None:
    await message.answer(HELP)


def build_router() -> Router:
    r = Router(name="admin")
    r.message.filter(is_admin)
    r.callback_query.filter(is_admin)

    r.message.register(help_, CommandStart())
    r.message.register(help_, Command("help"))
    r.message.register(today, Command("today"))
    r.message.register(tomorrow, Command("tomorrow"))
    r.message.register(week, Command("week"))
    r.message.register(cancel_command, Command("cancel"))
    r.callback_query.register(cancel_button, CancelAsk.filter())
    r.callback_query.register(cancel_confirmed, CancelDo.filter())
    r.message.register(hours, Command("hours"))
    r.message.register(days_off, Command("off"))
    r.message.register(day_on, Command("on"))
    r.message.register(services, Command("services"))
    r.message.register(service_add, Command("service_add"))
    for name, usage, apply in [
        ("service_price", "/service_price 1 20", set_price),
        ("service_duration", "/service_duration 1 45", set_duration),
        ("service_name", "/service_name 1 Haircut | Griezums | Стрижка", set_names),
        ("service_hide", "/service_hide 1", set_active(False)),
        ("service_show", "/service_show 1", set_active(True)),
    ]:
        r.message.register(service_update(usage, apply), Command(name))
    return r
