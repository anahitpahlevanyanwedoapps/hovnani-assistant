"""review flags and message feedback

Revision ID: 906782dc71e5
Revises: b975384937cb
Create Date: 2026-11-23 22:43:34.890904

"""

from collections.abc import Sequence

import fastapi_users_db_sqlalchemy.generics
import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "906782dc71e5"
down_revision: str | Sequence[str] | None = "b975384937cb"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

GUID = fastapi_users_db_sqlalchemy.generics.GUID
TIMESTAMP = fastapi_users_db_sqlalchemy.generics.TIMESTAMPAware


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "message_feedback",
        sa.Column("id", GUID(), nullable=False),
        sa.Column("message_id", GUID(), nullable=False),
        sa.Column("user_id", GUID(), nullable=False),
        sa.Column("rating", sa.String(length=8), nullable=False),
        sa.Column("comment", sa.String(length=500), nullable=True),
        sa.Column("created_at", TIMESTAMP(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["message_id"], ["message.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["user.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("message_id", "user_id", name="uq_message_feedback_message_user"),
    )
    with op.batch_alter_table("message_feedback", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_message_feedback_message_id"), ["message_id"], unique=False)

    with op.batch_alter_table("message", schema=None) as batch_op:
        batch_op.add_column(sa.Column("collection", sa.String(length=40), nullable=True))
        batch_op.add_column(sa.Column("review_flags", sa.JSON(), server_default="[]", nullable=False))
        batch_op.add_column(
            sa.Column("needs_review", sa.Boolean(), server_default=sa.text("0"), nullable=False)
        )
        batch_op.add_column(sa.Column("reviewed_at", TIMESTAMP(timezone=True), nullable=True))
        batch_op.add_column(sa.Column("reviewed_by", GUID(), nullable=True))
        batch_op.add_column(sa.Column("review_note", sa.Text(), nullable=True))
        batch_op.create_index(batch_op.f("ix_message_needs_review"), ["needs_review"], unique=False)
        batch_op.create_foreign_key(
            "fk_message_reviewed_by_user", "user", ["reviewed_by"], ["id"], ondelete="SET NULL"
        )


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table("message", schema=None) as batch_op:
        batch_op.drop_constraint("fk_message_reviewed_by_user", type_="foreignkey")
        batch_op.drop_index(batch_op.f("ix_message_needs_review"))
        batch_op.drop_column("review_note")
        batch_op.drop_column("reviewed_by")
        batch_op.drop_column("reviewed_at")
        batch_op.drop_column("needs_review")
        batch_op.drop_column("review_flags")
        batch_op.drop_column("collection")

    with op.batch_alter_table("message_feedback", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_message_feedback_message_id"))

    op.drop_table("message_feedback")
