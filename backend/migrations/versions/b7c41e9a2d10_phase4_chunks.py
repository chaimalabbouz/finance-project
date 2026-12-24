"""Phase 4 : ajoute la table chunks. Aucune table existante n'est modifiée.

Revision ID: b7c41e9a2d10
Revises: f3a1d0c5e722
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "b7c41e9a2d10"
down_revision = "f3a1d0c5e722"
branch_labels = None
depends_on = None


def upgrade() -> None:
    uuid = postgresql.UUID(as_uuid=True)
    op.create_table(
        "chunks",
        sa.Column("id", uuid, primary_key=True),
        sa.Column("run_id", uuid, sa.ForeignKey("processing_runs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("filing_id", uuid, sa.ForeignKey("filings.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("document_id", uuid, sa.ForeignKey("documents.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("section", sa.Text()),
        sa.Column("title", sa.Text()),
        sa.Column("context", sa.Text(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("metadata", postgresql.JSONB(), nullable=False),
        sa.Column("chunker", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("kind IN ('text', 'table', 'image')", name="ck_chunks_kind"),
        sa.UniqueConstraint("document_id", "position", name="uq_chunks_document_position"),
    )
    op.create_index("ix_chunks_filing_id", "chunks", ["filing_id"])
    op.create_index("ix_chunks_run_id", "chunks", ["run_id"])


def downgrade() -> None:
    op.drop_table("chunks")
