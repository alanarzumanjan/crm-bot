"""Initial schema: clients, services, working hours, days off, bookings, reminders.

Revision ID: 0001
Revises:
Create Date: 2026-12-17
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ExcludeConstraint

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

TZ = sa.TIMESTAMP(timezone=True)


def upgrade() -> None:
    # btree_gist is needed for the exclusion constraint on bookings.
    op.execute("CREATE EXTENSION IF NOT EXISTS btree_gist")

    op.create_table(
        "clients",
        sa.Column("id", sa.BigInteger, primary_key=True),
        sa.Column("telegram_id", sa.BigInteger, nullable=False, unique=True),
        sa.Column("name", sa.Text),
        sa.Column("phone", sa.String(32)),
        sa.Column("language", sa.String(2), nullable=False, server_default="en"),
        sa.Column("created_at", TZ, nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("language IN ('lv', 'ru', 'en')", name="language_known"),
    )

    op.create_table(
        "services",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("name_lv", sa.Text, nullable=False),
        sa.Column("name_ru", sa.Text, nullable=False),
        sa.Column("name_en", sa.Text, nullable=False),
        sa.Column("duration_min", sa.Integer, nullable=False),
        sa.Column("price", sa.Numeric(8, 2), nullable=False),
        sa.Column("active", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.CheckConstraint("duration_min > 0", name="duration_positive"),
        sa.CheckConstraint("price >= 0", name="price_not_negative"),
    )

    op.create_table(
        "working_hours",
        sa.Column("weekday", sa.SmallInteger, primary_key=True, autoincrement=False),
        sa.Column("start_time", sa.Time, nullable=False),
        sa.Column("end_time", sa.Time, nullable=False),
        sa.CheckConstraint("weekday BETWEEN 0 AND 6", name="weekday_range"),
        sa.CheckConstraint("start_time < end_time", name="start_before_end"),
    )

    op.create_table(
        "day_off",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("date_from", sa.Date, nullable=False),
        sa.Column("date_to", sa.Date, nullable=False),
        sa.Column("note", sa.Text),
        sa.CheckConstraint("date_from <= date_to", name="from_before_to"),
    )

    op.create_table(
        "bookings",
        sa.Column("id", sa.BigInteger, primary_key=True),
        sa.Column(
            "client_id",
            sa.BigInteger,
            sa.ForeignKey("clients.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "service_id",
            sa.Integer,
            sa.ForeignKey("services.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("starts_at", TZ, nullable=False),
        sa.Column("ends_at", TZ, nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="active"),
        sa.Column("created_at", TZ, nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("starts_at < ends_at", name="starts_before_ends"),
        sa.CheckConstraint(
            "status IN ('active', 'canceled_by_client', 'canceled_by_master')",
            name="status_known",
        ),
        ExcludeConstraint(
            (sa.text("tstzrange(starts_at, ends_at, '[)')"), "&&"),
            name="no_overlap",
            using="gist",
            where=sa.text("status = 'active'"),
        ),
    )
    op.create_index("ix_bookings_client_id", "bookings", ["client_id"])
    op.create_index("ix_bookings_starts_at", "bookings", ["starts_at"])

    op.create_table(
        "reminders",
        sa.Column(
            "booking_id",
            sa.BigInteger,
            sa.ForeignKey("bookings.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("kind", sa.String(4), primary_key=True),
        sa.Column("sent_at", TZ, nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("kind IN ('24h', '2h')", name="kind_known"),
    )


def downgrade() -> None:
    op.drop_table("reminders")
    op.drop_index("ix_bookings_starts_at", table_name="bookings")
    op.drop_index("ix_bookings_client_id", table_name="bookings")
    op.drop_table("bookings")
    op.drop_table("day_off")
    op.drop_table("working_hours")
    op.drop_table("services")
    op.drop_table("clients")
