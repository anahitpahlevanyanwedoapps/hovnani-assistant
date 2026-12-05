"""message analysis, confidence, asked_fact and quick_replies

Revision ID: 3c1f7a9e2b4d
Revises: 906782dc71e5
Create Date: 2026-12-05 12:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "3c1f7a9e2b4d"
down_revision: str | Sequence[str] | None = "906782dc71e5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table("message", schema=None) as batch_op:
        batch_op.add_column(sa.Column("analysis", sa.JSON(), nullable=True))
        batch_op.add_column(sa.Column("confidence", sa.String(length=8), nullable=True))
        batch_op.add_column(sa.Column("asked_fact", sa.String(length=16), nullable=True))
        batch_op.add_column(sa.Column("quick_replies", sa.JSON(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table("message", schema=None) as batch_op:
        batch_op.drop_column("quick_replies")
        batch_op.drop_column("asked_fact")
        batch_op.drop_column("confidence")
        batch_op.drop_column("analysis")
