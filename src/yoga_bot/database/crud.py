from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import selectinload

from yoga_bot.config import config
from yoga_bot.database.models import (
    Base,
    Booking,
    Location,
    NotificationConfig,
    PaymentRequest,
    Subscription,
    SubscriptionPlan,
    TrainingSession,
    User,
)

engine = create_async_engine(config.database_url, echo=False)
AsyncSessionFactory = async_sessionmaker(engine, expire_on_commit=False)


async def init_db() -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        # Migration: add is_approved column for existing databases.
        # DEFAULT 1 so all pre-existing users remain approved.
        import contextlib

        with contextlib.suppress(Exception):
            await conn.execute(
                text(
                    "ALTER TABLE users ADD COLUMN is_approved BOOLEAN NOT NULL DEFAULT 1"
                )
            )
        with contextlib.suppress(Exception):
            await conn.execute(
                text("ALTER TABLE bookings ADD COLUMN quantity INTEGER NOT NULL DEFAULT 1")
            )

    async with AsyncSessionFactory() as session:
        result = await session.execute(select(NotificationConfig).limit(1))
        if result.scalar_one_or_none() is None:
            session.add(NotificationConfig(enabled=True, hours_before=2, minutes_before=0))
            await session.commit()


@asynccontextmanager
async def get_session() -> AsyncIterator[AsyncSession]:
    async with AsyncSessionFactory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


# ---------------------------------------------------------------------------
# Users
# ---------------------------------------------------------------------------


async def get_or_create_user(
    tg_id: int,
    username: str | None,
    full_name: str,
    *,
    auto_approve: bool = False,
) -> User:
    async with get_session() as session:
        result = await session.execute(select(User).where(User.tg_id == tg_id))
        user = result.scalar_one_or_none()
        if user is None:
            user = User(
                tg_id=tg_id,
                username=username,
                full_name=full_name,
                is_approved=auto_approve,
            )
            session.add(user)
            await session.flush()
        else:
            user.username = username
            user.full_name = full_name
            if auto_approve:
                user.is_approved = True
        return user


async def get_user_by_tg_id(tg_id: int) -> User | None:
    async with get_session() as session:
        result = await session.execute(select(User).where(User.tg_id == tg_id))
        return result.scalar_one_or_none()


async def get_user_by_id(user_id: int) -> User | None:
    async with get_session() as session:
        result = await session.execute(select(User).where(User.id == user_id))
        return result.scalar_one_or_none()


async def create_pending_user(
    tg_id: int, username: str | None, full_name: str
) -> User:
    """Register a new user with is_approved=False."""
    async with get_session() as session:
        user = User(tg_id=tg_id, username=username, full_name=full_name, is_approved=False)
        session.add(user)
        await session.flush()
        return user


async def approve_user(tg_id: int) -> User | None:
    async with get_session() as session:
        result = await session.execute(select(User).where(User.tg_id == tg_id))
        user = result.scalar_one_or_none()
        if user:
            user.is_approved = True
            await session.flush()
        return user


async def get_pending_users() -> list[User]:
    """Users who registered but haven't been approved yet."""
    async with get_session() as session:
        result = await session.execute(
            select(User)
            .where(User.is_approved == False)  # noqa: E712
            .order_by(User.id)
        )
        return list(result.scalars().all())


async def search_users(query: str) -> list[User]:
    """Search by @username or full_name (case-insensitive, partial match)."""
    q = query.lstrip("@").lower().strip()
    async with get_session() as session:
        result = await session.execute(select(User))
        all_users = list(result.scalars().all())
    matches: list[User] = []
    seen_ids: set[int] = set()
    for user in all_users:
        matched = (user.username and q in user.username.lower()) or (
            q in user.full_name.lower()
        )
        if matched and user.id not in seen_ids:
            matches.append(user)
            seen_ids.add(user.id)
    return matches


# ---------------------------------------------------------------------------
# Locations
# ---------------------------------------------------------------------------


async def create_location(name: str, address: str | None = None) -> Location:
    async with get_session() as session:
        loc = Location(name=name, address=address)
        session.add(loc)
        await session.flush()
        return loc


async def get_all_locations() -> list[Location]:
    async with get_session() as session:
        result = await session.execute(select(Location).order_by(Location.name))
        return list(result.scalars().all())


async def get_location_by_id(loc_id: int) -> Location | None:
    async with get_session() as session:
        result = await session.execute(select(Location).where(Location.id == loc_id))
        return result.scalar_one_or_none()


# ---------------------------------------------------------------------------
# Training sessions
# ---------------------------------------------------------------------------


async def create_session(
    location_id: int,
    dt: datetime,
    trainer: str | None,
    max_participants: int,
    description: str | None,
) -> TrainingSession:
    async with get_session() as session:
        ts = TrainingSession(
            location_id=location_id,
            dt=dt,
            trainer=trainer,
            max_participants=max_participants,
            description=description,
        )
        session.add(ts)
        await session.flush()
        return ts


async def get_sessions_for_location(location_id: int) -> list[TrainingSession]:
    """All sessions for a location ordered by datetime (past + future)."""
    async with get_session() as session:
        result = await session.execute(
            select(TrainingSession)
            .options(selectinload(TrainingSession.location))
            .where(TrainingSession.location_id == location_id)
            .order_by(TrainingSession.dt)
        )
        return list(result.scalars().all())


async def get_upcoming_sessions_for_location(
    location_id: int, after: datetime, limit: int = 10
) -> list[TrainingSession]:
    """Future sessions for a location starting from `after`, up to `limit`."""
    async with get_session() as session:
        result = await session.execute(
            select(TrainingSession)
            .options(selectinload(TrainingSession.location))
            .where(
                TrainingSession.location_id == location_id,
                TrainingSession.dt >= after,
            )
            .order_by(TrainingSession.dt)
            .limit(limit)
        )
        return list(result.scalars().all())


async def get_sessions_in_range(
    start: datetime, end: datetime
) -> list[TrainingSession]:
    async with get_session() as session:
        result = await session.execute(
            select(TrainingSession)
            .options(selectinload(TrainingSession.location))
            .where(TrainingSession.dt >= start, TrainingSession.dt < end)
            .order_by(TrainingSession.dt)
        )
        return list(result.scalars().all())


async def get_session_by_id(session_id: int) -> TrainingSession | None:
    async with get_session() as db_session:
        result = await db_session.execute(
            select(TrainingSession)
            .options(selectinload(TrainingSession.location))
            .where(TrainingSession.id == session_id)
        )
        return result.scalar_one_or_none()


async def get_sessions_around_time(target: datetime, window_minutes: int = 5) -> list[TrainingSession]:
    start = target - timedelta(minutes=window_minutes)
    end = target + timedelta(minutes=window_minutes)
    async with get_session() as session:
        result = await session.execute(
            select(TrainingSession)
            .options(
                selectinload(TrainingSession.location),
                selectinload(TrainingSession.bookings).selectinload(Booking.user),
            )
            .where(TrainingSession.dt >= start, TrainingSession.dt <= end)
        )
        return list(result.scalars().all())


async def count_bookings_for_session(session_id: int) -> int:
    """Return total booked spots (sum of quantities) for a session."""
    async with get_session() as session:
        result = await session.execute(
            select(func.coalesce(func.sum(Booking.quantity), 0)).where(
                Booking.session_id == session_id
            )
        )
        return int(result.scalar() or 0)


# ---------------------------------------------------------------------------
# Bookings
# ---------------------------------------------------------------------------


async def create_booking(
    user_id: int, session_id: int, quantity: int = 1
) -> Booking | None:
    """
    Create or update a booking with the given quantity.
    If the user already has a booking for this session, adds to their quantity.
    Returns None if the session doesn't have enough free spots.
    """
    async with get_session() as session:
        ts_result = await session.execute(
            select(TrainingSession).where(TrainingSession.id == session_id)
        )
        ts = ts_result.scalar_one_or_none()
        if ts is None:
            return None

        # Count already-booked spots (sum of all quantities for this session)
        total_result = await session.execute(
            select(func.coalesce(func.sum(Booking.quantity), 0)).where(
                Booking.session_id == session_id
            )
        )
        total_booked = int(total_result.scalar() or 0)
        if total_booked + quantity > ts.max_participants:
            return None

        # Check if user already has a booking → increase quantity
        existing_result = await session.execute(
            select(Booking).where(
                Booking.user_id == user_id, Booking.session_id == session_id
            )
        )
        existing = existing_result.scalar_one_or_none()
        if existing is not None:
            existing.quantity += quantity
            await session.flush()
            return existing

        booking = Booking(user_id=user_id, session_id=session_id, quantity=quantity)
        session.add(booking)
        await session.flush()
        return booking


async def cancel_booking(
    user_id: int, session_id: int, quantity: int | None = None
) -> int:
    """Cancel `quantity` spots from a booking (or all if quantity is None).
    Returns the number of spots actually cancelled. Returns 0 if not found."""
    async with get_session() as session:
        result = await session.execute(
            select(Booking).where(
                Booking.user_id == user_id, Booking.session_id == session_id
            )
        )
        booking = result.scalar_one_or_none()
        if booking is None:
            return 0

        cancel_qty = quantity if quantity is not None else booking.quantity
        cancel_qty = min(cancel_qty, booking.quantity)  # clamp to booked amount

        if cancel_qty >= booking.quantity:
            await session.delete(booking)
        else:
            booking.quantity -= cancel_qty

        return cancel_qty


async def get_user_booking_for_session(
    user_id: int, session_id: int
) -> Booking | None:
    async with get_session() as session:
        result = await session.execute(
            select(Booking)
            .options(selectinload(Booking.session).selectinload(TrainingSession.location))
            .where(Booking.user_id == user_id, Booking.session_id == session_id)
        )
        return result.scalar_one_or_none()


async def get_user_bookings(user_id: int) -> list[Booking]:
    async with get_session() as session:
        result = await session.execute(
            select(Booking)
            .options(
                selectinload(Booking.session).selectinload(TrainingSession.location)
            )
            .where(Booking.user_id == user_id)
            .order_by(Booking.session_id)
        )
        return list(result.scalars().all())


async def get_session_bookings(session_id: int) -> list[Booking]:
    async with get_session() as session:
        result = await session.execute(
            select(Booking)
            .options(selectinload(Booking.user))
            .where(Booking.session_id == session_id)
        )
        return list(result.scalars().all())


async def mark_booking_notified(booking_id: int) -> None:
    async with get_session() as session:
        result = await session.execute(select(Booking).where(Booking.id == booking_id))
        booking = result.scalar_one_or_none()
        if booking:
            booking.notified = True


# ---------------------------------------------------------------------------
# Subscriptions
# ---------------------------------------------------------------------------


async def block_user(user_id: int) -> bool:
    """Set is_approved=False for the user. Returns True if the user was previously approved."""
    async with get_session() as session:
        result = await session.execute(select(User).where(User.id == user_id))
        user = result.scalar_one_or_none()
        if user is None or not user.is_approved:
            return False
        user.is_approved = False
        return True


async def cancel_subscription(user_id: int) -> bool:
    """Zero out all active subscriptions for the user. Returns True if any were found."""
    async with get_session() as session:
        result = await session.execute(
            select(Subscription).where(Subscription.user_id == user_id)
        )
        subs = list(result.scalars().all())
        changed = False
        for sub in subs:
            if sub.remaining > 0:
                sub.used_classes = sub.total_classes
                changed = True
        return changed


async def grant_subscription(
    user_id: int, classes: int, expires_at: datetime | None = None
) -> Subscription:
    """Add classes to an existing active subscription or create a new one."""
    async with get_session() as session:
        result = await session.execute(
            select(Subscription).where(Subscription.user_id == user_id)
        )
        subs = list(result.scalars().all())

        active = None
        for sub in subs:
            if sub.remaining > 0 and (
                sub.expires_at is None or sub.expires_at > datetime.now()
            ):
                active = sub
                break

        if active:
            active.total_classes += classes
        else:
            active = Subscription(
                user_id=user_id,
                total_classes=classes,
                used_classes=0,
                expires_at=expires_at,
            )
            session.add(active)

        await session.flush()
        return active


async def get_active_subscription(user_id: int) -> Subscription | None:
    async with get_session() as session:
        result = await session.execute(
            select(Subscription).where(Subscription.user_id == user_id)
        )
        subs = list(result.scalars().all())
        for sub in subs:
            if sub.remaining > 0 and (
                sub.expires_at is None or sub.expires_at > datetime.now()
            ):
                return sub
        return None


async def use_subscription_class(user_id: int) -> bool:
    """Deduct one class. Returns True if successful."""
    return await use_subscription_classes(user_id, 1)


async def use_subscription_classes(user_id: int, count: int) -> bool:
    """Deduct `count` classes from active subscription. Returns True if successful."""
    async with get_session() as session:
        result = await session.execute(
            select(Subscription).where(Subscription.user_id == user_id)
        )
        subs = list(result.scalars().all())
        for sub in subs:
            if sub.remaining >= count and (
                sub.expires_at is None or sub.expires_at > datetime.now()
            ):
                sub.used_classes += count
                return True
        return False


async def refund_subscription_class(user_id: int) -> bool:
    """Return one class to subscription (on booking cancellation)."""
    return await refund_subscription_classes(user_id, 1)


async def refund_subscription_classes(user_id: int, count: int) -> bool:
    """Return `count` classes to subscription. Returns True if refunded."""
    async with get_session() as session:
        result = await session.execute(
            select(Subscription).where(Subscription.user_id == user_id)
        )
        subs = list(result.scalars().all())
        for sub in subs:
            if sub.used_classes >= count:
                sub.used_classes -= count
                return True
            elif sub.used_classes > 0:
                sub.used_classes = 0  # refund whatever is left
                return True
        return False


# ---------------------------------------------------------------------------
# Notification config
# ---------------------------------------------------------------------------


async def get_notification_config() -> NotificationConfig:
    async with get_session() as session:
        result = await session.execute(select(NotificationConfig).limit(1))
        cfg = result.scalar_one_or_none()
        if cfg is None:
            cfg = NotificationConfig(enabled=True, hours_before=2, minutes_before=0)
            session.add(cfg)
            await session.flush()
        return cfg


async def update_notification_config(
    enabled: bool | None = None,
    hours_before: int | None = None,
    minutes_before: int | None = None,
) -> NotificationConfig:
    async with get_session() as session:
        result = await session.execute(select(NotificationConfig).limit(1))
        cfg = result.scalar_one_or_none()
        if cfg is None:
            cfg = NotificationConfig(enabled=True, hours_before=2, minutes_before=0)
            session.add(cfg)

        if enabled is not None:
            cfg.enabled = enabled
        if hours_before is not None:
            cfg.hours_before = hours_before
        if minutes_before is not None:
            cfg.minutes_before = minutes_before

        await session.flush()
        return cfg


# ---------------------------------------------------------------------------
# Subscription plans
# ---------------------------------------------------------------------------


async def create_subscription_plan(
    name: str,
    class_count: int,
    price: int,
    description: str | None = None,
) -> SubscriptionPlan:
    async with get_session() as session:
        plan = SubscriptionPlan(
            name=name,
            class_count=class_count,
            price=price,
            description=description,
            is_active=True,
        )
        session.add(plan)
        await session.flush()
        return plan


async def get_active_subscription_plans() -> list[SubscriptionPlan]:
    async with get_session() as session:
        result = await session.execute(
            select(SubscriptionPlan)
            .where(SubscriptionPlan.is_active == True)  # noqa: E712
            .order_by(SubscriptionPlan.class_count, SubscriptionPlan.price)
        )
        return list(result.scalars().all())


async def get_all_subscription_plans() -> list[SubscriptionPlan]:
    async with get_session() as session:
        result = await session.execute(
            select(SubscriptionPlan).order_by(SubscriptionPlan.class_count)
        )
        return list(result.scalars().all())


async def get_subscription_plan_by_id(plan_id: int) -> SubscriptionPlan | None:
    async with get_session() as session:
        result = await session.execute(
            select(SubscriptionPlan).where(SubscriptionPlan.id == plan_id)
        )
        return result.scalar_one_or_none()


async def toggle_subscription_plan(plan_id: int) -> SubscriptionPlan | None:
    async with get_session() as session:
        result = await session.execute(
            select(SubscriptionPlan).where(SubscriptionPlan.id == plan_id)
        )
        plan = result.scalar_one_or_none()
        if plan:
            plan.is_active = not plan.is_active
            await session.flush()
        return plan


# ---------------------------------------------------------------------------
# Payment requests
# ---------------------------------------------------------------------------

SINGLE_CLASS_TIMEOUT_H = 12
SUBSCRIPTION_TIMEOUT_H = 24


async def create_payment_request(
    user_id: int,
    plan_id: int,
    session_id: int | None,
    booking_id: int | None,
) -> PaymentRequest:
    async with get_session() as session:
        plan_result = await session.execute(
            select(SubscriptionPlan).where(SubscriptionPlan.id == plan_id)
        )
        plan = plan_result.scalar_one_or_none()
        timeout_h = (
            SINGLE_CLASS_TIMEOUT_H if (plan and plan.class_count == 1)
            else SUBSCRIPTION_TIMEOUT_H
        )
        req = PaymentRequest(
            user_id=user_id,
            plan_id=plan_id,
            session_id=session_id,
            booking_id=booking_id,
            status="pending",
            created_at=datetime.now(),
            expires_at=datetime.now() + timedelta(hours=timeout_h),
        )
        session.add(req)
        await session.flush()
        return req


async def get_payment_request_by_id(req_id: int) -> PaymentRequest | None:
    async with get_session() as session:
        result = await session.execute(
            select(PaymentRequest)
            .options(
                selectinload(PaymentRequest.user),
                selectinload(PaymentRequest.plan),
                selectinload(PaymentRequest.session).selectinload(
                    TrainingSession.location
                ),
            )
            .where(PaymentRequest.id == req_id)
        )
        return result.scalar_one_or_none()


async def set_payment_request_admin_message(
    req_id: int, admin_chat_id: int, admin_message_id: int
) -> None:
    async with get_session() as session:
        result = await session.execute(
            select(PaymentRequest).where(PaymentRequest.id == req_id)
        )
        req = result.scalar_one_or_none()
        if req and req.admin_chat_id is None:
            req.admin_chat_id = admin_chat_id
            req.admin_message_id = admin_message_id


async def confirm_payment_request(req_id: int) -> PaymentRequest | None:
    async with get_session() as session:
        result = await session.execute(
            select(PaymentRequest)
            .options(
                selectinload(PaymentRequest.user),
                selectinload(PaymentRequest.plan),
                selectinload(PaymentRequest.session).selectinload(
                    TrainingSession.location
                ),
            )
            .where(PaymentRequest.id == req_id)
        )
        req = result.scalar_one_or_none()
        if req and req.status == "pending":
            req.status = "confirmed"
            await session.flush()
        return req


async def reject_payment_request(req_id: int) -> PaymentRequest | None:
    async with get_session() as session:
        result = await session.execute(
            select(PaymentRequest)
            .options(
                selectinload(PaymentRequest.user),
                selectinload(PaymentRequest.plan),
                selectinload(PaymentRequest.session).selectinload(
                    TrainingSession.location
                ),
            )
            .where(PaymentRequest.id == req_id)
        )
        req = result.scalar_one_or_none()
        if req and req.status == "pending":
            req.status = "rejected"
            await session.flush()
        return req


async def get_expired_pending_requests() -> list[PaymentRequest]:
    async with get_session() as session:
        result = await session.execute(
            select(PaymentRequest)
            .options(
                selectinload(PaymentRequest.user),
                selectinload(PaymentRequest.plan),
            )
            .where(
                PaymentRequest.status == "pending",
                PaymentRequest.expires_at <= datetime.now(),
            )
        )
        return list(result.scalars().all())


async def expire_payment_request(req_id: int) -> None:
    async with get_session() as session:
        result = await session.execute(
            select(PaymentRequest).where(PaymentRequest.id == req_id)
        )
        req = result.scalar_one_or_none()
        if req and req.status == "pending":
            req.status = "expired"


async def cancel_booking_by_id(booking_id: int) -> None:
    """Cancel a booking directly by its ID."""
    async with get_session() as session:
        result = await session.execute(
            select(Booking).where(Booking.id == booking_id)
        )
        booking = result.scalar_one_or_none()
        if booking:
            await session.delete(booking)
