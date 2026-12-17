"""Master side. /start opens a button menu; commands do the same for those who
prefer typing. Only users in ADMIN_IDS reach these handlers; everything else
falls through to the client router."""

import logging
from collections.abc import Callable
from datetime import date, datetime, timedelta

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.filters.callback_data import CallbackData
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message, TelegramObject
from aiogram.utils.keyboard import InlineKeyboardBuilder
from sqlalchemy.ext.asyncio import AsyncSession

from crm_bot import admin_parse as parse, booking, clock, repo
from crm_bot.booking import BookingNotFound, Rules, SlotUnavailable
from crm_bot.config import Settings
from crm_bot.i18n import fmt_date, fmt_price, fmt_time, t
from crm_bot.keyboards import day_key, from_ts, parse_day, to_ts
from crm_bot.models import ACTIVE, CANCELED_BY_MASTER, Block, Booking, Client, Service

log = logging.getLogger(__name__)

DAYS_AHEAD = 14

HELP = """Most things are in the menu: /start

Commands
/today, /tomorrow, /week
/add 18.12 14:00 1 Anna +37120000000  book by hand, service #1
/block 18.12 13:00-14:00 lunch  block time
/unblock 3  remove block #3
/cancel 12  cancel booking #12
/hours  show the week
/hours mon 10:00-19:00 break 13:00-14:00
/hours sun off
/off  days off, /off 20.01-22.01 vacation, /on 3  remove
/services
/service_add 30 15 Haircut | Griezums | Стрижка
/service_price 1 20, /service_duration 1 45
/service_name 1 Haircut | Griezums | Стрижка
/service_hide 1, /service_show 1"""


class AMenu(CallbackData, prefix="am"):
    action: str


class CancelAsk(CallbackData, prefix="acx"):
    id: int


class CancelDo(CallbackData, prefix="acd"):
    id: int
    yes: bool


class Unblock(CallbackData, prefix="aub"):
    id: int


class AddSvc(CallbackData, prefix="aas"):
    svc: int


class AddDay(CallbackData, prefix="aad"):
    svc: int
    day: str


class AddTime(CallbackData, prefix="aat"):
    svc: int
    ts: int


class BlkDay(CallbackData, prefix="abd"):
    day: str


class BlkStart(CallbackData, prefix="abs"):
    ts: int


class BlkDo(CallbackData, prefix="abx"):
    ts: int
    minutes: int  # 0 means until closing


class CloseDay(CallbackData, prefix="acl"):
    day: str


class CloseDo(CallbackData, prefix="acc"):
    day: str


class AddContact(StatesGroup):
    waiting = State()


def is_admin(event: TelegramObject, settings: Settings) -> bool:
    user = getattr(event, "from_user", None)
    return user is not None and user.id in settings.admins


# views


def menu_markup() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for action, label in [
        ("today", "Today"), ("tomorrow", "Tomorrow"), ("week", "Week"),
        ("add", "Add booking"), ("block", "Block time"), ("close", "Close a day"),
        ("hours", "Working hours"), ("offs", "Days off"), ("services", "Services"),
        ("help", "Commands"),
    ]:
        kb.button(text=label, callback_data=AMenu(action=action))
    kb.adjust(3, 3, 3, 1)
    return kb.as_markup()


def menu_button() -> InlineKeyboardButton:
    return InlineKeyboardButton(text="Menu", callback_data=AMenu(action="menu").pack())


def with_menu(kb: InlineKeyboardBuilder | None = None) -> InlineKeyboardMarkup:
    kb = kb or InlineKeyboardBuilder()
    kb.row(menu_button())
    return kb.as_markup()


async def show(target: Message | CallbackQuery, text: str, markup: InlineKeyboardMarkup | None = None) -> None:
    """Edits the message under a pressed button, or sends a new one for a command."""
    if isinstance(target, CallbackQuery):
        await target.answer()
        try:
            await target.message.edit_text(text, reply_markup=markup)
        except TelegramBadRequest as e:
            if "message is not modified" not in str(e):
                raise
    else:
        await target.answer(text, reply_markup=markup)


def booking_line(b: Booking, c: Client, s: Service, tz) -> str:
    start, end = b.starts_at.astimezone(tz), b.ends_at.astimezone(tz)
    who = ", ".join(filter(None, [c.name or "no name", c.phone]))
    by_hand = " (by hand)" if b.source == "master" else ""
    return f"#{b.id} {fmt_time(start)}-{fmt_time(end)} {s.name_en}, {who}{by_hand}"


def block_line(b: Block, tz) -> str:
    start, end = b.starts_at.astimezone(tz), b.ends_at.astimezone(tz)
    span = f"{fmt_time(start)}-{fmt_time(end)}"
    if start.date() != end.date():
        span = f"{fmt_date('en', start)} {fmt_time(start)} - {fmt_date('en', end)} {fmt_time(end)}"
    return f"Blocked #{b.id} {span}" + (f" {b.note}" if b.note else "")


async def day_lines(session: AsyncSession, rules: Rules, day: date):
    start, end = rules.day_bounds(day)
    bookings = await repo.bookings_between(session, start, end)
    blocks = await repo.blocks_between(session, start, end)
    items = [(b.starts_at, booking_line(b, c, s, rules.tz)) for b, c, s in bookings]
    items += [(b.starts_at, block_line(b, rules.tz)) for b in blocks]
    return [line for _, line in sorted(items)], bookings, blocks


async def day_view(session: AsyncSession, rules: Rules, day: date) -> tuple[str, InlineKeyboardMarkup]:
    lines, bookings, blocks = await day_lines(session, rules, day)
    kb = InlineKeyboardBuilder()
    for b, _, _ in bookings:
        kb.button(text=f"Cancel #{b.id} {fmt_time(b.starts_at.astimezone(rules.tz))}", callback_data=CancelAsk(id=b.id))
    for blk in blocks:
        kb.button(text=f"Unblock #{blk.id}", callback_data=Unblock(id=blk.id))
    kb.adjust(2)
    body = "\n".join(lines) if lines else "No bookings."
    return f"{fmt_date('en', day)}\n{body}", with_menu(kb)


async def week_view(session: AsyncSession, rules: Rules) -> str:
    first = rules.today(clock.now())
    blocks = []
    for i in range(7):
        day = first + timedelta(days=i)
        lines, _, _ = await day_lines(session, rules, day)
        if lines:
            blocks.append("\n".join([fmt_date("en", day), *lines]))
    return "\n\n".join(blocks) if blocks else "No bookings in the next 7 days."


def hours_table(rows) -> str:
    by_day = {r.weekday: r for r in rows}
    lines = []
    for wd, name in enumerate(parse.WEEKDAYS):
        r = by_day.get(wd)
        if r is None:
            lines.append(f"{name.title()} off")
            continue
        line = f"{name.title()} {r.start_time:%H:%M}-{r.end_time:%H:%M}"
        if r.break_start:
            line += f", break {r.break_start:%H:%M}-{r.break_end:%H:%M}"
        lines.append(line)
    return "\n".join(lines)


def day_off_line(d) -> str:
    span = f"{d.date_from:%d.%m.%Y}" if d.date_from == d.date_to else f"{d.date_from:%d.%m.%Y}-{d.date_to:%d.%m.%Y}"
    return f"#{d.id} {span}" + (f" {d.note}" if d.note else "")


def service_line(s: Service, currency: str) -> str:
    hidden = " (hidden)" if not s.active else ""
    return f"#{s.id} {s.name_en} / {s.name_lv} / {s.name_ru}, {s.duration_min} min, {fmt_price(s.price, currency)}{hidden}"


async def clashes_text(session: AsyncSession, rules: Rules, start: datetime, end: datetime) -> str:
    rows = await repo.bookings_between(session, start, end)
    rows = [r for r in rows if r[0].ends_at > start]
    if not rows:
        return ""
    lines = [f"{fmt_date('en', b.starts_at.astimezone(rules.tz))} {booking_line(b, c, s, rules.tz)}" for b, c, s in rows]
    return "\n\nThese bookings are still active, cancel them if needed:\n" + "\n".join(lines)


def days_keyboard(make: Callable[[date], CallbackData], first: date, count: int = DAYS_AHEAD) -> InlineKeyboardBuilder:
    kb = InlineKeyboardBuilder()
    for i in range(count):
        d = first + timedelta(days=i)
        kb.button(text=fmt_date("en", d), callback_data=make(d))
    kb.adjust(3)
    return kb


async def notify_client(bot: Bot, client: Client, text: str) -> bool:
    """False if the client has no Telegram or could not be reached."""
    if client.telegram_id is None:
        return False
    try:
        await bot.send_message(client.telegram_id, text)
        return True
    except TelegramAPIError:
        log.exception("could not notify client %s", client.id)
        return False


# menu and simple views


async def start(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer("Menu", reply_markup=menu_markup())


async def menu(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await show(callback, "Menu", menu_markup())


async def today(target: Message | CallbackQuery, session: AsyncSession, rules: Rules) -> None:
    await show(target, *await day_view(session, rules, rules.today(clock.now())))


async def tomorrow(target: Message | CallbackQuery, session: AsyncSession, rules: Rules) -> None:
    await show(target, *await day_view(session, rules, rules.today(clock.now()) + timedelta(days=1)))


async def week(target: Message | CallbackQuery, session: AsyncSession, rules: Rules) -> None:
    await show(target, await week_view(session, rules), with_menu())


async def help_(target: Message | CallbackQuery) -> None:
    await show(target, HELP, with_menu())


async def hours_view(target: Message | CallbackQuery, session: AsyncSession) -> None:
    text = hours_table(await repo.working_hours(session))
    await show(target, f"{text}\n\nChange: /hours mon 10:00-19:00 break 13:00-14:00", with_menu())


async def offs_view(target: Message | CallbackQuery, session: AsyncSession, rules: Rules) -> None:
    items = await repo.list_days_off(session, rules.today(clock.now()))
    text = "\n".join(day_off_line(d) for d in items) if items else "No days off planned."
    await show(target, f"{text}\n\nAdd: Close a day in the menu or /off 20.01-22.01\nRemove: /on 3", with_menu())


async def services_view(target: Message | CallbackQuery, session: AsyncSession, settings: Settings) -> None:
    items = await repo.all_services(session)
    text = "\n".join(service_line(s, settings.currency) for s in items) if items else "No services yet."
    await show(target, f"{text}\n\nAdd: /service_add 30 15 Haircut | Griezums | Стрижка", with_menu())


# cancel a booking


async def ask_cancel(target: Message | CallbackQuery, session: AsyncSession, rules: Rules, booking_id: int) -> None:
    found = await repo.get_booking(session, booking_id)
    if found is None or found[0].status != ACTIVE or found[0].starts_at <= clock.now():
        await show(target, f"No upcoming booking #{booking_id}.", with_menu())
        return
    kb = InlineKeyboardBuilder()
    kb.button(text="Cancel it", callback_data=CancelDo(id=booking_id, yes=True))
    kb.button(text="Keep", callback_data=CancelDo(id=booking_id, yes=False))
    told = "The client will be told." if found[1].telegram_id else "This client has no Telegram, call them."
    await show(target, f"Cancel this booking? {told}\n{booking_line(*found, rules.tz)}", kb.as_markup())


async def cancel_command(message: Message, command: CommandObject, session: AsyncSession, rules: Rules) -> None:
    try:
        booking_id = parse.parse_id(command.args or "")
    except ValueError:
        await message.answer("Usage: /cancel 12")
        return
    await ask_cancel(message, session, rules, booking_id)


async def cancel_button(callback: CallbackQuery, callback_data: CancelAsk, session: AsyncSession, rules: Rules) -> None:
    await ask_cancel(callback, session, rules, callback_data.id)


async def cancel_confirmed(
    callback: CallbackQuery, callback_data: CancelDo, session: AsyncSession, rules: Rules, bot: Bot
) -> None:
    if not callback_data.yes:
        await show(callback, "Kept.", with_menu())
        return
    try:
        b, c, s = await booking.cancel(session, callback_data.id, CANCELED_BY_MASTER, clock.now())
    except BookingNotFound:
        await show(callback, f"No upcoming booking #{callback_data.id}.", with_menu())
        return
    await session.commit()

    local = b.starts_at.astimezone(rules.tz)
    text = t(c.language, "canceled_by_master", service=s.name(c.language),
             date=fmt_date(c.language, local), time=fmt_time(local))
    reached = await notify_client(bot, c, text)
    note = "" if reached else "\nThe client was not messaged, contact them directly."
    await show(callback, f"Canceled.\n{booking_line(b, c, s, rules.tz)}{note}", with_menu())


# add a booking by hand


async def add_start(callback: CallbackQuery, session: AsyncSession, settings: Settings) -> None:
    items = await repo.active_services(session)
    if not items:
        await show(callback, "No services yet. Add one: /service_add 30 15 Haircut | Griezums | Стрижка", with_menu())
        return
    kb = InlineKeyboardBuilder()
    for s in items:
        kb.button(text=f"{s.name_en}, {s.duration_min} min", callback_data=AddSvc(svc=s.id))
    kb.adjust(1)
    await show(callback, "New booking. Choose a service.", with_menu(kb))


async def add_service(callback: CallbackQuery, callback_data: AddSvc, rules: Rules) -> None:
    kb = days_keyboard(lambda d: AddDay(svc=callback_data.svc, day=day_key(d)), rules.today(clock.now()))
    await show(callback, "Choose a day.", with_menu(kb))


async def add_day(callback: CallbackQuery, callback_data: AddDay, session: AsyncSession, rules: Rules) -> None:
    day = parse_day(callback_data.day)
    try:
        times = await booking.master_times(session, rules, callback_data.svc, day, clock.now())
    except SlotUnavailable:
        times = []
    if not times:
        await show(callback, f"{fmt_date('en', day)}: no free time. For a time outside working hours use "
                             f"/add {day:%d.%m} 19:30 {callback_data.svc} Name +371...",
                   with_menu(days_keyboard(lambda d: AddDay(svc=callback_data.svc, day=day_key(d)),
                                           rules.today(clock.now()))))
        return
    kb = InlineKeyboardBuilder()
    for moment in times:
        kb.button(text=fmt_time(moment), callback_data=AddTime(svc=callback_data.svc, ts=to_ts(moment)))
    kb.adjust(4)
    await show(callback, f"{fmt_date('en', day)}. Choose a time.", with_menu(kb))


async def add_time(callback: CallbackQuery, callback_data: AddTime, state: FSMContext, rules: Rules) -> None:
    await state.set_state(AddContact.waiting)
    await state.update_data(svc=callback_data.svc, ts=callback_data.ts)
    moment = from_ts(callback_data.ts).astimezone(rules.tz)
    kb = InlineKeyboardBuilder()
    kb.button(text="Skip, no name", callback_data=AMenu(action="add_skip"))
    await show(
        callback,
        f"{fmt_date('en', moment)} {fmt_time(moment)}.\n"
        "Send the client's name and phone, for example: Anna +37120000000",
        with_menu(kb),
    )


async def finish_add(
    target: Message | CallbackQuery, session: AsyncSession, rules: Rules, settings: Settings,
    state: FSMContext, name: str | None, phone: str | None,
) -> None:
    data = await state.get_data()
    await state.clear()
    if "svc" not in data:
        await show(target, "Start again from the menu.", with_menu())
        return
    try:
        b, c, s = await booking.master_book(session, rules, data["svc"], from_ts(data["ts"]), name, phone, clock.now())
    except SlotUnavailable:
        await show(target, "That time is no longer free. Choose another one.", with_menu())
        return
    await session.commit()
    local = b.starts_at.astimezone(rules.tz)
    await show(target, f"Booked {fmt_date('en', local)}\n{booking_line(b, c, s, rules.tz)}", with_menu())


async def add_contact(message: Message, session: AsyncSession, rules: Rules, settings: Settings, state: FSMContext) -> None:
    name, phone = parse.parse_contact(message.text or "")
    await finish_add(message, session, rules, settings, state, name, phone)


async def add_skip(callback: CallbackQuery, session: AsyncSession, rules: Rules, settings: Settings, state: FSMContext) -> None:
    await finish_add(callback, session, rules, settings, state, None, None)


async def add_command(message: Message, command: CommandObject, session: AsyncSession, rules: Rules) -> None:
    try:
        args = parse.parse_manual_booking(command.args or "", rules.today(clock.now()))
    except ValueError as e:
        await message.answer(f"{e}\nUsage: /add 18.12 14:00 1 Anna +37120000000")
        return
    starts_at = datetime.combine(args.day, args.start, tzinfo=rules.tz)
    try:
        b, c, s = await booking.master_book(session, rules, args.service_id, starts_at, args.name, args.phone, clock.now())
    except SlotUnavailable:
        await message.answer("That time overlaps another booking or blocked time, or the service does not exist.")
        return
    await session.commit()
    await message.answer(f"Booked {fmt_date('en', starts_at)}\n{booking_line(b, c, s, rules.tz)}", reply_markup=with_menu())


# block time


async def block_start(callback: CallbackQuery, rules: Rules) -> None:
    kb = days_keyboard(lambda d: BlkDay(day=day_key(d)), rules.today(clock.now()))
    await show(callback, "Block time. Choose a day.", with_menu(kb))


async def block_day(callback: CallbackQuery, callback_data: BlkDay, session: AsyncSession, rules: Rules) -> None:
    day = parse_day(callback_data.day)
    sched = await booking.schedule(session, rules, clock.now())
    interval = sched.working_interval(day)
    if interval is None:
        await show(callback, f"{fmt_date('en', day)} is already a day off.", with_menu())
        return
    opening, closing = interval
    now = clock.now()
    kb = InlineKeyboardBuilder()
    moment = opening
    while moment < closing:
        if moment + rules.step > now:
            kb.button(text=fmt_time(moment), callback_data=BlkStart(ts=to_ts(moment)))
        moment += rules.step
    kb.adjust(4)
    await show(callback, f"{fmt_date('en', day)}. From what time?", with_menu(kb))


async def block_from(callback: CallbackQuery, callback_data: BlkStart, rules: Rules) -> None:
    moment = from_ts(callback_data.ts).astimezone(rules.tz)
    kb = InlineKeyboardBuilder()
    for minutes, label in [(30, "30 min"), (60, "1 hour"), (120, "2 hours"), (0, "Until closing")]:
        kb.button(text=label, callback_data=BlkDo(ts=callback_data.ts, minutes=minutes))
    kb.adjust(2)
    await show(callback, f"{fmt_date('en', moment)} from {fmt_time(moment)}. For how long?", with_menu(kb))


async def block_do(callback: CallbackQuery, callback_data: BlkDo, session: AsyncSession, rules: Rules) -> None:
    start = from_ts(callback_data.ts)
    if callback_data.minutes:
        end = start + timedelta(minutes=callback_data.minutes)
    else:
        sched = await booking.schedule(session, rules, clock.now())
        interval = sched.working_interval(start.astimezone(rules.tz).date())
        end = interval[1] if interval and interval[1] > start else start + timedelta(hours=1)
    block = await repo.add_block(session, start, end, None)
    await session.commit()
    text = f"{block_line(block, rules.tz)}, {fmt_date('en', start.astimezone(rules.tz))}"
    await show(callback, text + await clashes_text(session, rules, start, end), with_menu())


async def block_command(message: Message, command: CommandObject, session: AsyncSession, rules: Rules) -> None:
    try:
        args = parse.parse_block(command.args or "", rules.today(clock.now()))
    except ValueError as e:
        await message.answer(f"{e}\nUsage: /block 18.12 13:00-14:00 lunch")
        return
    start = datetime.combine(args.day, args.start, tzinfo=rules.tz)
    end = datetime.combine(args.day, args.end, tzinfo=rules.tz)
    block = await repo.add_block(session, start, end, args.note)
    await session.commit()
    text = f"{block_line(block, rules.tz)}, {fmt_date('en', start)}"
    await message.answer(text + await clashes_text(session, rules, start, end), reply_markup=with_menu())


async def unblock(target: Message | CallbackQuery, session: AsyncSession, block_id: int) -> None:
    if await repo.delete_block(session, block_id):
        await show(target, f"Block #{block_id} removed.", with_menu())
    else:
        await show(target, f"No block #{block_id}.", with_menu())


async def unblock_command(message: Message, command: CommandObject, session: AsyncSession) -> None:
    try:
        block_id = parse.parse_id(command.args or "")
    except ValueError:
        await message.answer("Usage: /unblock 3")
        return
    await unblock(message, session, block_id)


async def unblock_button(callback: CallbackQuery, callback_data: Unblock, session: AsyncSession) -> None:
    await unblock(callback, session, callback_data.id)


# close a whole day


async def close_start(callback: CallbackQuery, rules: Rules) -> None:
    kb = days_keyboard(lambda d: CloseDay(day=day_key(d)), rules.today(clock.now()), 21)
    await show(callback, "Close which day? For several days use /off 20.01-22.01 vacation", with_menu(kb))


async def close_ask(callback: CallbackQuery, callback_data: CloseDay) -> None:
    day = parse_day(callback_data.day)
    kb = InlineKeyboardBuilder()
    kb.button(text=f"Close {fmt_date('en', day)}", callback_data=CloseDo(day=callback_data.day))
    await show(callback, f"Clients will not be able to book on {fmt_date('en', day)}.", with_menu(kb))


async def close_do(callback: CallbackQuery, callback_data: CloseDo, session: AsyncSession, rules: Rules) -> None:
    day = parse_day(callback_data.day)
    added = await repo.add_day_off(session, day, day, None)
    await session.commit()
    start, end = rules.day_bounds(day)
    await show(callback, f"Day off added: {day_off_line(added)}" + await clashes_text(session, rules, start, end), with_menu())


# command-only settings


async def hours(message: Message, command: CommandObject, session: AsyncSession) -> None:
    if command.args:
        try:
            args = parse.parse_hours(command.args)
        except ValueError as e:
            await message.answer(f"{e}\nUsage: /hours mon 10:00-19:00 break 13:00-14:00 or /hours sun off")
            return
        if args.hours is None:
            await repo.close_weekday(session, args.weekday)
        else:
            pause = args.pause or (None, None)
            await repo.set_working_hours(session, args.weekday, *args.hours, *pause)
        await session.flush()
    await hours_view(message, session)


async def days_off(message: Message, command: CommandObject, session: AsyncSession, rules: Rules) -> None:
    today_ = rules.today(clock.now())
    if not command.args:
        await offs_view(message, session, rules)
        return
    try:
        args = parse.parse_day_off(command.args, today_)
    except ValueError as e:
        await message.answer(f"{e}\nUsage: /off 20.01 or /off 20.01-22.01 vacation")
        return
    added = await repo.add_day_off(session, args.date_from, args.date_to, args.note)
    start, _ = rules.day_bounds(args.date_from)
    _, end = rules.day_bounds(args.date_to)
    await message.answer(f"Day off added: {day_off_line(added)}" + await clashes_text(session, rules, start, end),
                         reply_markup=with_menu())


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


def build_router() -> Router:
    r = Router(name="admin")
    r.message.filter(is_admin)
    r.callback_query.filter(is_admin)

    r.message.register(start, CommandStart())
    r.callback_query.register(menu, AMenu.filter(F.action == "menu"))
    for name, handler in [
        ("today", today), ("tomorrow", tomorrow), ("week", week), ("help", help_),
    ]:
        r.message.register(handler, Command(name))
        r.callback_query.register(handler, AMenu.filter(F.action == name))
    r.callback_query.register(hours_view, AMenu.filter(F.action == "hours"))
    r.callback_query.register(offs_view, AMenu.filter(F.action == "offs"))
    r.callback_query.register(services_view, AMenu.filter(F.action == "services"))

    r.message.register(cancel_command, Command("cancel"))
    r.callback_query.register(cancel_button, CancelAsk.filter())
    r.callback_query.register(cancel_confirmed, CancelDo.filter())

    r.callback_query.register(add_start, AMenu.filter(F.action == "add"))
    r.callback_query.register(add_service, AddSvc.filter())
    r.callback_query.register(add_day, AddDay.filter())
    r.callback_query.register(add_time, AddTime.filter())
    r.callback_query.register(add_skip, AMenu.filter(F.action == "add_skip"))
    r.message.register(add_contact, AddContact.waiting, F.text, ~F.text.startswith("/"))
    r.message.register(add_command, Command("add"))

    r.callback_query.register(block_start, AMenu.filter(F.action == "block"))
    r.callback_query.register(block_day, BlkDay.filter())
    r.callback_query.register(block_from, BlkStart.filter())
    r.callback_query.register(block_do, BlkDo.filter())
    r.message.register(block_command, Command("block"))
    r.message.register(unblock_command, Command("unblock"))
    r.callback_query.register(unblock_button, Unblock.filter())

    r.callback_query.register(close_start, AMenu.filter(F.action == "close"))
    r.callback_query.register(close_ask, CloseDay.filter())
    r.callback_query.register(close_do, CloseDo.filter())

    r.message.register(hours, Command("hours"))
    r.message.register(days_off, Command("off"))
    r.message.register(day_on, Command("on"))
    r.message.register(services_view, Command("services"))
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
