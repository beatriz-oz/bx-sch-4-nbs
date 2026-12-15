"""late cancellation refund

Revision ID: 5c1e7a9d3b42
Revises: 5b1d0c3e7a21
Create Date: 2026-12-15 15:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "5c1e7a9d3b42"
down_revision: str | Sequence[str] | None = "5b1d0c3e7a21"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    # The appointments already booked start without the permission.
    op.add_column(
        "appointments",
        sa.Column("late_cancellation_refund", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("appointments", "late_cancellation_refund")
