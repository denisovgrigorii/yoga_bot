from __future__ import annotations

import logging
from datetime import datetime, timedelta

from telegram import Bot
from telegram.error import TelegramError
from telegram.ext import ContextTypes

from yoga_bot.database import crud

logger = logging.getLogger(__name__)

CHECK_INTERVAL_SECONDS = 600  # 10 minutes
WINDOW_MINUTES = 5  # ±5 min window around the target notification time
PAYMENT_CHECK_INTERVAL_SECONDS = 300  # 5 minutes


async def send_notifications(context: ContextTypes.DEFAULT_TYPE) -> None:
    """
    Periodic job: check notification config, find training sessions that are
    about to start (within the configured advance window), and send reminders
    to all users who have booked those sessions and have not yet been notified.
    """
    cfg = await crud.get_notification_config()
    if not cfg.enabled:
        return

    total_minutes = cfg.hours_before * 60 + cfg.minutes_before
    target_time = datetime.now() + timedelta(minutes=total_minutes)

    sessions = await crud.get_sessions_around_time(target_time, window_minutes=WINDOW_MINUTES)
    if not sessions:
        return

    bot: Bot = context.bot

    for ts in sessions:
        loc_name = ts.location.name if ts.location else "?"
        loc_addr = f", {ts.location.address}" if ts.location and ts.location.address else ""
        trainer_info = f"\nТренер: {ts.trainer}" if ts.trainer else ""
        desc_info = f"\n{ts.description}" if ts.description else ""
        time_str = ts.dt.strftime("%d.%m.%Y %H:%M")
        advance = f"{cfg.hours_before} ч {cfg.minutes_before} мин" if cfg.hours_before else f"{cfg.minutes_before} мин"

        text = (
            f"Напоминание о тренировке через {advance}!\n\n"
            f"📅 {time_str}\n"
            f"📍 {loc_name}{loc_addr}"
            f"{trainer_info}"
            f"{desc_info}"
        )

        for booking in ts.bookings:
            if booking.notified:
                continue

            try:
                await bot.send_message(chat_id=booking.user.tg_id, text=text)
                await crud.mark_booking_notified(booking.id)
                logger.info(
                    "Sent notification to user %s for session %s",
                    booking.user.tg_id,
                    ts.id,
                )
            except TelegramError as exc:
                logger.warning(
                    "Failed to send notification to user %s: %s",
                    booking.user.tg_id,
                    exc,
                )


async def expire_payment_requests(context: ContextTypes.DEFAULT_TYPE) -> None:
    """
    Periodic job: find payment requests that have passed their deadline
    without admin confirmation, cancel the preliminary bookings, and notify users.
    """
    expired = await crud.get_expired_pending_requests()
    if not expired:
        return

    for req in expired:
        await crud.expire_payment_request(req.id)

        # Notify user
        try:
            await context.bot.send_message(
                req.user.tg_id,
                "⏰ Время ожидания подтверждения оплаты истекло.\n"
                "Предварительная запись отменена.\n\n"
                "Обратитесь к администратору или попробуйте снова.",
            )
        except TelegramError as exc:
            logger.warning("Failed to notify user %s about expiry: %s", req.user.tg_id, exc)

        # Remove buttons from the admin message so it can't be accidentally confirmed
        if req.admin_chat_id and req.admin_message_id:
            try:
                await context.bot.edit_message_reply_markup(
                    chat_id=req.admin_chat_id,
                    message_id=req.admin_message_id,
                    reply_markup=None,
                )
                await context.bot.send_message(
                    req.admin_chat_id,
                    f"⏰ Заявка #{req.id} истекла и была автоматически отменена.",
                )
            except TelegramError:
                pass

        logger.info("Expired payment request %s for user %s", req.id, req.user.tg_id)
