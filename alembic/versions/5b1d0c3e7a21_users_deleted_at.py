"""users deleted_at (deleted accounts, GDPR)

Revision ID: 5b1d0c3e7a21
Revises: 22a49bfca2ee
Create Date: 2026-12-12 21:30:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "5b1d0c3e7a21"
down_revision: str | Sequence[str] | None = "22a49bfca2ee"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column("users", sa.Column("deleted_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("users", "deleted_at")
