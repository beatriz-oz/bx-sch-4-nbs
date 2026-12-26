"""expense notes and removal requests

Revision ID: 7a4d2e9c6f10
Revises: 5c1e7a9d3b42
Create Date: 2026-12-26 18:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "7a4d2e9c6f10"
down_revision: str | Sequence[str] | None = "5c1e7a9d3b42"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column("expenses", sa.Column("notes", sa.Text(), nullable=True))
    op.create_table(
        "removal_requests",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column(
            "status",
            sa.Enum("PENDING", "SCHEDULED", "DISMISSED", name="removalrequeststatus"),
            nullable=False,
        ),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("appointment_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("closed_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["appointment_id"], ["appointments.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_removal_requests_status"), "removal_requests", ["status"], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    # What was written would be lost: refuse instead of deleting it in silence.
    connection = op.get_bind()
    requests = connection.execute(sa.text("SELECT COUNT(*) FROM removal_requests")).scalar_one()
    notes = connection.execute(sa.text("SELECT COUNT(*) FROM expenses WHERE notes IS NOT NULL")).scalar_one()
    if requests or notes:
        raise RuntimeError(f"There are {requests} removal request(s) and {notes} expense note(s): handle them first.")

    op.drop_table("removal_requests")
    op.drop_column("expenses", "notes")
