"""user_memory: the child's age remembered across conversations

Revision ID: 7d2e4c9a1f36
Revises: 35fb62975ed5
Create Date: 2026-12-05 18:00:00.000000

"""

from collections.abc import Sequence

import fastapi_users_db_sqlalchemy.generics  # noqa: F401  (GUID / TIMESTAMPAware column types)
import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "7d2e4c9a1f36"
down_revision: str | Sequence[str] | None = "35fb62975ed5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "user_memory",
        sa.Column("user_id", fastapi_users_db_sqlalchemy.generics.GUID(), nullable=False),
        sa.Column("child_age", sa.Float(), nullable=True),
        sa.Column("age_group", sa.String(length=16), nullable=True),
        sa.Column("age_range", sa.String(length=8), nullable=True),
        sa.Column(
            "updated_at", fastapi_users_db_sqlalchemy.generics.TIMESTAMPAware(timezone=True), nullable=False
        ),
        sa.ForeignKeyConstraint(["user_id"], ["user.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("user_id"),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table("user_memory")
