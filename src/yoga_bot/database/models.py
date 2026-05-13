from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    tg_id: Mapped[int] = mapped_column(BigInteger, unique=True, nullable=False, index=True)
    username: Mapped[str | None] = mapped_column(String(64), nullable=True)
    full_name: Mapped[str] = mapped_column(String(128), nullable=False)
    is_approved: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="0"
    )

    bookings: Mapped[list[Booking]] = relationship("Booking", back_populates="user")
    subscriptions: Mapped[list[Subscription]] = relationship(
        "Subscription", back_populates="user"
    )

    def __repr__(self) -> str:
        return f"<User tg_id={self.tg_id} name={self.full_name!r}>"


class Location(Base):
    __tablename__ = "locations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    address: Mapped[str | None] = mapped_column(String(256), nullable=True)

    sessions: Mapped[list[TrainingSession]] = relationship(
        "TrainingSession", back_populates="location"
    )

    def __repr__(self) -> str:
        return f"<Location id={self.id} name={self.name!r}>"


class TrainingSession(Base):
    __tablename__ = "training_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    location_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("locations.id"), nullable=False
    )
    dt: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    trainer: Mapped[str | None] = mapped_column(String(128), nullable=True)
    max_participants: Mapped[int] = mapped_column(Integer, nullable=False, default=20)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)

    location: Mapped[Location] = relationship("Location", back_populates="sessions")
    bookings: Mapped[list[Booking]] = relationship(
        "Booking", back_populates="session", cascade="all, delete-orphan"
    )

    def __repr__(self) -> str:
        return f"<TrainingSession id={self.id} dt={self.dt}>"


class Booking(Base):
    __tablename__ = "bookings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id"), nullable=False
    )
    session_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("training_sessions.id"), nullable=False
    )
    quantity: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=datetime.utcnow
    )
    notified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    user: Mapped[User] = relationship("User", back_populates="bookings")
    session: Mapped[TrainingSession] = relationship(
        "TrainingSession", back_populates="bookings"
    )

    def __repr__(self) -> str:
        return f"<Booking id={self.id} user_id={self.user_id} session_id={self.session_id}>"


class Subscription(Base):
    __tablename__ = "subscriptions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id"), nullable=False
    )
    total_classes: Mapped[int] = mapped_column(Integer, nullable=False)
    used_classes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    user: Mapped[User] = relationship("User", back_populates="subscriptions")

    @property
    def remaining(self) -> int:
        return self.total_classes - self.used_classes

    def __repr__(self) -> str:
        return (
            f"<Subscription id={self.id} user_id={self.user_id} "
            f"remaining={self.remaining}>"
        )


class NotificationConfig(Base):
    __tablename__ = "notification_config"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    hours_before: Mapped[int] = mapped_column(Integer, nullable=False, default=2)
    minutes_before: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    def __repr__(self) -> str:
        return (
            f"<NotificationConfig enabled={self.enabled} "
            f"before={self.hours_before}h{self.minutes_before}m>"
        )


class SubscriptionPlan(Base):
    """Admin-configurable tariff plans available for purchase."""

    __tablename__ = "subscription_plans"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    class_count: Mapped[int] = mapped_column(Integer, nullable=False)
    price: Mapped[int] = mapped_column(Integer, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    payment_requests: Mapped[list[PaymentRequest]] = relationship(
        "PaymentRequest", back_populates="plan"
    )

    def __repr__(self) -> str:
        return (
            f"<SubscriptionPlan id={self.id} name={self.name!r} "
            f"count={self.class_count} price={self.price}>"
        )


class PaymentRequest(Base):
    """Pending / processed payment requests from users."""

    __tablename__ = "payment_requests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id"), nullable=False
    )
    plan_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("subscription_plans.id"), nullable=False
    )
    session_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("training_sessions.id"), nullable=True
    )
    booking_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # pending / confirmed / rejected / expired
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=datetime.now
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    # Telegram message sent to admin for this request
    admin_chat_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    admin_message_id: Mapped[int | None] = mapped_column(Integer, nullable=True)

    user: Mapped[User] = relationship("User")
    plan: Mapped[SubscriptionPlan] = relationship(
        "SubscriptionPlan", back_populates="payment_requests"
    )
    session: Mapped[TrainingSession | None] = relationship("TrainingSession")

    def __repr__(self) -> str:
        return (
            f"<PaymentRequest id={self.id} user_id={self.user_id} "
            f"status={self.status!r}>"
        )
