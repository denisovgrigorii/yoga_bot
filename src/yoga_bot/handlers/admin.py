from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime
from functools import wraps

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

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Admin Reply-keyboard
# ---------------------------------------------------------------------------

BTN_ADD_SESSION = "➕ Добавить тренировку"
BTN_ADD_LOCATION = "📍 Добавить локацию"
BTN_LIST_BOOKINGS = "📋 Список записей"
BTN_GRANT_SUB = "🎫 Выдать абонемент"
BTN_ADD_PLAN = "📦 Добавить тариф"
BTN_LIST_PLANS = "📋 Тарифы"
BTN_CANCEL_SUB = "🚫 Отменить абонемент"
BTN_BLOCK_USER = "🔒 Заблокировать пользователя"
BTN_PENDING = "👥 Заявки на вход"
BTN_MAIN_MENU = "🏠 Главное меню"

ADMIN_KEYBOARD = ReplyKeyboardMarkup(
    [
        [KeyboardButton(BTN_ADD_SESSION), KeyboardButton(BTN_ADD_LOCATION)],
        [KeyboardButton(BTN_LIST_BOOKINGS), KeyboardButton(BTN_GRANT_SUB)],
        [KeyboardButton(BTN_ADD_PLAN), KeyboardButton(BTN_LIST_PLANS)],
        [KeyboardButton(BTN_CANCEL_SUB), KeyboardButton(BTN_PENDING)],
        [KeyboardButton(BTN_BLOCK_USER)],
    ],
    resize_keyboard=True,
)

BACK_TO_MENU_KEYBOARD = ReplyKeyboardMarkup(
    [[KeyboardButton(BTN_MAIN_MENU)]],
    resize_keyboard=True,
)

# ConversationHandler states for /add_session
(
    ADD_SESSION_LOCATION,
    ADD_SESSION_DATE,
    ADD_SESSION_TIME,
    ADD_SESSION_TRAINER,
    ADD_SESSION_MAX,
    ADD_SESSION_DESC,
) = range(6)

# ConversationHandler states for /add_location
ADD_LOC_NAME, ADD_LOC_ADDR = range(2)

# ConversationHandler states for grant_subscription via button
GRANT_SUB_SEARCH, GRANT_SUB_SELECT, GRANT_SUB_COUNT = range(3)

# ConversationHandler states for list_bookings via button
LB_LOCATION, LB_DATE, LB_SESSION = range(3)

# ConversationHandler states for /add_plan
ADD_PLAN_NAME, ADD_PLAN_COUNT, ADD_PLAN_PRICE, ADD_PLAN_DESC = range(4)

# ConversationHandler states for cancel_subscription
CANCEL_SUB_SEARCH, CANCEL_SUB_SELECT, CANCEL_SUB_CONFIRM = range(3)

# ConversationHandler states for block_user
BLOCK_USER_SEARCH, BLOCK_USER_SELECT, BLOCK_USER_CONFIRM = range(3)


# ---------------------------------------------------------------------------
# Admin guard
# ---------------------------------------------------------------------------


def admin_only(func: Callable) -> Callable:
    @wraps(func)
    async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE) -> object:
        tg_user = update.effective_user
        if tg_user is None or tg_user.id not in config.admin_ids:
            if update.message:
                await update.message.reply_text("Доступ запрещён.")
            elif update.callback_query:
                await update.callback_query.answer("Доступ запрещён.", show_alert=True)
            return ConversationHandler.END
        return await func(update, context)

    return wrapper


# ---------------------------------------------------------------------------
# /add_location
# ---------------------------------------------------------------------------


@admin_only
async def cmd_add_location(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None:
        return ConversationHandler.END
    await update.message.reply_text(
        "Введите название новой локации:",
        reply_markup=BACK_TO_MENU_KEYBOARD,
    )
    return ADD_LOC_NAME


async def add_loc_name(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None:
        return ConversationHandler.END
    if context.user_data is None:
        return ConversationHandler.END

    context.user_data["loc_name"] = update.message.text
    await update.message.reply_text(
        "Введите адрес локации (или /skip чтобы пропустить):",
        reply_markup=_cancel_keyboard(),
    )
    return ADD_LOC_ADDR


async def add_loc_addr(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or context.user_data is None:
        return ConversationHandler.END

    text = update.message.text or ""
    address = None if text.strip().lower() in ("/skip", "") else text.strip()
    name = context.user_data.get("loc_name", "")

    loc = await crud.create_location(name=name, address=address)
    addr_info = f"\nАдрес: {loc.address}" if loc.address else ""
    await update.message.reply_text(
        f"Локация добавлена!\nID: {loc.id}\nНазвание: {loc.name}{addr_info}",
        reply_markup=ADMIN_KEYBOARD,
    )
    return ConversationHandler.END


# ---------------------------------------------------------------------------
# /add_session
# ---------------------------------------------------------------------------


@admin_only
async def cmd_add_session(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None:
        return ConversationHandler.END

    locations = await crud.get_all_locations()
    if not locations:
        await update.message.reply_text(
            "Сначала добавьте хотя бы одну локацию: /add_location",
            reply_markup=BACK_TO_MENU_KEYBOARD,
        )
        return ConversationHandler.END

    keyboard = [
        [InlineKeyboardButton(loc.name, callback_data=f"loc:{loc.id}")]
        for loc in locations
    ]
    keyboard.append([InlineKeyboardButton("Отмена", callback_data="adm_cancel")])

    await update.message.reply_text(
        "Добавление тренировки:",
        reply_markup=BACK_TO_MENU_KEYBOARD,
    )
    await update.message.reply_text(
        "Выберите локацию для тренировки:",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )
    return ADD_SESSION_LOCATION


async def add_session_location(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    if query is None or context.user_data is None:
        return ConversationHandler.END
    await query.answer()

    if query.data == "adm_cancel":
        await query.edit_message_text("Отменено.")
        return ConversationHandler.END

    loc_id = int(query.data.replace("loc:", ""))
    context.user_data["session_loc_id"] = loc_id
    today = datetime.now().strftime("%d.%m.%Y")
    await query.edit_message_text(
        f"Введите дату тренировки в формате ДД.ММ.ГГГГ\nНапример: {today}"
    )
    return ADD_SESSION_DATE


async def add_session_date(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or context.user_data is None:
        return ConversationHandler.END

    text = (update.message.text or "").strip()
    try:
        dt = datetime.strptime(text, "%d.%m.%Y")
    except ValueError:
        await update.message.reply_text("Неверный формат. Введите дату: ДД.ММ.ГГГГ")
        return ADD_SESSION_DATE

    context.user_data["session_date"] = dt
    await update.message.reply_text(
        "Введите время тренировки в формате ЧЧ:ММ\nНапример: 10:00"
    )
    return ADD_SESSION_TIME


async def add_session_time(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or context.user_data is None:
        return ConversationHandler.END

    text = (update.message.text or "").strip()
    try:
        t = datetime.strptime(text, "%H:%M")
    except ValueError:
        await update.message.reply_text("Неверный формат. Введите время: ЧЧ:ММ")
        return ADD_SESSION_TIME

    date_dt: datetime = context.user_data["session_date"]
    full_dt = date_dt.replace(hour=t.hour, minute=t.minute, second=0, microsecond=0)
    context.user_data["session_dt"] = full_dt

    await update.message.reply_text(
        "Введите имя тренера (или /skip чтобы пропустить):"
    )
    return ADD_SESSION_TRAINER


async def add_session_trainer(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or context.user_data is None:
        return ConversationHandler.END

    text = (update.message.text or "").strip()
    context.user_data["session_trainer"] = None if text.lower() == "/skip" else text

    await update.message.reply_text(
        "Введите максимальное число участников (например: 15):"
    )
    return ADD_SESSION_MAX


async def add_session_max(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or context.user_data is None:
        return ConversationHandler.END

    text = (update.message.text or "").strip()
    try:
        max_p = int(text)
        if max_p < 1:
            raise ValueError
    except ValueError:
        await update.message.reply_text("Введите целое число больше 0:")
        return ADD_SESSION_MAX

    context.user_data["session_max"] = max_p
    await update.message.reply_text(
        "Введите описание тренировки (или /skip чтобы пропустить):"
    )
    return ADD_SESSION_DESC


async def add_session_desc(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or context.user_data is None:
        return ConversationHandler.END

    text = (update.message.text or "").strip()
    description = None if text.lower() == "/skip" else text

    ts = await crud.create_session(
        location_id=context.user_data["session_loc_id"],
        dt=context.user_data["session_dt"],
        trainer=context.user_data.get("session_trainer"),
        max_participants=context.user_data["session_max"],
        description=description,
    )

    loc = await crud.get_location_by_id(ts.location_id)
    loc_name = loc.name if loc else "?"
    trainer_info = f"\nТренер: {ts.trainer}" if ts.trainer else ""
    desc_info = f"\nОписание: {ts.description}" if ts.description else ""

    await update.message.reply_text(
        f"Тренировка добавлена!\n"
        f"ID: {ts.id}\n"
        f"Дата и время: {ts.dt.strftime('%d.%m.%Y %H:%M')}\n"
        f"Локация: {loc_name}"
        f"{trainer_info}\n"
        f"Макс. участников: {ts.max_participants}"
        f"{desc_info}",
        reply_markup=ADMIN_KEYBOARD,
    )
    return ConversationHandler.END


# ---------------------------------------------------------------------------
# /grant_subscription
# ---------------------------------------------------------------------------


@admin_only
async def cmd_grant_subscription(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    if update.message is None:
        return

    args = context.args or []
    if len(args) < 2:
        await update.message.reply_text(
            "Использование: /grant_subscription <tg_user_id> <количество_занятий>\n"
            "Пример: /grant_subscription 123456789 10"
        )
        return

    try:
        tg_id = int(args[0])
        classes = int(args[1])
        if classes < 1:
            raise ValueError
    except ValueError:
        await update.message.reply_text("Неверные аргументы. Укажите числа.")
        return

    user = await crud.get_user_by_tg_id(tg_id)
    if user is None:
        await update.message.reply_text(
            f"Пользователь с Telegram ID {tg_id} не найден. "
            "Пользователь должен хотя бы раз написать /start боту."
        )
        return

    sub = await crud.grant_subscription(user.id, classes)
    await update.message.reply_text(
        f"Абонемент выдан!\n"
        f"Пользователь: {user.full_name} (ID: {tg_id})\n"
        f"Добавлено занятий: {classes}\n"
        f"Итого в абонементе: {sub.total_classes} занятий\n"
        f"Использовано: {sub.used_classes}\n"
        f"Остаток: {sub.remaining}"
    )


# ---------------------------------------------------------------------------
# /list_bookings
# ---------------------------------------------------------------------------


@admin_only
async def cmd_list_bookings(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    if update.message is None:
        return

    args = context.args or []
    if not args:
        await update.message.reply_text(
            "Использование: /list_bookings <session_id>\n"
            "Пример: /list_bookings 5"
        )
        return

    try:
        session_id = int(args[0])
    except ValueError:
        await update.message.reply_text("Неверный ID тренировки.")
        return

    ts = await crud.get_session_by_id(session_id)
    if ts is None:
        await update.message.reply_text(f"Тренировка с ID {session_id} не найдена.")
        return

    bookings = await crud.get_session_bookings(session_id)
    loc_info = ts.location.name if ts.location else "?"
    header = (
        f"Тренировка #{session_id}\n"
        f"Дата: {ts.dt.strftime('%d.%m.%Y %H:%M')}\n"
        f"Локация: {loc_info}\n"
        f"Записано: {len(bookings)}/{ts.max_participants}\n\n"
    )

    if not bookings:
        await update.message.reply_text(header + "Никто не записан.")
        return

    lines = []
    for i, b in enumerate(bookings, start=1):
        u = b.user
        uname = f"@{u.username}" if u.username else f"ID:{u.tg_id}"
        lines.append(f"{i}. {u.full_name} ({uname})")

    await update.message.reply_text(header + "\n".join(lines))


# ---------------------------------------------------------------------------
# /admin — show admin keyboard panel
# ---------------------------------------------------------------------------


@admin_only
async def cmd_admin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message is None:
        return
    await update.message.reply_text(
        "Панель администратора:",
        reply_markup=ADMIN_KEYBOARD,
    )


# ---------------------------------------------------------------------------
# Grant subscription via button: search by name/@username → select → count
# ---------------------------------------------------------------------------


@admin_only
async def btn_grant_sub_start(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    if update.message is None:
        return ConversationHandler.END
    await update.message.reply_text(
        "Введите @username или имя пользователя для поиска.\n"
        "(Пользователь должен хотя бы раз написать /start боту)\n\n"
        "Отмена: /cancel",
        reply_markup=BACK_TO_MENU_KEYBOARD,
    )
    return GRANT_SUB_SEARCH


async def grant_sub_search(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    if update.message is None or context.user_data is None:
        return ConversationHandler.END

    q = (update.message.text or "").strip()
    users = await crud.search_users(q)

    if not users:
        await update.message.reply_text(
            f"Пользователи по запросу «{q}» не найдены.\n"
            "Попробуйте другое имя или @username:"
        )
        return GRANT_SUB_SEARCH

    if len(users) == 1:
        user = users[0]
        context.user_data["gs_uid"] = user.id
        sub = await crud.get_active_subscription(user.id)
        remaining = sub.remaining if sub else 0
        uname = f" (@{user.username})" if user.username else ""
        await update.message.reply_text(
            f"Пользователь: {user.full_name}{uname}\n"
            f"Текущий остаток: {remaining} занятий\n\n"
            "Введите количество занятий для добавления:"
        )
        return GRANT_SUB_COUNT

    keyboard = [
        [
            InlineKeyboardButton(
                user.full_name + (f" (@{user.username})" if user.username else ""),
                callback_data=f"gs_user:{user.id}",
            )
        ]
        for user in users[:10]
    ]
    keyboard.append([InlineKeyboardButton("Отмена", callback_data="gs_cancel")])
    await update.message.reply_text(
        f"Найдено совпадений: {len(users)}. Выберите пользователя:",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )
    return GRANT_SUB_SELECT


async def grant_sub_select(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    query = update.callback_query
    if query is None or context.user_data is None:
        return ConversationHandler.END
    await query.answer()

    if query.data == "gs_cancel":
        await query.edit_message_text("Отменено.")
        await _send_admin_panel_after_query(query)
        return ConversationHandler.END

    uid = int((query.data or "").replace("gs_user:", ""))
    user = await crud.get_user_by_id(uid)
    if user is None:
        await query.edit_message_text("Пользователь не найден.")
        await _send_admin_panel_after_query(query)
        return ConversationHandler.END

    context.user_data["gs_uid"] = uid
    sub = await crud.get_active_subscription(user.id)
    remaining = sub.remaining if sub else 0
    uname = f" (@{user.username})" if user.username else ""
    await query.edit_message_text(
        f"Пользователь: {user.full_name}{uname}\n"
        f"Текущий остаток: {remaining} занятий\n\n"
        "Введите количество занятий для добавления:"
    )
    return GRANT_SUB_COUNT


async def grant_sub_count(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    if update.message is None or context.user_data is None:
        return ConversationHandler.END
    text = (update.message.text or "").strip()
    try:
        classes = int(text)
        if classes < 1:
            raise ValueError
    except ValueError:
        await update.message.reply_text("Введите целое число больше 0:")
        return GRANT_SUB_COUNT

    uid: int = context.user_data["gs_uid"]
    user = await crud.get_user_by_id(uid)
    if user is None:
        await update.message.reply_text(
            "Ошибка: пользователь не найден.",
            reply_markup=ADMIN_KEYBOARD,
        )
        return ConversationHandler.END

    sub = await crud.grant_subscription(user.id, classes)
    uname = f" (@{user.username})" if user.username else ""
    await update.message.reply_text(
        f"Абонемент выдан!\n"
        f"Пользователь: {user.full_name}{uname}\n"
        f"Добавлено занятий: {classes}\n"
        f"Итого: {sub.total_classes} | Остаток: {sub.remaining}",
        reply_markup=ADMIN_KEYBOARD,
    )
    return ConversationHandler.END


# ---------------------------------------------------------------------------
# List bookings via button: location → date → session → user list
# ---------------------------------------------------------------------------


@admin_only
async def btn_list_bookings_start(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    if update.message is None:
        return ConversationHandler.END

    locations = await crud.get_all_locations()
    if not locations:
        await update.message.reply_text(
            "Локации ещё не добавлены.",
            reply_markup=BACK_TO_MENU_KEYBOARD,
        )
        return ConversationHandler.END

    keyboard = [
        [InlineKeyboardButton(loc.name, callback_data=f"lb_loc:{loc.id}")]
        for loc in locations
    ]
    keyboard.append([InlineKeyboardButton("Отмена", callback_data="lb_cancel")])
    await update.message.reply_text(
        "Список записей:",
        reply_markup=BACK_TO_MENU_KEYBOARD,
    )
    await update.message.reply_text(
        "Выберите локацию:",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )
    return LB_LOCATION


async def lb_choose_location(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    query = update.callback_query
    if query is None or context.user_data is None:
        return ConversationHandler.END
    await query.answer()

    if query.data == "lb_cancel":
        await query.edit_message_text("Отменено.")
        await _send_admin_panel_after_query(query)
        return ConversationHandler.END

    loc_id = int((query.data or "").replace("lb_loc:", ""))
    context.user_data["lb_loc_id"] = loc_id

    loc = await crud.get_location_by_id(loc_id)
    loc_name = loc.name if loc else "?"

    sessions = await crud.get_sessions_for_location(loc_id)
    if not sessions:
        await query.edit_message_text(f"В локации «{loc_name}» тренировок нет.")
        await _send_admin_panel_after_query(query)
        return ConversationHandler.END

    dates_seen: dict[str, datetime] = {}
    for ts in sessions:
        dk = ts.dt.strftime("%Y-%m-%d")
        if dk not in dates_seen:
            dates_seen[dk] = ts.dt

    keyboard = [
        [InlineKeyboardButton(_fmt_date(dt), callback_data=f"lb_date:{dk}")]
        for dk, dt in dates_seen.items()
    ]
    keyboard.append([InlineKeyboardButton("Назад", callback_data="lb_back_loc")])
    keyboard.append([InlineKeyboardButton("Отмена", callback_data="lb_cancel")])

    await query.edit_message_text(
        f"Локация: *{loc_name}*\n\nВыберите дату:",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )
    return LB_DATE


async def lb_choose_date(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    query = update.callback_query
    if query is None or context.user_data is None:
        return ConversationHandler.END
    await query.answer()

    if query.data == "lb_cancel":
        await query.edit_message_text("Отменено.")
        await _send_admin_panel_after_query(query)
        return ConversationHandler.END

    if query.data == "lb_back_loc":
        locations = await crud.get_all_locations()
        keyboard = [
            [InlineKeyboardButton(loc.name, callback_data=f"lb_loc:{loc.id}")]
            for loc in locations
        ]
        keyboard.append([InlineKeyboardButton("Отмена", callback_data="lb_cancel")])
        await query.edit_message_text(
            "Выберите локацию:", reply_markup=InlineKeyboardMarkup(keyboard)
        )
        return LB_LOCATION

    date_str = (query.data or "").replace("lb_date:", "")
    date_dt = datetime.strptime(date_str, "%Y-%m-%d")
    day_start = date_dt.replace(hour=0, minute=0, second=0, microsecond=0)
    day_end = date_dt.replace(hour=23, minute=59, second=59, microsecond=0)

    loc_id: int = context.user_data.get("lb_loc_id", 0)
    loc = await crud.get_location_by_id(loc_id)
    loc_name = loc.name if loc else "?"

    all_sessions = await crud.get_sessions_for_location(loc_id)
    day_sessions = [ts for ts in all_sessions if day_start <= ts.dt <= day_end]

    if not day_sessions:
        await query.edit_message_text("На эту дату тренировок нет.")
        await _send_admin_panel_after_query(query)
        return ConversationHandler.END

    keyboard = [
        [
            InlineKeyboardButton(
                ts.dt.strftime("%H:%M") + (f" — {ts.trainer}" if ts.trainer else ""),
                callback_data=f"lb_session:{ts.id}",
            )
        ]
        for ts in day_sessions
    ]
    keyboard.append([InlineKeyboardButton("Назад", callback_data="lb_back_loc")])
    keyboard.append([InlineKeyboardButton("Отмена", callback_data="lb_cancel")])

    await query.edit_message_text(
        f"Локация: *{loc_name}*\nДата: {_fmt_date(date_dt)}\n\nВыберите тренировку:",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )
    return LB_SESSION


async def lb_choose_session(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    query = update.callback_query
    if query is None:
        return ConversationHandler.END
    await query.answer()

    if query.data == "lb_cancel":
        await query.edit_message_text("Отменено.")
        await _send_admin_panel_after_query(query)
        return ConversationHandler.END

    if query.data == "lb_back_loc":
        locations = await crud.get_all_locations()
        keyboard = [
            [InlineKeyboardButton(loc.name, callback_data=f"lb_loc:{loc.id}")]
            for loc in locations
        ]
        keyboard.append([InlineKeyboardButton("Отмена", callback_data="lb_cancel")])
        await query.edit_message_text(
            "Выберите локацию:", reply_markup=InlineKeyboardMarkup(keyboard)
        )
        return LB_LOCATION

    session_id = int((query.data or "").replace("lb_session:", ""))
    ts = await crud.get_session_by_id(session_id)
    if ts is None:
        await query.edit_message_text("Тренировка не найдена.")
        await _send_admin_panel_after_query(query)
        return ConversationHandler.END

    bookings = await crud.get_session_bookings(session_id)
    loc_info = ts.location.name if ts.location else "?"
    trainer_info = f"\nТренер: {ts.trainer}" if ts.trainer else ""
    header = (
        f"Тренировка: {ts.dt.strftime('%d.%m.%Y %H:%M')}\n"
        f"Локация: {loc_info}{trainer_info}\n"
        f"Записано: {len(bookings)}/{ts.max_participants}\n\n"
    )

    if not bookings:
        await query.edit_message_text(header + "Никто не записан.")
    else:
        lines = [
            f"{i}. {b.user.full_name}"
            + (f" (@{b.user.username})" if b.user.username else "")
            for i, b in enumerate(bookings, start=1)
        ]
        await query.edit_message_text(header + "\n".join(lines))

    await _send_admin_panel_after_query(query)
    return ConversationHandler.END


# ---------------------------------------------------------------------------
# /add_plan — create subscription tariff plan (conversation)
# ---------------------------------------------------------------------------


@admin_only
async def cmd_add_plan(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None:
        return ConversationHandler.END
    await update.message.reply_text(
        "Введите название тарифа (например: «Разовое занятие» или «Абонемент 8 занятий»):\n\n"
        "Отмена: /cancel",
        reply_markup=BACK_TO_MENU_KEYBOARD,
    )
    return ADD_PLAN_NAME


async def add_plan_name(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or context.user_data is None:
        return ConversationHandler.END
    context.user_data["plan_name"] = (update.message.text or "").strip()
    await update.message.reply_text("Введите количество занятий (например: 1 или 8):")
    return ADD_PLAN_COUNT


async def add_plan_count(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or context.user_data is None:
        return ConversationHandler.END
    text = (update.message.text or "").strip()
    try:
        count = int(text)
        if count < 1:
            raise ValueError
    except ValueError:
        await update.message.reply_text("Введите целое число больше 0:")
        return ADD_PLAN_COUNT
    context.user_data["plan_count"] = count
    await update.message.reply_text("Введите цену в рублях (например: 1500):")
    return ADD_PLAN_PRICE


async def add_plan_price(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or context.user_data is None:
        return ConversationHandler.END
    text = (update.message.text or "").strip()
    try:
        price = int(text)
        if price < 0:
            raise ValueError
    except ValueError:
        await update.message.reply_text("Введите целое число ≥ 0:")
        return ADD_PLAN_PRICE
    context.user_data["plan_price"] = price
    await update.message.reply_text(
        "Введите описание тарифа (или /skip чтобы пропустить):"
    )
    return ADD_PLAN_DESC


async def add_plan_desc(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message is None or context.user_data is None:
        return ConversationHandler.END
    text = (update.message.text or "").strip()
    description = None if text.lower() == "/skip" else text

    plan = await crud.create_subscription_plan(
        name=context.user_data["plan_name"],
        class_count=context.user_data["plan_count"],
        price=context.user_data["plan_price"],
        description=description,
    )
    timeout_h = 12 if plan.class_count == 1 else 24
    await update.message.reply_text(
        f"Тариф создан!\n"
        f"ID: {plan.id}\n"
        f"Название: {plan.name}\n"
        f"Занятий: {plan.class_count}\n"
        f"Цена: {plan.price} руб.\n"
        f"Срок подтверждения: {timeout_h} ч."
        + (f"\nОписание: {plan.description}" if plan.description else ""),
        reply_markup=ADMIN_KEYBOARD,
    )
    return ConversationHandler.END


# ---------------------------------------------------------------------------
# /list_plans — view and toggle tariff plans
# ---------------------------------------------------------------------------


@admin_only
async def cmd_list_plans(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message is None:
        return
    plans = await crud.get_all_subscription_plans()
    if not plans:
        await update.message.reply_text(
            "Тарифов пока нет. Добавьте через «📦 Добавить тариф»."
        )
        return

    keyboard = [
        [
            InlineKeyboardButton(
                ("✅ " if p.is_active else "❌ ")
                + f"{p.name} — {p.price} руб. ({p.class_count} зан.)",
                callback_data=f"plan_toggle:{p.id}",
            )
        ]
        for p in plans
    ]
    await update.message.reply_text(
        "Тарифы (нажмите для вкл/выкл):",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


async def plan_toggle_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    query = update.callback_query
    if query is None:
        return
    await query.answer()

    tg_user = update.effective_user
    if tg_user is None or tg_user.id not in config.admin_ids:
        await query.answer("Доступ запрещён.", show_alert=True)
        return

    plan_id = int((query.data or "").replace("plan_toggle:", ""))
    plan = await crud.toggle_subscription_plan(plan_id)
    if plan is None:
        await query.answer("Тариф не найден.", show_alert=True)
        return

    status = "включён ✅" if plan.is_active else "выключен ❌"
    await query.answer(f"Тариф «{plan.name}» {status}")

    # Refresh list
    plans = await crud.get_all_subscription_plans()
    keyboard = [
        [
            InlineKeyboardButton(
                ("✅ " if p.is_active else "❌ ")
                + f"{p.name} — {p.price} руб. ({p.class_count} зан.)",
                callback_data=f"plan_toggle:{p.id}",
            )
        ]
        for p in plans
    ]
    await query.edit_message_reply_markup(reply_markup=InlineKeyboardMarkup(keyboard))


# ---------------------------------------------------------------------------
# Payment confirmation / rejection (admin presses inline buttons)
# ---------------------------------------------------------------------------


async def pay_ok_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    query = update.callback_query
    if query is None:
        return
    await query.answer()

    tg_user = update.effective_user
    if tg_user is None or tg_user.id not in config.admin_ids:
        await query.answer("Доступ запрещён.", show_alert=True)
        return

    req_id = int((query.data or "").replace("pay_ok:", ""))
    req = await crud.confirm_payment_request(req_id)

    if req is None or req.status != "confirmed":
        await query.edit_message_text(
            (query.message.text if query.message else "")
            + "\n\n⚠️ Заявка уже обработана."
        )
        return

    # Grant subscription
    await crud.grant_subscription(req.user_id, req.plan.class_count)

    # Create the actual booking now (was deferred until payment confirmed)
    booking_created = False
    ts = req.session
    if req.session_id and ts:
        booking = await crud.create_booking(req.user_id, req.session_id)
        if booking:
            # Deduct one class from the newly granted subscription
            await crud.use_subscription_class(req.user_id)
            booking_created = True

    # Update admin message
    await query.edit_message_text(
        (query.message.text if query.message else "") + "\n\n✅ Оплата подтверждена."
    )

    # Notify user
    ts_line = (
        f"\n📅 {ts.dt.strftime('%d.%m.%Y %H:%M')} — {ts.location.name}"
        if ts and ts.location
        else ""
    )
    booked_note = "\nВы записаны на тренировку." if booking_created else ""
    sub_after = await crud.get_active_subscription(req.user_id)
    remaining = sub_after.remaining if sub_after else req.plan.class_count

    import contextlib

    with contextlib.suppress(Exception):
        await context.bot.send_message(
            req.user.tg_id,
            f"✅ Оплата подтверждена!\n\n"
            f"Тариф: {req.plan.name} ({req.plan.class_count} занятий)\n"
            f"Остаток: {remaining} занятий"
            f"{ts_line}{booked_note}",
        )


async def pay_no_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    query = update.callback_query
    if query is None:
        return
    await query.answer()

    tg_user = update.effective_user
    if tg_user is None or tg_user.id not in config.admin_ids:
        await query.answer("Доступ запрещён.", show_alert=True)
        return

    req_id = int((query.data or "").replace("pay_no:", ""))
    req = await crud.reject_payment_request(req_id)

    if req is None or req.status != "rejected":
        await query.edit_message_text(
            (query.message.text if query.message else "")
            + "\n\n⚠️ Заявка уже обработана."
        )
        return

    await query.edit_message_text(
        (query.message.text if query.message else "") + "\n\n❌ Оплата отклонена."
    )

    import contextlib

    with contextlib.suppress(Exception):
        await context.bot.send_message(
            req.user.tg_id,
            "❌ Ваша заявка на оплату отклонена администратором.\n"
            "Обратитесь к администратору для уточнения деталей.",
        )


# ---------------------------------------------------------------------------
# User authentication: approve / reject / list pending
# ---------------------------------------------------------------------------


async def auth_approve_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    query = update.callback_query
    if query is None:
        return
    await query.answer()

    tg_user = update.effective_user
    if tg_user is None or tg_user.id not in config.admin_ids:
        await query.answer("Доступ запрещён.", show_alert=True)
        return

    target_tg_id = int((query.data or "").replace("auth_ok:", ""))
    user = await crud.approve_user(target_tg_id)

    if user is None:
        await query.edit_message_text(
            (query.message.text if query.message else "") + "\n\n⚠️ Пользователь не найден."
        )
        return

    uname = f" (@{user.username})" if user.username else ""
    await query.edit_message_text(
        (query.message.text if query.message else "")
        + f"\n\n✅ Доступ открыт для {user.full_name}{uname}."
    )

    import contextlib

    with contextlib.suppress(Exception):
        await context.bot.send_message(
            target_tg_id,
            "✅ Ваша заявка одобрена! Теперь вы можете пользоваться ботом.\n\n"
            "Напишите /start чтобы начать.",
        )


async def auth_reject_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    query = update.callback_query
    if query is None:
        return
    await query.answer()

    tg_user = update.effective_user
    if tg_user is None or tg_user.id not in config.admin_ids:
        await query.answer("Доступ запрещён.", show_alert=True)
        return

    target_tg_id = int((query.data or "").replace("auth_no:", ""))
    user = await crud.get_user_by_tg_id(target_tg_id)

    uname = f" (@{user.username})" if user and user.username else ""
    name = user.full_name if user else str(target_tg_id)
    await query.edit_message_text(
        (query.message.text if query.message else "")
        + f"\n\n❌ Доступ отклонён для {name}{uname}."
    )

    import contextlib

    with contextlib.suppress(Exception):
        await context.bot.send_message(
            target_tg_id,
            "❌ К сожалению, ваша заявка на вход в бот отклонена.\n"
            "Для уточнения деталей обратитесь к администратору.",
        )


@admin_only
async def cmd_list_pending(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    if update.message is None:
        return

    pending = await crud.get_pending_users()
    if not pending:
        await update.message.reply_text("Нет ожидающих подтверждения пользователей.")
        return

    keyboard: list[list[InlineKeyboardButton]] = []
    lines: list[str] = [f"Ожидают подтверждения: {len(pending)}\n"]
    for u in pending:
        uname = f" (@{u.username})" if u.username else ""
        lines.append(f"• {u.full_name}{uname} (ID: {u.tg_id})")
        keyboard.append(
            [
                InlineKeyboardButton(
                    f"✅ {u.full_name}", callback_data=f"auth_ok:{u.tg_id}"
                ),
                InlineKeyboardButton(
                    "❌", callback_data=f"auth_no:{u.tg_id}"
                ),
            ]
        )

    await update.message.reply_text(
        "\n".join(lines),
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


# ---------------------------------------------------------------------------
# Cancel subscription (conversation): search user → confirm → zero out
# ---------------------------------------------------------------------------


@admin_only
async def btn_cancel_sub_start(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    if update.message is None:
        return ConversationHandler.END
    await update.message.reply_text(
        "Введите @username или имя пользователя, у которого нужно обнулить абонемент.\n\n"
        "Отмена: /cancel",
        reply_markup=BACK_TO_MENU_KEYBOARD,
    )
    return CANCEL_SUB_SEARCH


async def cancel_sub_search(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    if update.message is None or context.user_data is None:
        return ConversationHandler.END

    q = (update.message.text or "").strip()
    users = await crud.search_users(q)

    if not users:
        await update.message.reply_text(
            f"Пользователи по запросу «{q}» не найдены.\nПопробуйте другое имя:"
        )
        return CANCEL_SUB_SEARCH

    if len(users) == 1:
        user = users[0]
        return await _cancel_sub_show_confirm(update, context, user.id)

    keyboard = [
        [
            InlineKeyboardButton(
                user.full_name + (f" (@{user.username})" if user.username else ""),
                callback_data=f"csub_user:{user.id}",
            )
        ]
        for user in users[:10]
    ]
    keyboard.append([InlineKeyboardButton("Отмена", callback_data="csub_cancel")])
    await update.message.reply_text(
        f"Найдено совпадений: {len(users)}. Выберите пользователя:",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )
    return CANCEL_SUB_SELECT


async def cancel_sub_select(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    query = update.callback_query
    if query is None or context.user_data is None:
        return ConversationHandler.END
    await query.answer()

    if query.data == "csub_cancel":
        await query.edit_message_text("Отменено.")
        await _send_admin_panel_after_query(query)
        return ConversationHandler.END

    uid = int((query.data or "").replace("csub_user:", ""))
    user = await crud.get_user_by_id(uid)
    if user is None:
        await query.edit_message_text("Пользователь не найден.")
        await _send_admin_panel_after_query(query)
        return ConversationHandler.END

    context.user_data["csub_uid"] = uid
    sub = await crud.get_active_subscription(uid)
    uname = f" (@{user.username})" if user.username else ""

    if sub is None:
        await query.edit_message_text(
            f"У пользователя {user.full_name}{uname} нет активного абонемента."
        )
        await _send_admin_panel_after_query(query)
        return ConversationHandler.END

    await query.edit_message_text(
        f"Пользователь: {user.full_name}{uname}\n"
        f"Текущий остаток: {sub.remaining} занятий из {sub.total_classes}\n\n"
        "Подтвердите обнуление абонемента:",
        reply_markup=InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("✅ Да, обнулить", callback_data="csub_confirm")],
                [InlineKeyboardButton("❌ Отмена", callback_data="csub_cancel")],
            ]
        ),
    )
    return CANCEL_SUB_CONFIRM


async def _cancel_sub_show_confirm(
    update: Update, context: ContextTypes.DEFAULT_TYPE, uid: int
) -> int:
    """Show confirmation prompt for a single matched user (message context)."""
    if update.message is None or context.user_data is None:
        return ConversationHandler.END

    user = await crud.get_user_by_id(uid)
    if user is None:
        await update.message.reply_text("Пользователь не найден.")
        return ConversationHandler.END

    sub = await crud.get_active_subscription(uid)
    uname = f" (@{user.username})" if user.username else ""

    if sub is None:
        await update.message.reply_text(
            f"У пользователя {user.full_name}{uname} нет активного абонемента."
        )
        return ConversationHandler.END

    context.user_data["csub_uid"] = uid
    await update.message.reply_text(
        f"Пользователь: {user.full_name}{uname}\n"
        f"Текущий остаток: {sub.remaining} занятий из {sub.total_classes}\n\n"
        "Подтвердите обнуление абонемента:",
        reply_markup=InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("✅ Да, обнулить", callback_data="csub_confirm")],
                [InlineKeyboardButton("❌ Отмена", callback_data="csub_cancel")],
            ]
        ),
    )
    return CANCEL_SUB_CONFIRM


async def cancel_sub_confirm(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    query = update.callback_query
    if query is None or context.user_data is None:
        return ConversationHandler.END
    await query.answer()

    if query.data == "csub_cancel":
        await query.edit_message_text("Отменено.")
        await _send_admin_panel_after_query(query)
        return ConversationHandler.END

    uid: int = context.user_data.get("csub_uid", 0)
    user = await crud.get_user_by_id(uid)
    if user is None:
        await query.edit_message_text("Пользователь не найден.")
        await _send_admin_panel_after_query(query)
        return ConversationHandler.END

    cancelled = await crud.cancel_subscription(uid)
    uname = f" (@{user.username})" if user.username else ""
    if cancelled:
        await query.edit_message_text(
            f"Абонемент пользователя {user.full_name}{uname} обнулён."
        )
        import contextlib
        with contextlib.suppress(Exception):
            await query.get_bot().send_message(
                user.tg_id,
                "Ваш абонемент был обнулён администратором.\n"
                "Обратитесь к администратору для уточнения деталей.",
            )
    else:
        await query.edit_message_text(
            f"У пользователя {user.full_name}{uname} нет активного абонемента."
        )
    await _send_admin_panel_after_query(query)
    return ConversationHandler.END


# ---------------------------------------------------------------------------
# Block user conversation
# ---------------------------------------------------------------------------


@admin_only
async def btn_block_user_start(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    if update.message is None:
        return ConversationHandler.END
    await update.message.reply_text(
        "Введите @username или имя пользователя, которого нужно заблокировать.\n\n"
        "Отмена: /cancel",
        reply_markup=BACK_TO_MENU_KEYBOARD,
    )
    return BLOCK_USER_SEARCH


async def block_user_search(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    if update.message is None or context.user_data is None:
        return ConversationHandler.END

    q = (update.message.text or "").strip()
    users = await crud.search_users(q)
    approved = [u for u in users if u.is_approved]

    if not approved:
        await update.message.reply_text(
            f"Активные пользователи по запросу «{q}» не найдены.\nПопробуйте другое имя:"
        )
        return BLOCK_USER_SEARCH

    if len(approved) == 1:
        return await _block_user_show_confirm(update, context, approved[0].id)

    keyboard = [
        [
            InlineKeyboardButton(
                u.full_name + (f" (@{u.username})" if u.username else ""),
                callback_data=f"blk_user:{u.id}",
            )
        ]
        for u in approved[:10]
    ]
    keyboard.append([InlineKeyboardButton("Отмена", callback_data="blk_cancel")])
    await update.message.reply_text(
        f"Найдено совпадений: {len(approved)}. Выберите пользователя:",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )
    return BLOCK_USER_SELECT


async def _block_user_show_confirm(
    update: Update, context: ContextTypes.DEFAULT_TYPE, uid: int
) -> int:
    if update.message is None or context.user_data is None:
        return ConversationHandler.END

    user = await crud.get_user_by_id(uid)
    if user is None:
        await update.message.reply_text("Пользователь не найден.")
        return ConversationHandler.END

    context.user_data["blk_uid"] = uid
    uname = f" (@{user.username})" if user.username else ""
    await update.message.reply_text(
        f"Пользователь: {user.full_name}{uname}\n\n"
        "После блокировки пользователь потеряет доступ к боту и ему потребуется\n"
        "заново подать заявку на вход.\n\n"
        "Подтвердите блокировку:",
        reply_markup=InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("✅ Да, заблокировать", callback_data="blk_confirm")],
                [InlineKeyboardButton("❌ Отмена", callback_data="blk_cancel")],
            ]
        ),
    )
    return BLOCK_USER_CONFIRM


async def block_user_select(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    query = update.callback_query
    if query is None or context.user_data is None:
        return ConversationHandler.END
    await query.answer()

    if query.data == "blk_cancel":
        await query.edit_message_text("Отменено.")
        await _send_admin_panel_after_query(query)
        return ConversationHandler.END

    uid = int((query.data or "").replace("blk_user:", ""))
    user = await crud.get_user_by_id(uid)
    if user is None:
        await query.edit_message_text("Пользователь не найден.")
        await _send_admin_panel_after_query(query)
        return ConversationHandler.END

    context.user_data["blk_uid"] = uid
    uname = f" (@{user.username})" if user.username else ""
    await query.edit_message_text(
        f"Пользователь: {user.full_name}{uname}\n\n"
        "После блокировки пользователь потеряет доступ к боту и ему потребуется\n"
        "заново подать заявку на вход.\n\n"
        "Подтвердите блокировку:",
        reply_markup=InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("✅ Да, заблокировать", callback_data="blk_confirm")],
                [InlineKeyboardButton("❌ Отмена", callback_data="blk_cancel")],
            ]
        ),
    )
    return BLOCK_USER_CONFIRM


async def block_user_confirm(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    query = update.callback_query
    if query is None or context.user_data is None:
        return ConversationHandler.END
    await query.answer()

    if query.data == "blk_cancel":
        await query.edit_message_text("Отменено.")
        await _send_admin_panel_after_query(query)
        return ConversationHandler.END

    uid: int = context.user_data.get("blk_uid", 0)
    user = await crud.get_user_by_id(uid)
    if user is None:
        await query.edit_message_text("Пользователь не найден.")
        await _send_admin_panel_after_query(query)
        return ConversationHandler.END

    blocked = await crud.block_user(uid)
    uname = f" (@{user.username})" if user.username else ""
    if blocked:
        await query.edit_message_text(
            f"Пользователь {user.full_name}{uname} заблокирован.\n"
            "Для повторного доступа ему необходимо отправить новую заявку."
        )
        import contextlib
        with contextlib.suppress(Exception):
            await query.get_bot().send_message(
                user.tg_id,
                "❌ Ваш доступ к боту был отозван администратором.\n"
                "Чтобы получить доступ снова, отправьте любое сообщение боту — "
                "будет создана новая заявка на вход.",
            )
    else:
        await query.edit_message_text(
            f"Пользователь {user.full_name}{uname} уже заблокирован или не найден."
        )
    await _send_admin_panel_after_query(query)
    return ConversationHandler.END


def _fmt_date(dt: datetime) -> str:
    days = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]
    months = [
        "", "января", "февраля", "марта", "апреля", "мая", "июня",
        "июля", "августа", "сентября", "октября", "ноября", "декабря",
    ]
    return f"{days[dt.weekday()]}, {dt.day} {months[dt.month]}"


# ---------------------------------------------------------------------------
# Shared cancel for ConversationHandler
# ---------------------------------------------------------------------------


async def _send_admin_panel_after_query(
    query: object,
) -> None:
    """Send admin keyboard panel after an inline-button conversation end."""
    from telegram import CallbackQuery as CQ

    if isinstance(query, CQ) and query.message:
        await query.message.reply_text("Панель администратора:", reply_markup=ADMIN_KEYBOARD)


async def conv_cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message:
        await update.message.reply_text(
            "Действие отменено.",
            reply_markup=ADMIN_KEYBOARD,
        )
    return ConversationHandler.END


@admin_only
async def btn_main_menu(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Return to the main admin menu from anywhere inside a conversation."""
    if update.message is None:
        return ConversationHandler.END
    await update.message.reply_text(
        "Панель администратора:",
        reply_markup=ADMIN_KEYBOARD,
    )
    return ConversationHandler.END


def _cancel_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [[InlineKeyboardButton("Отмена", callback_data="adm_cancel")]]
    )


# ---------------------------------------------------------------------------
# Build handlers list
# ---------------------------------------------------------------------------


def get_admin_handlers() -> list:
    add_loc_entry = [
        CommandHandler("add_location", cmd_add_location),
        MessageHandler(filters.Text([BTN_ADD_LOCATION]), cmd_add_location),
    ]
    add_loc_conv = ConversationHandler(
        entry_points=add_loc_entry,
        states={
            ADD_LOC_NAME: [
                MessageHandler(filters.TEXT & ~filters.COMMAND & ~filters.Text([BTN_MAIN_MENU]), add_loc_name)
            ],
            ADD_LOC_ADDR: [
                MessageHandler(filters.TEXT & ~filters.COMMAND & ~filters.Text([BTN_MAIN_MENU]), add_loc_addr),
                CommandHandler("skip", add_loc_addr),
            ],
        },
        fallbacks=[
            CommandHandler("cancel", conv_cancel),
            MessageHandler(filters.Text([BTN_MAIN_MENU]), btn_main_menu),
            MessageHandler(filters.Text([BTN_ADD_LOCATION]), cmd_add_location),
        ],
        per_message=False,
    )

    add_session_entry = [
        CommandHandler("add_session", cmd_add_session),
        MessageHandler(filters.Text([BTN_ADD_SESSION]), cmd_add_session),
    ]
    add_session_conv = ConversationHandler(
        entry_points=add_session_entry,
        states={
            ADD_SESSION_LOCATION: [
                CallbackQueryHandler(add_session_location, pattern=r"^(loc:|adm_cancel)")
            ],
            ADD_SESSION_DATE: [
                MessageHandler(filters.TEXT & ~filters.COMMAND & ~filters.Text([BTN_MAIN_MENU]), add_session_date)
            ],
            ADD_SESSION_TIME: [
                MessageHandler(filters.TEXT & ~filters.COMMAND & ~filters.Text([BTN_MAIN_MENU]), add_session_time)
            ],
            ADD_SESSION_TRAINER: [
                MessageHandler(filters.TEXT & ~filters.COMMAND & ~filters.Text([BTN_MAIN_MENU]), add_session_trainer),
                CommandHandler("skip", add_session_trainer),
            ],
            ADD_SESSION_MAX: [
                MessageHandler(filters.TEXT & ~filters.COMMAND & ~filters.Text([BTN_MAIN_MENU]), add_session_max)
            ],
            ADD_SESSION_DESC: [
                MessageHandler(filters.TEXT & ~filters.COMMAND & ~filters.Text([BTN_MAIN_MENU]), add_session_desc),
                CommandHandler("skip", add_session_desc),
            ],
        },
        fallbacks=[
            CommandHandler("cancel", conv_cancel),
            MessageHandler(filters.Text([BTN_MAIN_MENU]), btn_main_menu),
            MessageHandler(filters.Text([BTN_ADD_SESSION]), cmd_add_session),
        ],
        per_message=False,
    )

    grant_sub_conv = ConversationHandler(
        entry_points=[
            CommandHandler("grant_subscription", btn_grant_sub_start),
            MessageHandler(filters.Text([BTN_GRANT_SUB]), btn_grant_sub_start),
        ],
        states={
            GRANT_SUB_SEARCH: [
                MessageHandler(filters.TEXT & ~filters.COMMAND & ~filters.Text([BTN_MAIN_MENU]), grant_sub_search)
            ],
            GRANT_SUB_SELECT: [
                CallbackQueryHandler(grant_sub_select, pattern=r"^(gs_user:|gs_cancel)")
            ],
            GRANT_SUB_COUNT: [
                MessageHandler(filters.TEXT & ~filters.COMMAND & ~filters.Text([BTN_MAIN_MENU]), grant_sub_count)
            ],
        },
        fallbacks=[
            CommandHandler("cancel", conv_cancel),
            MessageHandler(filters.Text([BTN_MAIN_MENU]), btn_main_menu),
        ],
        per_message=False,
    )

    list_bookings_conv = ConversationHandler(
        entry_points=[
            CommandHandler("list_bookings", btn_list_bookings_start),
            MessageHandler(filters.Text([BTN_LIST_BOOKINGS]), btn_list_bookings_start),
        ],
        states={
            LB_LOCATION: [
                CallbackQueryHandler(
                    lb_choose_location, pattern=r"^(lb_loc:|lb_cancel)"
                )
            ],
            LB_DATE: [
                CallbackQueryHandler(
                    lb_choose_date, pattern=r"^(lb_date:|lb_back_loc|lb_cancel)"
                )
            ],
            LB_SESSION: [
                CallbackQueryHandler(
                    lb_choose_session, pattern=r"^(lb_session:|lb_back_loc|lb_cancel)"
                )
            ],
        },
        fallbacks=[
            CommandHandler("cancel", conv_cancel),
            MessageHandler(filters.Text([BTN_MAIN_MENU]), btn_main_menu),
        ],
        per_message=False,
    )

    add_plan_entry = [
        CommandHandler("add_plan", cmd_add_plan),
        MessageHandler(filters.Text([BTN_ADD_PLAN]), cmd_add_plan),
    ]
    add_plan_conv = ConversationHandler(
        entry_points=add_plan_entry,
        states={
            ADD_PLAN_NAME: [
                MessageHandler(filters.TEXT & ~filters.COMMAND & ~filters.Text([BTN_MAIN_MENU]), add_plan_name)
            ],
            ADD_PLAN_COUNT: [
                MessageHandler(filters.TEXT & ~filters.COMMAND & ~filters.Text([BTN_MAIN_MENU]), add_plan_count)
            ],
            ADD_PLAN_PRICE: [
                MessageHandler(filters.TEXT & ~filters.COMMAND & ~filters.Text([BTN_MAIN_MENU]), add_plan_price)
            ],
            ADD_PLAN_DESC: [
                MessageHandler(filters.TEXT & ~filters.COMMAND & ~filters.Text([BTN_MAIN_MENU]), add_plan_desc),
                CommandHandler("skip", add_plan_desc),
            ],
        },
        fallbacks=[
            CommandHandler("cancel", conv_cancel),
            MessageHandler(filters.Text([BTN_MAIN_MENU]), btn_main_menu),
        ],
        per_message=False,
    )

    cancel_sub_conv = ConversationHandler(
        entry_points=[
            CommandHandler("cancel_subscription", btn_cancel_sub_start),
            MessageHandler(filters.Text([BTN_CANCEL_SUB]), btn_cancel_sub_start),
        ],
        states={
            CANCEL_SUB_SEARCH: [
                MessageHandler(filters.TEXT & ~filters.COMMAND & ~filters.Text([BTN_MAIN_MENU]), cancel_sub_search)
            ],
            CANCEL_SUB_SELECT: [
                CallbackQueryHandler(
                    cancel_sub_select, pattern=r"^(csub_user:|csub_cancel)"
                )
            ],
            CANCEL_SUB_CONFIRM: [
                CallbackQueryHandler(
                    cancel_sub_confirm, pattern=r"^(csub_confirm|csub_cancel)"
                )
            ],
        },
        fallbacks=[
            CommandHandler("cancel", conv_cancel),
            MessageHandler(filters.Text([BTN_MAIN_MENU]), btn_main_menu),
        ],
        per_message=False,
    )

    block_user_conv = ConversationHandler(
        entry_points=[
            CommandHandler("block_user", btn_block_user_start),
            MessageHandler(filters.Text([BTN_BLOCK_USER]), btn_block_user_start),
        ],
        states={
            BLOCK_USER_SEARCH: [
                MessageHandler(filters.TEXT & ~filters.COMMAND & ~filters.Text([BTN_MAIN_MENU]), block_user_search)
            ],
            BLOCK_USER_SELECT: [
                CallbackQueryHandler(
                    block_user_select, pattern=r"^(blk_user:|blk_cancel)"
                )
            ],
            BLOCK_USER_CONFIRM: [
                CallbackQueryHandler(
                    block_user_confirm, pattern=r"^(blk_confirm|blk_cancel)"
                )
            ],
        },
        fallbacks=[
            CommandHandler("cancel", conv_cancel),
            MessageHandler(filters.Text([BTN_MAIN_MENU]), btn_main_menu),
        ],
        per_message=False,
    )

    return [
        add_loc_conv,
        add_session_conv,
        grant_sub_conv,
        list_bookings_conv,
        add_plan_conv,
        cancel_sub_conv,
        block_user_conv,
        CommandHandler("admin", cmd_admin),
        MessageHandler(filters.Text([BTN_MAIN_MENU]), btn_main_menu),
        CommandHandler("list_plans", cmd_list_plans),
        CommandHandler("list_pending", cmd_list_pending),
        MessageHandler(filters.Text([BTN_PENDING]), cmd_list_pending),
        MessageHandler(filters.Text([BTN_LIST_PLANS]), cmd_list_plans),
        CallbackQueryHandler(auth_approve_callback, pattern=r"^auth_ok:"),
        CallbackQueryHandler(auth_reject_callback, pattern=r"^auth_no:"),
        CallbackQueryHandler(plan_toggle_callback, pattern=r"^plan_toggle:"),
        CallbackQueryHandler(pay_ok_callback, pattern=r"^pay_ok:"),
        CallbackQueryHandler(pay_no_callback, pattern=r"^pay_no:"),
    ]
