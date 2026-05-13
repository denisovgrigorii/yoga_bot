from __future__ import annotations

import logging
import traceback

from telegram import BotCommand, Update
from telegram.error import NetworkError, TimedOut
from telegram.ext import Application, ContextTypes, TypeHandler

from yoga_bot.config import config
from yoga_bot.database.crud import init_db
from yoga_bot.handlers.admin import get_admin_handlers
from yoga_bot.handlers.auth import auth_check
from yoga_bot.handlers.callbacks import get_callback_handlers
from yoga_bot.handlers.user import get_user_handlers
from yoga_bot.scheduler import (
    CHECK_INTERVAL_SECONDS,
    PAYMENT_CHECK_INTERVAL_SECONDS,
    expire_payment_requests,
    send_notifications,
)

logging.basicConfig(
    format="%(asctime)s | %(name)s | %(levelname)s | %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Global error handler: suppress transient network errors, log the rest."""
    err = context.error

    if isinstance(err, (TimedOut, NetworkError)):
        # Transient network issues — warn only, bot will retry automatically
        logger.warning("Transient network error (will retry): %s", err)
        return

    # For unexpected errors, log the full traceback
    logger.error(
        "Unhandled exception while processing update %s",
        update,
        exc_info=err,
    )

    # Notify admins about unexpected errors (best-effort)
    if context.bot and config.admin_ids:
        tb = "".join(traceback.format_exception(type(err), err, err.__traceback__))
        short_tb = tb[-1000:] if len(tb) > 1000 else tb
        msg = f"⚠️ Необработанная ошибка бота:\n\n<code>{short_tb}</code>"
        import contextlib

        for admin_id in config.admin_ids:
            with contextlib.suppress(Exception):
                await context.bot.send_message(
                    admin_id, msg, parse_mode="HTML"
                )


async def post_init(application: Application) -> None:  # type: ignore[type-arg]
    await init_db()
    logger.info("Database initialised.")

    user_commands = [
        BotCommand("start", "Начать / регистрация"),
        BotCommand("book", "Записаться на тренировку"),
        BotCommand("schedule", "Расписание на 7 дней"),
        BotCommand("subscription", "Мой абонемент"),
        BotCommand("mybookings", "Мои записи"),
    ]
    await application.bot.set_my_commands(user_commands)
    logger.info("Bot commands set.")


def build_application() -> Application:  # type: ignore[type-arg]
    app = (
        Application.builder()
        .token(config.bot_token)
        .connect_timeout(30)
        .read_timeout(30)
        .write_timeout(30)
        .pool_timeout(30)
        .post_init(post_init)
        .build()
    )

    # Auth middleware runs before everything else (group=-1)
    app.add_handler(TypeHandler(Update, auth_check), group=-1)

    # Admin conversation handlers must be registered BEFORE generic callbacks
    # so their ConversationHandlers can intercept matching updates first.
    for handler in get_admin_handlers():
        app.add_handler(handler)

    for handler in get_user_handlers():
        app.add_handler(handler)

    # Standalone inline-button callbacks (lowest priority)
    for handler in get_callback_handlers():
        app.add_handler(handler)

    app.add_error_handler(error_handler)

    # Periodic notification job — runs every CHECK_INTERVAL_SECONDS
    if app.job_queue is not None:
        app.job_queue.run_repeating(
            send_notifications,
            interval=CHECK_INTERVAL_SECONDS,
            first=30,
        )
        app.job_queue.run_repeating(
            expire_payment_requests,
            interval=PAYMENT_CHECK_INTERVAL_SECONDS,
            first=60,
        )
        logger.info(
            "Notification job every %ss, payment expiry job every %ss.",
            CHECK_INTERVAL_SECONDS,
            PAYMENT_CHECK_INTERVAL_SECONDS,
        )
    else:
        logger.warning(
            "job_queue is None — notifications will not be sent. "
            "Make sure python-telegram-bot[job-queue] is installed."
        )

    return app


def run() -> None:
    app = build_application()
    logger.info("Starting Yoga Bot...")
    # bootstrap_retries=-1 means infinite retries if Telegram API is unreachable at startup
    app.run_polling(drop_pending_updates=True, bootstrap_retries=-1)


if __name__ == "__main__":
    run()
