from __future__ import annotations

import logging
from datetime import datetime, timedelta

from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
    Update,
)
from telegram.ext import (
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    ConversationHandler,
    MessageHandler,
    filters,
)

from yoga_bot.config import config
from yoga_bot.database import crud
from yoga_bot.database.crud import (
    SINGLE_CLASS_TIMEOUT_H,
    SUBSCRIPTION_TIMEOUT_H,
    get_active_subscription_plans,
    get_subscription_plan_by_id,
    refund_subscription_classes,
    use_subscription_classes,
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Reply-keyboard button labels
# ---------------------------------------------------------------------------

BTN_BOOK = "📝 Записаться"
BTN_SCHEDULE = "📅 Расписание"
BTN_SUBSCRIPTION = "🎫 Абонемент"
BTN_MYBOOKINGS = "📋 Мои записи"

MAIN_KEYBOARD = ReplyKeyboardMarkup(
    [
        [KeyboardButton(BTN_BOOK), KeyboardButton(BTN_SCHEDULE)],
        [KeyboardButton(BTN_SUBSCRIPTION), KeyboardButton(BTN_MYBOOKINGS)],
    ],
    resize_keyboard=True,
)

# ---------------------------------------------------------------------------
# ConversationHandler states for /book
# ---------------------------------------------------------------------------

(
    BOOK_LOCATION,
    BOOK_DATE,
    BOOK_SESSION,
    BOOK_QUANTITY,
    BOOK_PAYMENT_PLAN,
    BOOK_PAYMENT_CONFIRM,
) = range(6)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

DAYS_RU = {
    0: "Пн",
    1: "Вт",
    2: "Ср",
    3: "Чт",
    4: "Пт",
    5: "Сб",
    6: "Вс",
}

MONTHS_RU = {
    1: "января",
    2: "февраля",
    3: "марта",
    4: "апреля",
    5: "мая",
    6: "июня",
    7: "июля",
    8: "августа",
    9: "сентября",
    10: "октября",
    11: "ноября",
    12: "декабря",
}


def _md(text: str) -> str:
    """Escape Markdown v1 special characters in user-supplied strings."""
    for ch in ("_", "*", "`", "["):
        text = text.replace(ch, f"\\{ch}")
    return text


def fmt_dt(dt: datetime) -> str:
    day = DAYS_RU[dt.weekday()]
    month = MONTHS_RU[dt.month]
    return f"{day}, {dt.day} {month} {dt.strftime('%H:%M')}"


def fmt_date(dt: datetime) -> str:
    day = DAYS_RU[dt.weekday()]
    month = MONTHS_RU[dt.month]
    return f"{day}, {dt.day} {month}"


async def _ensure_registered(update: Update) -> int | None:
    """Register user if not yet. Returns internal user ID or None on error."""
    tg_user = update.effective_user
    if tg_user is None:
        return None
    user = await crud.get_or_create_user(
        tg_id=tg_user.id,
        username=tg_user.username,
        full_name=tg_user.full_name,
    )
    return user.id


# ---------------------------------------------------------------------------
# /start
# ---------------------------------------------------------------------------


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user_id = await _ensure_registered(update)
    if user_id is None or update.message is None:
        return

    tg_user = update.effective_user
    name = tg_user.first_name if tg_user else "друг"
    is_admin = tg_user is not None and tg_user.id in config.admin_ids

    if is_admin:
        from yoga_bot.handlers.admin import (
            ADMIN_KEYBOARD,  # avoid circular import at module level
        )

        text = (
            f"Привет, {name}! 🧘 (режим администратора)\n\n"
            "Панель пользователя:\n"
            "/book, /schedule, /subscription, /mybookings\n\n"
            "Панель администратора:\n"
            "/admin — показать кнопки управления\n"
        )
        await update.message.reply_text(text, reply_markup=ADMIN_KEYBOARD)
    else:
        text = (
            f"Привет, {name}! 🧘\n\n"
            "Я бот йога-студии. Используйте кнопки внизу или команды:\n\n"
            "/book — записаться на тренировку\n"
            "/schedule — расписание на 7 дней\n"
            "/subscription — мой абонемент\n"
            "/mybookings — мои записи\n"
        )
        await update.message.reply_text(text, reply_markup=MAIN_KEYBOARD)


# ---------------------------------------------------------------------------
# /subscription
# ---------------------------------------------------------------------------


async def cmd_subscription(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.message
    if msg is None:
        return
    tg_user = update.effective_user
    if tg_user is None:
        return

    user = await crud.get_user_by_tg_id(tg_user.id)
    if user is None:
        await msg.reply_text("Вы ещё не зарегистрированы. Напишите /start")
        return

    sub = await crud.get_active_subscription(user.id)
    buy_kb = InlineKeyboardMarkup(
        [[InlineKeyboardButton("🛒 Купить абонемент", callback_data="sub_buy_classes")]]
    )

    if sub is None:
        await msg.reply_text(
            "У вас нет активного абонемента.",
            reply_markup=buy_kb,
        )
        return

    exp = (
        f"до {sub.expires_at.strftime('%d.%m.%Y')}"
        if sub.expires_at
        else "без ограничения срока"
    )
    await msg.reply_text(
        f"Ваш абонемент:\n\n"
        f"Осталось занятий: *{sub.remaining}* из {sub.total_classes}\n"
        f"Действует {exp}",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup(
            [[InlineKeyboardButton("📌 Добавить занятия", callback_data="sub_buy_classes")]]
        ),
    )


# ---------------------------------------------------------------------------
# /schedule
# ---------------------------------------------------------------------------


async def cmd_schedule(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.message
    if msg is None:
        return

    await _ensure_registered(update)

    locations = await crud.get_all_locations()
    if not locations:
        await msg.reply_text("Локации ещё не добавлены. Следите за обновлениями!")
        return

    keyboard: list[list[InlineKeyboardButton]] = [
        [InlineKeyboardButton(loc.name, callback_data=f"sched_loc:{loc.id}")]
        for loc in locations
    ]
    await msg.reply_text(
        "Выберите локацию для просмотра расписания:",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


async def schedule_location_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    query = update.callback_query
    if query is None:
        return
    await query.answer()

    loc_id = int((query.data or "").replace("sched_loc:", ""))
    loc = await crud.get_location_by_id(loc_id)
    loc_name = loc.name if loc else "?"
    loc_addr = f"\n📍 {loc.address}" if loc and loc.address else ""

    now = datetime.now()
    end = now + timedelta(days=7)
    all_sessions = await crud.get_sessions_in_range(now, end)
    sessions = [ts for ts in all_sessions if ts.location_id == loc_id]

    header_period = "7 дней"
    if not sessions:
        # No sessions in 7 days — try to find any future sessions
        sessions = await crud.get_upcoming_sessions_for_location(loc_id, after=now, limit=5)
        if not sessions:
            await query.edit_message_text(
                f"Тренировок в «{loc_name}» пока нет.\nСледите за обновлениями!"
            )
            return
        header_period = "ближайшие"

    keyboard: list[list[InlineKeyboardButton]] = []
    lines: list[str] = [f"📅 {loc_name}{loc_addr}\nРасписание ({header_period}):\n"]

    for i, ts in enumerate(sessions, start=1):
        booked = await crud.count_bookings_for_session(ts.id)
        trainer_info = f" • {ts.trainer}" if ts.trainer else ""
        desc = f"\n   {ts.description}" if ts.description else ""
        spots_left = ts.max_participants - booked
        spots_info = f"Мест: {spots_left}/{ts.max_participants}"

        lines.append(
            f"{i}. {fmt_dt(ts.dt)}{trainer_info}\n"
            f"   {spots_info}{desc}"
        )

        if spots_left > 0:
            keyboard.append(
                [
                    InlineKeyboardButton(
                        f"Записаться — {fmt_date(ts.dt)} {ts.dt.strftime('%H:%M')}",
                        callback_data=f"quick_book:{ts.id}",
                    )
                ]
            )

    # Button to switch to another location
    locations = await crud.get_all_locations()
    other_locs = [loc for loc in locations if loc.id != loc_id]
    if other_locs:
        keyboard.append(
            [InlineKeyboardButton("◀️ Выбрать другую локацию", callback_data="sched_back")]
        )

    await query.edit_message_text(
        "\n\n".join(lines),
        reply_markup=InlineKeyboardMarkup(keyboard) if keyboard else None,
    )


async def schedule_back_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    """Return to location selection from schedule view."""
    query = update.callback_query
    if query is None:
        return
    await query.answer()

    locations = await crud.get_all_locations()
    keyboard: list[list[InlineKeyboardButton]] = [
        [InlineKeyboardButton(loc.name, callback_data=f"sched_loc:{loc.id}")]
        for loc in locations
    ]
    await query.edit_message_text(
        "Выберите локацию для просмотра расписания:",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


# ---------------------------------------------------------------------------
# /mybookings
# ---------------------------------------------------------------------------


async def cmd_mybookings(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.message
    if msg is None:
        return
    tg_user = update.effective_user
    if tg_user is None:
        return

    user = await crud.get_user_by_tg_id(tg_user.id)
    if user is None:
        await msg.reply_text("Вы ещё не зарегистрированы. Напишите /start")
        return

    bookings = await crud.get_user_bookings(user.id)
    now = datetime.now()
    upcoming = [b for b in bookings if b.session.dt > now]

    if not upcoming:
        await msg.reply_text("У вас нет предстоящих записей.")
        return

    keyboard: list[list[InlineKeyboardButton]] = []
    lines: list[str] = ["Ваши записи:\n"]
    for b in upcoming:
        ts = b.session
        loc_addr = f", {ts.location.address}" if ts.location.address else ""
        qty = b.quantity
        qty_word = "место" if qty == 1 else "места" if qty < 5 else "мест"
        qty_str = f" × {qty} {qty_word}" if qty > 1 else ""
        lines.append(f"• {fmt_dt(ts.dt)}{qty_str} — {ts.location.name}{loc_addr}")
        keyboard.append(
            [
                InlineKeyboardButton(
                    f"Отменить {fmt_date(ts.dt)} — {ts.location.name}",
                    callback_data=f"cancel_booking:{ts.id}",
                )
            ]
        )

    await msg.reply_text(
        "\n".join(lines),
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


# ---------------------------------------------------------------------------
# /book — ConversationHandler: location → date → session
# ---------------------------------------------------------------------------


async def cmd_book(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Entry point: show available locations."""
    msg = update.message
    if msg is None:
        return ConversationHandler.END

    await _ensure_registered(update)

    locations = await crud.get_all_locations()
    if not locations:
        await msg.reply_text(
            "Локации ещё не добавлены. Обратитесь к администратору."
        )
        return ConversationHandler.END

    # Filter to locations that have upcoming sessions
    now = datetime.now()
    end = now + timedelta(days=14)
    sessions = await crud.get_sessions_in_range(now, end)
    loc_ids_with_sessions = {ts.location_id for ts in sessions}

    available = [loc for loc in locations if loc.id in loc_ids_with_sessions]
    if not available:
        await msg.reply_text(
            "Ближайших тренировок нет. Попробуйте позже или используйте /schedule"
        )
        return ConversationHandler.END

    keyboard: list[list[InlineKeyboardButton]] = [
        [InlineKeyboardButton(loc.name, callback_data=f"book_loc:{loc.id}")]
        for loc in available
    ]
    keyboard.append([InlineKeyboardButton("Отмена", callback_data="book_cancel")])

    await msg.reply_text(
        "Выберите место проведения тренировки:",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )
    return BOOK_LOCATION


async def book_choose_location(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    """BOOK_LOCATION state: user picked a location, show available dates."""
    query = update.callback_query
    if query is None:
        return ConversationHandler.END
    await query.answer()

    if query.data == "book_cancel":
        await query.edit_message_text("Запись отменена.")
        return ConversationHandler.END

    loc_id = int((query.data or "").replace("book_loc:", ""))

    if context.user_data is None:
        return ConversationHandler.END
    context.user_data["book_loc_id"] = loc_id

    loc = await crud.get_location_by_id(loc_id)
    loc_name = loc.name if loc else "?"

    now = datetime.now()
    end = now + timedelta(days=14)
    all_sessions = await crud.get_sessions_in_range(now, end)
    sessions_in_loc = [ts for ts in all_sessions if ts.location_id == loc_id]

    if not sessions_in_loc:
        await query.edit_message_text(
            f"На ближайшие 2 недели тренировок в «{loc_name}» нет."
        )
        return ConversationHandler.END

    dates_seen: dict[str, datetime] = {}
    for ts in sessions_in_loc:
        date_key = ts.dt.strftime("%Y-%m-%d")
        if date_key not in dates_seen:
            dates_seen[date_key] = ts.dt

    keyboard: list[list[InlineKeyboardButton]] = [
        [InlineKeyboardButton(fmt_date(dt), callback_data=f"book_date:{date_key}")]
        for date_key, dt in dates_seen.items()
    ]
    keyboard.append([InlineKeyboardButton("Назад", callback_data="book_back_to_loc")])
    keyboard.append([InlineKeyboardButton("Отмена", callback_data="book_cancel")])

    await query.edit_message_text(
        f"Локация: *{_md(loc_name)}*\n\nВыберите дату тренировки:",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )
    return BOOK_DATE


async def book_choose_date(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """BOOK_DATE state: user picked a date, show sessions for location+date."""
    query = update.callback_query
    if query is None:
        return ConversationHandler.END
    await query.answer()

    if query.data == "book_cancel":
        await query.edit_message_text("Запись отменена.")
        return ConversationHandler.END

    if query.data == "book_back_to_loc":
        # Re-show location list
        locations = await crud.get_all_locations()
        now = datetime.now()
        end = now + timedelta(days=14)
        sessions = await crud.get_sessions_in_range(now, end)
        loc_ids_with_sessions = {ts.location_id for ts in sessions}
        available = [loc for loc in locations if loc.id in loc_ids_with_sessions]

        keyboard: list[list[InlineKeyboardButton]] = [
            [InlineKeyboardButton(loc.name, callback_data=f"book_loc:{loc.id}")]
            for loc in available
        ]
        keyboard.append([InlineKeyboardButton("Отмена", callback_data="book_cancel")])
        await query.edit_message_text(
            "Выберите место проведения тренировки:",
            reply_markup=InlineKeyboardMarkup(keyboard),
        )
        return BOOK_LOCATION

    date_str = (query.data or "").replace("book_date:", "")
    date_dt = datetime.strptime(date_str, "%Y-%m-%d")
    day_start = date_dt.replace(hour=0, minute=0, second=0, microsecond=0)
    day_end = day_start + timedelta(days=1)

    loc_id: int = (context.user_data or {}).get("book_loc_id", 0)
    loc = await crud.get_location_by_id(loc_id)
    loc_name = loc.name if loc else "?"

    all_day_sessions = await crud.get_sessions_in_range(day_start, day_end)
    sessions = [ts for ts in all_day_sessions if ts.location_id == loc_id]

    if not sessions:
        await query.edit_message_text(
            f"На {fmt_date(date_dt)} в «{loc_name}» тренировок нет. "
            "Попробуйте /book снова."
        )
        return ConversationHandler.END

    inline_keyboard: list[list[InlineKeyboardButton]] = []
    lines: list[str] = [
        f"Локация: *{_md(loc_name)}*\nДата: {fmt_date(date_dt)}\n"
    ]
    for ts in sessions:
        booked = await crud.count_bookings_for_session(ts.id)
        spots_left = ts.max_participants - booked
        trainer_info = f" • {_md(ts.trainer)}" if ts.trainer else ""
        lines.append(
            f"• {ts.dt.strftime('%H:%M')}{trainer_info}\n"
            f"  Свободных мест: {spots_left}/{ts.max_participants}"
        )
        if spots_left > 0:
            inline_keyboard.append(
                [
                    InlineKeyboardButton(
                        f"{ts.dt.strftime('%H:%M')} — {spots_left} мест",
                        callback_data=f"book_session:{ts.id}",
                    )
                ]
            )

    inline_keyboard.append(
        [InlineKeyboardButton("Назад", callback_data="book_back_to_loc")]
    )
    inline_keyboard.append(
        [InlineKeyboardButton("Отмена", callback_data="book_cancel")]
    )

    await query.edit_message_text(
        "\n".join(lines),
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup(inline_keyboard),
    )
    return BOOK_SESSION


async def book_choose_session(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    """BOOK_SESSION state: user picked a session, create booking."""
    query = update.callback_query
    if query is None:
        return ConversationHandler.END
    await query.answer()

    if query.data == "book_cancel":
        await query.edit_message_text("Запись отменена.")
        return ConversationHandler.END

    if query.data == "book_back_to_loc":
        # Re-show location list (same as in book_choose_date)
        locations = await crud.get_all_locations()
        now = datetime.now()
        end = now + timedelta(days=14)
        sessions = await crud.get_sessions_in_range(now, end)
        loc_ids_with_sessions = {ts.location_id for ts in sessions}
        available = [loc for loc in locations if loc.id in loc_ids_with_sessions]

        keyboard: list[list[InlineKeyboardButton]] = [
            [InlineKeyboardButton(loc.name, callback_data=f"book_loc:{loc.id}")]
            for loc in available
        ]
        keyboard.append([InlineKeyboardButton("Отмена", callback_data="book_cancel")])
        await query.edit_message_text(
            "Выберите место проведения тренировки:",
            reply_markup=InlineKeyboardMarkup(keyboard),
        )
        return BOOK_LOCATION

    session_id = int((query.data or "").replace("book_session:", ""))
    tg_user = update.effective_user
    if tg_user is None:
        return ConversationHandler.END

    user = await crud.get_user_by_tg_id(tg_user.id)
    if user is None:
        await query.edit_message_text("Ошибка: пользователь не найден. Напишите /start")
        return ConversationHandler.END

    sub = await crud.get_active_subscription(user.id)
    if sub is None:
        # No subscription — offer payment plans
        plans = await get_active_subscription_plans()
        if not plans:
            await query.edit_message_text(
                "У вас нет активного абонемента.\n"
                "Обратитесь к администратору для его оформления."
            )
            return ConversationHandler.END

        context.user_data["pending_session_id"] = session_id
        ts = await crud.get_session_by_id(session_id)
        ts_line = f"\n\n📅 {fmt_dt(ts.dt)} — {ts.location.name}" if ts else ""

        keyboard: list[list[InlineKeyboardButton]] = [
            [
                InlineKeyboardButton(
                    f"{p.name} — {p.price} руб."
                    + (f" ({p.class_count} занятий)" if p.class_count > 1 else ""),
                    callback_data=f"book_plan:{p.id}",
                )
            ]
            for p in plans
        ]
        keyboard.append([InlineKeyboardButton("Отмена", callback_data="book_cancel")])

        await query.edit_message_text(
            f"У вас нет активного абонемента.{ts_line}\n\n"
            "Выберите тариф для оплаты:",
            reply_markup=InlineKeyboardMarkup(keyboard),
        )
        return BOOK_PAYMENT_PLAN

    # Has subscription — ask how many spots to book
    context.user_data["pending_session_id"] = session_id
    ts = await crud.get_session_by_id(session_id)
    booked = await crud.count_bookings_for_session(session_id)
    free_spots = (ts.max_participants - booked) if ts else 0
    max_qty = min(free_spots, sub.remaining, 10)

    if max_qty <= 0:
        await query.edit_message_text("К сожалению, свободных мест нет.")
        return ConversationHandler.END

    ts_line = f"\n📅 {fmt_dt(ts.dt)} — {ts.location.name}" if ts else ""
    keyboard: list[list[InlineKeyboardButton]] = [
        [
            InlineKeyboardButton(
                f"{n} {'место' if n == 1 else 'места' if n < 5 else 'мест'}",
                callback_data=f"bk_qty:{n}",
            )
            for n in range(1, min(max_qty + 1, 6))
        ]
    ]
    if max_qty >= 6:
        keyboard.append(
            [
                InlineKeyboardButton(str(n), callback_data=f"bk_qty:{n}")
                for n in range(6, max_qty + 1)
            ]
        )
    keyboard.append([InlineKeyboardButton("Отмена", callback_data="book_cancel")])

    await query.edit_message_text(
        f"Сколько мест забронировать?{ts_line}\n"
        f"(Доступно: {free_spots}, в абонементе: {sub.remaining})",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )
    return BOOK_QUANTITY


async def book_choose_quantity(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    """BOOK_QUANTITY state: user selected number of spots."""
    query = update.callback_query
    if query is None or context.user_data is None:
        return ConversationHandler.END
    await query.answer()

    if query.data == "book_cancel":
        await query.edit_message_text("Запись отменена.")
        return ConversationHandler.END

    qty = int((query.data or "").replace("bk_qty:", ""))
    session_id: int = context.user_data.get("pending_session_id", 0)

    tg_user = update.effective_user
    if tg_user is None:
        return ConversationHandler.END
    user = await crud.get_user_by_tg_id(tg_user.id)
    if user is None:
        await query.edit_message_text("Ошибка: пользователь не найден.")
        return ConversationHandler.END

    deducted = await use_subscription_classes(user.id, qty)
    if not deducted:
        await query.edit_message_text(
            "Не хватает занятий в абонементе. Обратитесь к администратору."
        )
        return ConversationHandler.END

    booking = await crud.create_booking(user.id, session_id, quantity=qty)
    if booking is None:
        await refund_subscription_classes(user.id, qty)
        await query.edit_message_text(
            "Не удалось забронировать места — возможно, они уже заняты."
        )
        return ConversationHandler.END

    ts = await crud.get_session_by_id(session_id)
    sub_updated = await crud.get_active_subscription(user.id)
    remaining = sub_updated.remaining if sub_updated else 0

    loc_line = ""
    time_line = ""
    if ts:
        loc_addr = f", {ts.location.address}" if ts.location.address else ""
        loc_line = f"\n📍 {ts.location.name}{loc_addr}"
        time_line = f"\n🕐 {fmt_dt(ts.dt)}"

    spots_word = "место" if qty == 1 else "места" if qty < 5 else "мест"
    await query.edit_message_text(
        f"Вы записаны ({qty} {spots_word})!{time_line}{loc_line}\n\n"
        f"Остаток по абонементу: {remaining} занятий."
    )
    return ConversationHandler.END


# ---------------------------------------------------------------------------
# BOOK_PAYMENT_PLAN: user selects a tariff plan
# ---------------------------------------------------------------------------


async def book_choose_payment_plan(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    query = update.callback_query
    if query is None or context.user_data is None:
        return ConversationHandler.END
    await query.answer()

    if query.data == "book_cancel":
        await query.edit_message_text("Запись отменена.")
        return ConversationHandler.END

    plan_id = int((query.data or "").replace("book_plan:", ""))
    plan = await get_subscription_plan_by_id(plan_id)
    if plan is None:
        await query.edit_message_text("Тариф не найден.")
        return ConversationHandler.END

    context.user_data["pending_plan_id"] = plan_id

    session_id: int | None = context.user_data.get("pending_session_id")
    ts = await crud.get_session_by_id(session_id) if session_id else None
    ts_line = f"\n\n📅 {fmt_dt(ts.dt)} — {ts.location.name}" if ts else ""
    timeout_h = SINGLE_CLASS_TIMEOUT_H if plan.class_count == 1 else SUBSCRIPTION_TIMEOUT_H
    desc_line = f"\n_{_md(plan.description)}_" if plan.description else ""

    await query.edit_message_text(
        f"Вы выбрали: *{_md(plan.name)}*{desc_line}\n"
        f"Занятий: {plan.class_count}\n"
        f"Стоимость: {plan.price} руб."
        f"{ts_line}\n\n"
        "Переведите оплату по реквизитам и нажмите кнопку «Я оплатил».\n"
        f"Администратор подтвердит в течение {timeout_h} ч.",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("✅ Я оплатил", callback_data="book_paid")],
                [InlineKeyboardButton("◀️ Назад к тарифам", callback_data="book_pay_back")],
                [InlineKeyboardButton("❌ Отмена", callback_data="book_cancel")],
            ]
        ),
    )
    return BOOK_PAYMENT_CONFIRM


# ---------------------------------------------------------------------------
# BOOK_PAYMENT_CONFIRM: user pressed "Я оплатил"
# ---------------------------------------------------------------------------


async def book_confirm_payment(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    query = update.callback_query
    if query is None or context.user_data is None:
        return ConversationHandler.END
    await query.answer()

    if query.data == "book_cancel":
        await query.edit_message_text("Запись отменена.")
        return ConversationHandler.END

    if query.data == "book_pay_back":
        # Go back to plan selection
        session_id: int | None = context.user_data.get("pending_session_id")
        ts = await crud.get_session_by_id(session_id) if session_id else None
        ts_line = f"\n\n📅 {fmt_dt(ts.dt)} — {ts.location.name}" if ts else ""
        plans = await get_active_subscription_plans()
        keyboard: list[list[InlineKeyboardButton]] = [
            [
                InlineKeyboardButton(
                    f"{p.name} — {p.price} руб."
                    + (f" ({p.class_count} занятий)" if p.class_count > 1 else ""),
                    callback_data=f"book_plan:{p.id}",
                )
            ]
            for p in plans
        ]
        keyboard.append([InlineKeyboardButton("Отмена", callback_data="book_cancel")])
        await query.edit_message_text(
            f"Выберите тариф для оплаты:{ts_line}",
            reply_markup=InlineKeyboardMarkup(keyboard),
        )
        return BOOK_PAYMENT_PLAN

    # "book_paid" — create payment request only; booking created on admin confirmation
    tg_user = update.effective_user
    if tg_user is None:
        return ConversationHandler.END

    user = await crud.get_user_by_tg_id(tg_user.id)
    if user is None:
        await query.edit_message_text("Ошибка: пользователь не найден.")
        return ConversationHandler.END

    plan_id: int = context.user_data.get("pending_plan_id", 0)
    session_id_ctx: int | None = context.user_data.get("pending_session_id")

    pay_req = await crud.create_payment_request(
        user_id=user.id,
        plan_id=plan_id,
        session_id=session_id_ctx,
        booking_id=None,
    )

    # Notify all admins
    plan = await get_subscription_plan_by_id(plan_id)
    ts = await crud.get_session_by_id(session_id_ctx) if session_id_ctx else None

    uname = f" (@{user.username})" if user.username else ""
    ts_info = (
        f"\nТренировка: {fmt_dt(ts.dt)} — {ts.location.name}"
        if ts else ""
    )
    timeout_h = (
        SINGLE_CLASS_TIMEOUT_H
        if (plan and plan.class_count == 1)
        else SUBSCRIPTION_TIMEOUT_H
    )
    plan_name = plan.name if plan else "?"
    plan_price = plan.price if plan else 0
    plan_count = plan.class_count if plan else 1

    admin_text = (
        f"💳 Запрос на оплату\n\n"
        f"Пользователь: {user.full_name}{uname}\n"
        f"Тариф: {plan_name} ({plan_count} занятий)\n"
        f"Сумма: {plan_price} руб."
        f"{ts_info}\n\n"
        f"Подтвердите оплату в течение {timeout_h} ч."
    )
    admin_kb = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    "✅ Подтвердить", callback_data=f"pay_ok:{pay_req.id}"
                ),
                InlineKeyboardButton(
                    "❌ Отклонить", callback_data=f"pay_no:{pay_req.id}"
                ),
            ]
        ]
    )

    from yoga_bot.config import config as bot_config  # avoid top-level circular

    for admin_id in bot_config.admin_ids:
        try:
            msg = await query.get_bot().send_message(
                admin_id, admin_text, reply_markup=admin_kb
            )
            await crud.set_payment_request_admin_message(
                pay_req.id, admin_id, msg.message_id
            )
            break  # store only first admin's message
        except Exception:
            pass

    ts_confirm = f"\n📅 {fmt_dt(ts.dt)} — {ts.location.name}" if ts else ""
    await query.edit_message_text(
        f"✅ Заявка отправлена администратору!{ts_confirm}\n\n"
        "Ожидайте подтверждения — вы получите уведомление."
    )
    return ConversationHandler.END


# ---------------------------------------------------------------------------
# Quick book from /schedule inline button
# ---------------------------------------------------------------------------


async def quick_book_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    query = update.callback_query
    if query is None:
        return
    await query.answer()

    session_id = int((query.data or "").replace("quick_book:", ""))
    tg_user = update.effective_user
    if tg_user is None:
        return

    user = await crud.get_user_by_tg_id(tg_user.id)
    if user is None:
        await query.answer("Сначала напишите /start", show_alert=True)
        return

    sub = await crud.get_active_subscription(user.id)
    if sub is None:
        # No subscription — show payment plan selection in place of the schedule message
        plans = await get_active_subscription_plans()
        if not plans:
            await query.answer(
                "У вас нет активного абонемента. Обратитесь к администратору.",
                show_alert=True,
            )
            return

        if context.user_data is not None:
            context.user_data["qb_session_id"] = session_id

        ts = await crud.get_session_by_id(session_id)
        ts_line = f"\n📅 {fmt_dt(ts.dt)} — {ts.location.name}" if ts else ""

        keyboard: list[list[InlineKeyboardButton]] = [
            [
                InlineKeyboardButton(
                    f"{p.name} — {p.price} руб."
                    + (f" ({p.class_count} занятий)" if p.class_count > 1 else ""),
                    callback_data=f"qb_plan:{p.id}",
                )
            ]
            for p in plans
        ]
        keyboard.append([InlineKeyboardButton("❌ Отмена", callback_data="qb_cancel")])

        await query.edit_message_text(
            f"У вас нет активного абонемента.{ts_line}\n\n"
            "Выберите тариф для оплаты:",
            reply_markup=InlineKeyboardMarkup(keyboard),
        )
        return

    # Has subscription — ask how many spots
    ts = await crud.get_session_by_id(session_id)
    booked = await crud.count_bookings_for_session(session_id)
    free_spots = (ts.max_participants - booked) if ts else 0
    max_qty = min(free_spots, sub.remaining, 10)

    if max_qty <= 0:
        await query.answer("К сожалению, свободных мест нет.", show_alert=True)
        return

    if context.user_data is not None:
        context.user_data["qb_session_id"] = session_id

    ts_line = f"\n📅 {fmt_dt(ts.dt)} — {ts.location.name}" if ts else ""
    keyboard: list[list[InlineKeyboardButton]] = [
        [
            InlineKeyboardButton(
                f"{n} {'место' if n == 1 else 'места' if n < 5 else 'мест'}",
                callback_data=f"qb_qty:{n}",
            )
            for n in range(1, min(max_qty + 1, 6))
        ]
    ]
    if max_qty >= 6:
        keyboard.append(
            [InlineKeyboardButton(str(n), callback_data=f"qb_qty:{n}") for n in range(6, max_qty + 1)]
        )
    keyboard.append([InlineKeyboardButton("❌ Отмена", callback_data="qb_cancel")])

    await query.edit_message_text(
        f"Сколько мест забронировать?{ts_line}\n"
        f"(Доступно: {free_spots}, в абонементе: {sub.remaining})",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


# ---------------------------------------------------------------------------
# Quick-book payment flow (standalone, outside ConversationHandler)
# qb_plan: → qb_paid / qb_cancel
# ---------------------------------------------------------------------------


async def qb_plan_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    """User selected a payment plan from the schedule 'quick book' flow."""
    query = update.callback_query
    if query is None or context.user_data is None:
        return
    await query.answer()

    plan_id = int((query.data or "").replace("qb_plan:", ""))
    plan = await get_subscription_plan_by_id(plan_id)
    if plan is None:
        await query.edit_message_text("Тариф не найден.")
        return

    context.user_data["qb_plan_id"] = plan_id
    session_id: int | None = context.user_data.get("qb_session_id")
    ts = await crud.get_session_by_id(session_id) if session_id else None
    ts_line = f"\n📅 {fmt_dt(ts.dt)} — {ts.location.name}" if ts else ""
    timeout_h = SINGLE_CLASS_TIMEOUT_H if plan.class_count == 1 else SUBSCRIPTION_TIMEOUT_H
    desc_line = f"\n{plan.description}" if plan.description else ""

    await query.edit_message_text(
        f"Вы выбрали: {plan.name}{desc_line}\n"
        f"Занятий: {plan.class_count}\n"
        f"Стоимость: {plan.price} руб."
        f"{ts_line}\n\n"
        "Переведите оплату по реквизитам и нажмите кнопку «Я оплатил».\n"
        f"Администратор подтвердит в течение {timeout_h} ч.",
        reply_markup=InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("✅ Я оплатил", callback_data="qb_paid")],
                [InlineKeyboardButton("◀️ Назад к тарифам", callback_data=f"qb_back:{session_id or 0}")],
                [InlineKeyboardButton("❌ Отмена", callback_data="qb_cancel")],
            ]
        ),
    )


async def qb_qty_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    """User selected number of spots in quick-book flow (has subscription)."""
    query = update.callback_query
    if query is None or context.user_data is None:
        return
    await query.answer()

    qty = int((query.data or "").replace("qb_qty:", ""))
    session_id: int | None = context.user_data.get("qb_session_id")
    if not session_id:
        await query.edit_message_text("Ошибка: тренировка не найдена.")
        return

    tg_user = update.effective_user
    if tg_user is None:
        return
    user = await crud.get_user_by_tg_id(tg_user.id)
    if user is None:
        await query.edit_message_text("Ошибка: пользователь не найден.")
        return

    deducted = await use_subscription_classes(user.id, qty)
    if not deducted:
        await query.edit_message_text(
            "Не хватает занятий в абонементе."
        )
        return

    booking = await crud.create_booking(user.id, session_id, quantity=qty)
    if booking is None:
        await refund_subscription_classes(user.id, qty)
        await query.edit_message_text(
            "Не удалось забронировать места — возможно, они заняты."
        )
        return

    ts = await crud.get_session_by_id(session_id)
    sub_updated = await crud.get_active_subscription(user.id)
    remaining = sub_updated.remaining if sub_updated else 0

    loc_line = ""
    time_line = ""
    if ts:
        loc_addr = f", {ts.location.address}" if ts.location.address else ""
        loc_line = f"\n📍 {ts.location.name}{loc_addr}"
        time_line = f"\n🕐 {fmt_dt(ts.dt)}"

    spots_word = "место" if qty == 1 else "места" if qty < 5 else "мест"
    await query.edit_message_text(
        f"Вы записаны ({qty} {spots_word})!{time_line}{loc_line}\n\n"
        f"Остаток по абонементу: {remaining} занятий."
    )


async def qb_paid_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    """User pressed 'I paid' in the quick-book payment flow."""
    query = update.callback_query
    if query is None or context.user_data is None:
        return
    await query.answer()

    tg_user = update.effective_user
    if tg_user is None:
        return
    user = await crud.get_user_by_tg_id(tg_user.id)
    if user is None:
        await query.edit_message_text("Ошибка: пользователь не найден. Напишите /start")
        return

    plan_id: int = context.user_data.get("qb_plan_id", 0)
    session_id: int | None = context.user_data.get("qb_session_id")

    # Booking is created only after admin confirms payment
    pay_req = await crud.create_payment_request(
        user_id=user.id,
        plan_id=plan_id,
        session_id=session_id,
        booking_id=None,
    )

    plan = await get_subscription_plan_by_id(plan_id)
    ts = await crud.get_session_by_id(session_id) if session_id else None

    uname = f" (@{user.username})" if user.username else ""
    ts_info = (
        f"\nТренировка: {fmt_dt(ts.dt)} — {ts.location.name}" if ts else ""
    )
    timeout_h = (
        SINGLE_CLASS_TIMEOUT_H if (plan and plan.class_count == 1) else SUBSCRIPTION_TIMEOUT_H
    )
    plan_name = plan.name if plan else "?"
    plan_price = plan.price if plan else 0
    plan_count = plan.class_count if plan else 1

    from yoga_bot.config import config as bot_config

    admin_text = (
        f"💳 Запрос на оплату\n\n"
        f"Пользователь: {user.full_name}{uname}\n"
        f"Тариф: {plan_name} ({plan_count} занятий)\n"
        f"Сумма: {plan_price} руб."
        f"{ts_info}\n\n"
        f"Подтвердите оплату в течение {timeout_h} ч."
    )
    admin_kb = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("✅ Подтвердить", callback_data=f"pay_ok:{pay_req.id}"),
                InlineKeyboardButton("❌ Отклонить", callback_data=f"pay_no:{pay_req.id}"),
            ]
        ]
    )
    for admin_id in bot_config.admin_ids:
        try:
            msg = await query.get_bot().send_message(admin_id, admin_text, reply_markup=admin_kb)
            await crud.set_payment_request_admin_message(pay_req.id, admin_id, msg.message_id)
            break
        except Exception:
            pass

    ts_confirm = f"\n📅 {fmt_dt(ts.dt)} — {ts.location.name}" if ts else ""
    await query.edit_message_text(
        f"✅ Заявка отправлена администратору!{ts_confirm}\n\n"
        "Ожидайте подтверждения — вы получите уведомление."
    )


async def qb_back_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    """Return to plan selection in the quick-book payment flow."""
    query = update.callback_query
    if query is None or context.user_data is None:
        return
    await query.answer()

    session_id_str = (query.data or "").replace("qb_back:", "")
    session_id: int | None = int(session_id_str) if session_id_str != "0" else None
    if session_id:
        context.user_data["qb_session_id"] = session_id

    ts = await crud.get_session_by_id(session_id) if session_id else None
    ts_line = f"\n📅 {fmt_dt(ts.dt)} — {ts.location.name}" if ts else ""

    plans = await get_active_subscription_plans()
    keyboard: list[list[InlineKeyboardButton]] = [
        [
            InlineKeyboardButton(
                f"{p.name} — {p.price} руб."
                + (f" ({p.class_count} занятий)" if p.class_count > 1 else ""),
                callback_data=f"qb_plan:{p.id}",
            )
        ]
        for p in plans
    ]
    keyboard.append([InlineKeyboardButton("❌ Отмена", callback_data="qb_cancel")])
    await query.edit_message_text(
        f"У вас нет активного абонемента.{ts_line}\n\nВыберите тариф для оплаты:",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


async def qb_cancel_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    query = update.callback_query
    if query is None:
        return
    await query.answer()
    await query.edit_message_text("Запись отменена.")


# ---------------------------------------------------------------------------
# Cancel booking from /mybookings inline button
# ---------------------------------------------------------------------------


async def cancel_booking_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    """First step: show quantity selection if booking has >1 spots."""
    query = update.callback_query
    if query is None:
        return
    await query.answer()

    session_id = int((query.data or "").replace("cancel_booking:", ""))
    tg_user = update.effective_user
    if tg_user is None:
        return

    user = await crud.get_user_by_tg_id(tg_user.id)
    if user is None:
        return

    booking = await crud.get_user_booking_for_session(user.id, session_id)
    if booking is None:
        await query.edit_message_text("Запись не найдена или уже отменена.")
        return

    ts = booking.session
    ts_info = fmt_dt(ts.dt) if ts else "тренировка"

    if booking.quantity == 1:
        # Single spot — cancel immediately
        await _do_cancel(query, user.id, session_id, qty=1, ts_info=ts_info)
        return

    # Multiple spots — ask how many to cancel
    spots_word = "места" if booking.quantity < 5 else "мест"
    keyboard: list[list[InlineKeyboardButton]] = [
        [
            InlineKeyboardButton(
                f"{n} {'место' if n == 1 else 'места' if n < 5 else 'мест'}",
                callback_data=f"cancel_qty:{session_id}:{n}",
            )
            for n in range(1, min(booking.quantity + 1, 6))
        ]
    ]
    if booking.quantity >= 6:
        keyboard.append(
            [
                InlineKeyboardButton(str(n), callback_data=f"cancel_qty:{session_id}:{n}")
                for n in range(6, booking.quantity + 1)
            ]
        )
    keyboard.append(
        [
            InlineKeyboardButton(
                f"Отменить все {booking.quantity} {spots_word}",
                callback_data=f"cancel_qty:{session_id}:{booking.quantity}",
            )
        ]
    )
    keyboard.append([InlineKeyboardButton("◀️ Назад", callback_data="back_to_bookings")])

    await query.edit_message_text(
        f"Тренировка: {ts_info}\nЗабронировано: {booking.quantity} {spots_word}\n\n"
        "Сколько мест отменить?",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


async def cancel_qty_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    """Second step: confirm cancellation of selected quantity."""
    query = update.callback_query
    if query is None:
        return
    await query.answer()

    parts = (query.data or "").replace("cancel_qty:", "").split(":")
    session_id, qty = int(parts[0]), int(parts[1])

    tg_user = update.effective_user
    if tg_user is None:
        return
    user = await crud.get_user_by_tg_id(tg_user.id)
    if user is None:
        return

    ts = await crud.get_session_by_id(session_id)
    ts_info = fmt_dt(ts.dt) if ts else "тренировка"
    await _do_cancel(query, user.id, session_id, qty=qty, ts_info=ts_info)


async def _do_cancel(
    query: object,
    user_id: int,
    session_id: int,
    qty: int,
    ts_info: str,
) -> None:
    """Perform the actual cancellation and edit the message."""
    from telegram import CallbackQuery

    if not isinstance(query, CallbackQuery):
        return

    refunded = await crud.cancel_booking(user_id, session_id, quantity=qty)
    if refunded:
        await refund_subscription_classes(user_id, refunded)
        spots_word = "занятие" if refunded == 1 else "занятия" if refunded < 5 else "занятий"
        await query.edit_message_text(
            f"Запись на {ts_info} частично отменена.\n"
            f"Отменено мест: {refunded}\n"
            f"{refunded} {spots_word} возвращено на абонемент."
            if refunded < qty
            else
            f"Запись на {ts_info} отменена.\n"
            f"{refunded} {spots_word} возвращено на абонемент."
        )
    else:
        await query.edit_message_text("Запись не найдена или уже отменена.")


async def back_to_bookings_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    """Return to /mybookings list."""
    query = update.callback_query
    if query is None:
        return
    await query.answer()

    tg_user = update.effective_user
    if tg_user is None:
        return
    user = await crud.get_user_by_tg_id(tg_user.id)
    if user is None:
        return

    bookings = await crud.get_user_bookings(user.id)
    now = datetime.now()
    upcoming = [b for b in bookings if b.session.dt > now]

    if not upcoming:
        await query.edit_message_text("У вас нет предстоящих записей.")
        return

    keyboard: list[list[InlineKeyboardButton]] = []
    lines: list[str] = ["Ваши записи:\n"]
    for b in upcoming:
        ts = b.session
        loc_addr = f", {ts.location.address}" if ts.location.address else ""
        qty = b.quantity
        qty_word = "место" if qty == 1 else "места" if qty < 5 else "мест"
        qty_str = f" × {qty} {qty_word}" if qty > 1 else ""
        lines.append(f"• {fmt_dt(ts.dt)}{qty_str} — {ts.location.name}{loc_addr}")
        keyboard.append(
            [
                InlineKeyboardButton(
                    f"Отменить {fmt_date(ts.dt)} — {ts.location.name}",
                    callback_data=f"cancel_booking:{ts.id}",
                )
            ]
        )

    await query.edit_message_text(
        "\n".join(lines),
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


# ---------------------------------------------------------------------------
# Subscription page — buy / top-up classes button
# ---------------------------------------------------------------------------


async def sub_buy_classes_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    """User pressed 'Купить абонемент' or 'Добавить занятия' from /subscription."""
    query = update.callback_query
    if query is None:
        return
    await query.answer()

    # No session involved — pure subscription purchase
    if context.user_data is not None:
        context.user_data["qb_session_id"] = None

    plans = await get_active_subscription_plans()
    if not plans:
        await query.edit_message_text(
            "Тарифы ещё не добавлены. Обратитесь к администратору."
        )
        return

    keyboard: list[list[InlineKeyboardButton]] = [
        [
            InlineKeyboardButton(
                f"{p.name} — {p.price} руб."
                + (f" ({p.class_count} занятий)" if p.class_count > 1 else ""),
                callback_data=f"qb_plan:{p.id}",
            )
        ]
        for p in plans
    ]
    keyboard.append([InlineKeyboardButton("❌ Отмена", callback_data="qb_cancel")])
    await query.edit_message_text(
        "Выберите тариф для добавления занятий:",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


# ---------------------------------------------------------------------------
# Build handlers list
# ---------------------------------------------------------------------------


def get_user_handlers() -> list:
    book_entry = [
        CommandHandler("book", cmd_book),
        MessageHandler(filters.Text([BTN_BOOK]), cmd_book),
    ]

    book_conv = ConversationHandler(
        entry_points=book_entry,
        states={
            BOOK_LOCATION: [
                CallbackQueryHandler(
                    book_choose_location,
                    pattern=r"^(book_loc:|book_cancel)",
                )
            ],
            BOOK_DATE: [
                CallbackQueryHandler(
                    book_choose_date,
                    pattern=r"^(book_date:|book_back_to_loc|book_cancel)",
                )
            ],
            BOOK_SESSION: [
                CallbackQueryHandler(
                    book_choose_session,
                    pattern=r"^(book_session:|book_back_to_loc|book_cancel)",
                )
            ],
            BOOK_QUANTITY: [
                CallbackQueryHandler(
                    book_choose_quantity,
                    pattern=r"^(bk_qty:|book_cancel)",
                )
            ],
            BOOK_PAYMENT_PLAN: [
                CallbackQueryHandler(
                    book_choose_payment_plan,
                    pattern=r"^(book_plan:|book_cancel)",
                )
            ],
            BOOK_PAYMENT_CONFIRM: [
                CallbackQueryHandler(
                    book_confirm_payment,
                    pattern=r"^(book_paid|book_pay_back|book_cancel)",
                )
            ],
        },
        fallbacks=[
            CommandHandler("book", cmd_book),
            MessageHandler(filters.Text([BTN_BOOK]), cmd_book),
        ],
        per_message=False,
    )

    return [
        CommandHandler("start", cmd_start),
        CommandHandler("subscription", cmd_subscription),
        CommandHandler("schedule", cmd_schedule),
        CommandHandler("mybookings", cmd_mybookings),
        MessageHandler(filters.Text([BTN_SCHEDULE]), cmd_schedule),
        MessageHandler(filters.Text([BTN_SUBSCRIPTION]), cmd_subscription),
        MessageHandler(filters.Text([BTN_MYBOOKINGS]), cmd_mybookings),
        book_conv,
        CallbackQueryHandler(sub_buy_classes_callback, pattern=r"^sub_buy_classes$"),
        CallbackQueryHandler(schedule_location_callback, pattern=r"^sched_loc:"),
        CallbackQueryHandler(schedule_back_callback, pattern=r"^sched_back$"),
        CallbackQueryHandler(quick_book_callback, pattern=r"^quick_book:"),
        CallbackQueryHandler(qb_plan_callback, pattern=r"^qb_plan:"),
        CallbackQueryHandler(qb_qty_callback, pattern=r"^qb_qty:"),
        CallbackQueryHandler(qb_paid_callback, pattern=r"^qb_paid$"),
        CallbackQueryHandler(qb_back_callback, pattern=r"^qb_back:"),
        CallbackQueryHandler(qb_cancel_callback, pattern=r"^qb_cancel$"),
        CallbackQueryHandler(cancel_booking_callback, pattern=r"^cancel_booking:"),
        CallbackQueryHandler(cancel_qty_callback, pattern=r"^cancel_qty:"),
        CallbackQueryHandler(back_to_bookings_callback, pattern=r"^back_to_bookings$"),
    ]
