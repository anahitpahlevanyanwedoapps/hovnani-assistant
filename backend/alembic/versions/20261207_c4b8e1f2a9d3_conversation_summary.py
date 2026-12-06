"""conversation summary of the oldest messages

Revision ID: c4b8e1f2a9d3
Revises: 7d2e4c9a1f36
Create Date: 2026-12-07 10:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c4b8e1f2a9d3"
down_revision: str | Sequence[str] | None = "7d2e4c9a1f36"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table("conversation", schema=None) as batch_op:
        batch_op.add_column(sa.Column("summary", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("summary_count", sa.Integer(), server_default="0", nullable=False))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table("conversation", schema=None) as batch_op:
        batch_op.drop_column("summary_count")
        batch_op.drop_column("summary")
