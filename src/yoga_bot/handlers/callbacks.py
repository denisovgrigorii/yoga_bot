"""
Aggregates all standalone CallbackQueryHandlers (not part of ConversationHandlers).
These are registered separately in main.py so they work regardless of conversation state.
"""
from __future__ import annotations

from telegram.ext import CallbackQueryHandler

from yoga_bot.handlers.admin import (
    auth_approve_callback,
    auth_reject_callback,
    pay_no_callback,
    pay_ok_callback,
    plan_toggle_callback,
)
from yoga_bot.handlers.user import (
    cancel_booking_callback,
    quick_book_callback,
)


def get_callback_handlers() -> list:
    """Return all inline-button handlers that are not tied to a ConversationHandler."""
    return [
        # User callbacks
        CallbackQueryHandler(quick_book_callback, pattern=r"^quick_book:"),
        CallbackQueryHandler(cancel_booking_callback, pattern=r"^cancel_booking:"),
        # Admin auth callbacks (inline approve/reject buttons)
        CallbackQueryHandler(auth_approve_callback, pattern=r"^auth_ok:"),
        CallbackQueryHandler(auth_reject_callback, pattern=r"^auth_no:"),
        # Admin payment callbacks (arrive from any chat, not inside a conversation)
        CallbackQueryHandler(pay_ok_callback, pattern=r"^pay_ok:"),
        CallbackQueryHandler(pay_no_callback, pattern=r"^pay_no:"),
        # Admin tariff plan toggle
        CallbackQueryHandler(plan_toggle_callback, pattern=r"^plan_toggle:"),
    ]
