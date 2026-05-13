"""
Authentication middleware for the yoga bot.

Every incoming update passes through `auth_check` (registered in group=-1).
- Admin users (in config.admin_ids) are always allowed through.
- Unknown users: register as pending, notify all admins once, show waiting message,
  then stop the update from reaching real handlers.
- Known but not-yet-approved users: show waiting message, stop propagation.
"""
from __future__ import annotations

import contextlib
import logging

from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
    Update,
)
from telegram.ext import ApplicationHandlerStop, ContextTypes

from yoga_bot.config import config
from yoga_bot.database import crud

logger = logging.getLogger(__name__)

BTN_APPLY = "📋 Подать заявку на вступление"

PENDING_KEYBOARD = ReplyKeyboardMarkup(
    [[KeyboardButton(BTN_APPLY)]],
    resize_keyboard=True,
)


async def auth_check(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    tg_user = update.effective_user
    if tg_user is None:
        return  # system update, let it through

    # Admins always bypass auth
    if tg_user.id in config.admin_ids:
        # Ensure admin exists in DB and is approved
        await crud.get_or_create_user(
            tg_user.id,
            tg_user.username,
            tg_user.full_name,
            auto_approve=True,
        )
        return

    user = await crud.get_user_by_tg_id(tg_user.id)

    if user is None:
        # First contact — register and request admin approval
        user = await crud.create_pending_user(
            tg_user.id, tg_user.username, tg_user.full_name
        )
        await _notify_admins_new_user(context, user.tg_id, user.full_name, user.username)
        await _reply_applied(update)
        raise ApplicationHandlerStop

    if not user.is_approved:
        msg_text = (update.message.text or "").strip() if update.message else ""
        if msg_text == BTN_APPLY:
            # User explicitly re-applied — notify admins again
            await _notify_admins_new_user(context, user.tg_id, user.full_name, user.username)
            await _reply_applied(update)
        else:
            await _reply_needs_apply(update)
        raise ApplicationHandlerStop


async def _reply_needs_apply(update: Update) -> None:
    """Show the single-button keyboard so the user can submit an application."""
    text = (
        "🔒 У вас нет доступа к боту.\n\n"
        "Нажмите кнопку ниже, чтобы подать заявку на вступление."
    )
    if update.message:
        await update.message.reply_text(text, reply_markup=PENDING_KEYBOARD)
    elif update.callback_query:
        await update.callback_query.answer(
            "Доступ ещё не открыт. Нажмите «Подать заявку на вступление».",
            show_alert=True,
        )


async def _reply_applied(update: Update) -> None:
    """Confirm that the application was sent to the admins."""
    text = (
        "⏳ Ваша заявка на вступление отправлена администратору.\n"
        "Ожидайте подтверждения — мы уведомим вас, когда доступ будет открыт."
    )
    if update.message:
        await update.message.reply_text(text, reply_markup=PENDING_KEYBOARD)
    elif update.callback_query:
        await update.callback_query.answer(
            "Заявка отправлена. Ожидайте подтверждения.",
            show_alert=True,
        )


async def _notify_admins_new_user(
    context: ContextTypes.DEFAULT_TYPE,
    tg_id: int,
    full_name: str,
    username: str | None,
) -> None:
    uname = f" (@{username})" if username else ""
    text = (
        f"🔔 Новый пользователь хочет войти в бот\n\n"
        f"Имя: {full_name}{uname}\n"
        f"Telegram ID: {tg_id}\n\n"
        "Подтвердите или отклоните доступ:"
    )
    keyboard = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    "✅ Разрешить", callback_data=f"auth_ok:{tg_id}"
                ),
                InlineKeyboardButton(
                    "❌ Отклонить", callback_data=f"auth_no:{tg_id}"
                ),
            ]
        ]
    )
    for admin_id in config.admin_ids:
        with contextlib.suppress(Exception):
            await context.bot.send_message(admin_id, text, reply_markup=keyboard)
