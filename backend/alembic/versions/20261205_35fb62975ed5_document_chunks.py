"""document chunks

Revision ID: 35fb62975ed5
Revises: bb34b5f46dd4
Create Date: 2026-12-05 21:35:29.032695

"""

from collections.abc import Sequence

import fastapi_users_db_sqlalchemy.generics  # noqa: F401  (GUID / TIMESTAMPAware column types)
import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "35fb62975ed5"
down_revision: str | Sequence[str] | None = "bb34b5f46dd4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "document_chunks",
        sa.Column("id", fastapi_users_db_sqlalchemy.generics.GUID(), nullable=False),
        sa.Column("document_pk", fastapi_users_db_sqlalchemy.generics.GUID(), nullable=False),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("page", sa.Integer(), nullable=True),
        sa.Column("section", sa.String(length=500), nullable=True),
        sa.Column("char_count", sa.Integer(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("s3_key", sa.String(length=500), nullable=True),
        sa.Column("kb_status", sa.String(length=40), nullable=True),
        sa.Column("kb_status_reason", sa.Text(), nullable=True),
        sa.Column(
            "created_at", fastapi_users_db_sqlalchemy.generics.TIMESTAMPAware(timezone=True), nullable=False
        ),
        sa.ForeignKeyConstraint(["document_pk"], ["documents.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("document_pk", "chunk_index", name="uq_document_chunks_document_index"),
    )
    with op.batch_alter_table("document_chunks", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_document_chunks_document_pk"), ["document_pk"], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table("document_chunks", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_document_chunks_document_pk"))

    op.drop_table("document_chunks")
