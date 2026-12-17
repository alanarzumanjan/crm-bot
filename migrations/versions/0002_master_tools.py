"""Master tools: breaks in working hours, blocked time, bookings made by the master.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-17
"""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

TZ = sa.TIMESTAMP(timezone=True)


def upgrade() -> None:
    # clients booked by the master by phone have no Telegram account
    op.alter_column("clients", "telegram_id", nullable=True)

    op.add_column("working_hours", sa.Column("break_start", sa.Time))
    op.add_column("working_hours", sa.Column("break_end", sa.Time))
    op.create_check_constraint(
        "break_inside_hours",
        "working_hours",
        "(break_start IS NULL AND break_end IS NULL) OR "
        "(start_time <= break_start AND break_start < break_end AND break_end <= end_time)",
    )

    op.add_column(
        "bookings",
        sa.Column("source", sa.String(8), nullable=False, server_default="client"),
    )
    op.create_check_constraint("source_known", "bookings", "source IN ('client', 'master')")

    op.create_table(
        "blocks",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("starts_at", TZ, nullable=False),
        sa.Column("ends_at", TZ, nullable=False),
        sa.Column("note", sa.Text),
        sa.CheckConstraint("starts_at < ends_at", name="block_starts_before_ends"),
    )
    op.create_index("ix_blocks_starts_at", "blocks", ["starts_at"])


def downgrade() -> None:
    op.drop_index("ix_blocks_starts_at", table_name="blocks")
    op.drop_table("blocks")
    op.drop_constraint("source_known", "bookings", type_="check")
    op.drop_column("bookings", "source")
    op.drop_constraint("break_inside_hours", "working_hours", type_="check")
    op.drop_column("working_hours", "break_end")
    op.drop_column("working_hours", "break_start")
    op.execute("DELETE FROM clients WHERE telegram_id IS NULL")
    op.alter_column("clients", "telegram_id", nullable=False)
