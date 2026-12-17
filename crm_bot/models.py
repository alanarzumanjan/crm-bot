"""Database schema. Migrations in migrations/versions are the source of truth;
these models mirror them for use in code."""

from datetime import date, datetime, time
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    Numeric,
    SmallInteger,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ExcludeConstraint, TIMESTAMP
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

LANGUAGES = ("lv", "ru", "en")

ACTIVE = "active"
CANCELED_BY_CLIENT = "canceled_by_client"
CANCELED_BY_MASTER = "canceled_by_master"
BOOKING_STATUSES = (ACTIVE, CANCELED_BY_CLIENT, CANCELED_BY_MASTER)

REMINDER_KINDS = ("24h", "2h")

TZ = TIMESTAMP(timezone=True)


class Base(DeclarativeBase):
    pass


class Client(Base):
    __tablename__ = "clients"
    __table_args__ = (
        CheckConstraint("language IN ('lv', 'ru', 'en')", name="language_known"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    # None for clients the master booked by phone
    telegram_id: Mapped[int | None] = mapped_column(BigInteger, unique=True)
    name: Mapped[str | None] = mapped_column(Text)
    phone: Mapped[str | None] = mapped_column(String(32))
    language: Mapped[str] = mapped_column(String(2), server_default="en")
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())


class Service(Base):
    __tablename__ = "services"
    __table_args__ = (
        CheckConstraint("duration_min > 0", name="duration_positive"),
        CheckConstraint("price >= 0", name="price_not_negative"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    name_lv: Mapped[str] = mapped_column(Text)
    name_ru: Mapped[str] = mapped_column(Text)
    name_en: Mapped[str] = mapped_column(Text)
    duration_min: Mapped[int]
    price: Mapped[Decimal] = mapped_column(Numeric(8, 2))
    active: Mapped[bool] = mapped_column(server_default=text("true"))

    def name(self, language: str) -> str:
        return getattr(self, f"name_{language}", self.name_lv)


class WorkingHours(Base):
    """One working interval per weekday (0 = Monday) with an optional break.
    No row means a day off."""

    __tablename__ = "working_hours"
    __table_args__ = (
        CheckConstraint("weekday BETWEEN 0 AND 6", name="weekday_range"),
        CheckConstraint("start_time < end_time", name="start_before_end"),
        CheckConstraint(
            "(break_start IS NULL AND break_end IS NULL) OR "
            "(start_time <= break_start AND break_start < break_end AND break_end <= end_time)",
            name="break_inside_hours",
        ),
    )

    weekday: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    start_time: Mapped[time]
    end_time: Mapped[time]
    break_start: Mapped[time | None]
    break_end: Mapped[time | None]


class DayOff(Base):
    __tablename__ = "day_off"
    __table_args__ = (CheckConstraint("date_from <= date_to", name="from_before_to"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    date_from: Mapped[date]
    date_to: Mapped[date]
    note: Mapped[str | None] = mapped_column(Text)


class Booking(Base):
    __tablename__ = "bookings"
    __table_args__ = (
        CheckConstraint("starts_at < ends_at", name="starts_before_ends"),
        CheckConstraint(
            "status IN ('active', 'canceled_by_client', 'canceled_by_master')",
            name="status_known",
        ),
        CheckConstraint("source IN ('client', 'master')", name="source_known"),
        # Two active bookings can never overlap, even under concurrent inserts.
        ExcludeConstraint(
            (text("tstzrange(starts_at, ends_at, '[)')"), "&&"),
            name="no_overlap",
            using="gist",
            where=text("status = 'active'"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    client_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("clients.id", ondelete="CASCADE"), index=True
    )
    service_id: Mapped[int] = mapped_column(ForeignKey("services.id", ondelete="RESTRICT"))
    starts_at: Mapped[datetime] = mapped_column(TZ, index=True)
    ends_at: Mapped[datetime] = mapped_column(TZ)
    status: Mapped[str] = mapped_column(String(24), server_default=ACTIVE)
    # who made it: the client in the bot or the master by hand
    source: Mapped[str] = mapped_column(String(8), server_default="client")
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())


class Block(Base):
    """Time the master is not available: a lunch, an errand, a walk-in."""

    __tablename__ = "blocks"
    __table_args__ = (CheckConstraint("starts_at < ends_at", name="block_starts_before_ends"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    starts_at: Mapped[datetime] = mapped_column(TZ, index=True)
    ends_at: Mapped[datetime] = mapped_column(TZ)
    note: Mapped[str | None] = mapped_column(Text)


class Reminder(Base):
    """A row means the reminder was sent; the primary key stops duplicates."""

    __tablename__ = "reminders"
    __table_args__ = (CheckConstraint("kind IN ('24h', '2h')", name="kind_known"),)

    booking_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("bookings.id", ondelete="CASCADE"), primary_key=True
    )
    kind: Mapped[str] = mapped_column(String(4), primary_key=True)
    sent_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())
