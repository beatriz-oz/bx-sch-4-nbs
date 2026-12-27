"""extra charms

Revision ID: 9b3c5d7e1f24
Revises: 7a4d2e9c6f10
Create Date: 2026-12-27 14:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "9b3c5d7e1f24"
down_revision: str | Sequence[str] | None = "7a4d2e9c6f10"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    # The number was never saved before: the appointments already completed start with 0.
    op.add_column("appointments", sa.Column("extra_charms", sa.Integer(), nullable=False, server_default="0"))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("appointments", "extra_charms")
