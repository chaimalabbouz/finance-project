"""Phase 5 : suivi des questions et des tokens. Ajoute aussi un index sur financial_facts, sans changer ses données.

Revision ID: c3d58f21b604
Revises: b7c41e9a2d10
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "c3d58f21b604"
down_revision = "b7c41e9a2d10"
branch_labels = None
depends_on = None


def upgrade() -> None:
    now = {"server_default": sa.func.now(), "nullable": False}
    op.create_table(
        "chat_questions",
        sa.Column("id", postgresql.UUID(), primary_key=True),
        sa.Column("user_id", sa.String(100), nullable=False),
        sa.Column("conversation_id", sa.String(100)),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("answer", sa.Text(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("llm_calls", sa.Integer(), nullable=False),
        sa.Column("input_tokens", sa.Integer(), nullable=False),
        sa.Column("output_tokens", sa.Integer(), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column("details", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), **now),
    )
    op.create_index("ix_chat_questions_user_date", "chat_questions", ["user_id", "created_at"])
    op.create_table(
        "llm_calls",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("question_id", postgresql.UUID(), sa.ForeignKey("chat_questions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.String(100), nullable=False),
        sa.Column("agent", sa.String(30), nullable=False),
        sa.Column("provider", sa.String(30), nullable=False),
        sa.Column("model", sa.String(100), nullable=False),
        sa.Column("input_tokens", sa.Integer(), nullable=False),
        sa.Column("output_tokens", sa.Integer(), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(100), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), **now),
    )
    op.create_index("ix_llm_calls_question", "llm_calls", ["question_id"])
    op.create_index("ix_llm_calls_user_date", "llm_calls", ["user_id", "created_at"])
    op.create_index("ix_financial_facts_run_concept", "financial_facts", ["run_id", "concept_name"], if_not_exists=True)


def downgrade() -> None:
    op.drop_index("ix_financial_facts_run_concept", "financial_facts", if_exists=True)
    op.drop_table("llm_calls")
    op.drop_table("chat_questions")
