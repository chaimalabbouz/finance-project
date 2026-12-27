"""Phase 6 : comptes et discussions. Ajoute 5 tables et le compte PostgreSQL de l'API. Aucune donnée n'est effacée.

Revision ID: d4e69a32c715
Revises: c3d58f21b604
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.core.config import settings

revision = "d4e69a32c715"
down_revision = "c3d58f21b604"
branch_labels = None
depends_on = None

PRIVATE = ("conversations", "messages")
READ_ONLY = ("companies", "filings", "documents", "processing_runs", "processed_documents", "financial_tables", "financial_table_rows",
             "financial_facts", "document_images", "chunks")


def quoted_role() -> str:
    return op.get_bind().dialect.identifier_preparer.quote_identifier(settings.api_database_user)


def upgrade() -> None:
    uuid, moment = postgresql.UUID(as_uuid=True), sa.DateTime(timezone=True)
    now = {"server_default": sa.func.now(), "nullable": False}
    op.create_table(
        "users",
        sa.Column("id", uuid, primary_key=True),
        sa.Column("email", sa.String(320), nullable=False),
        sa.Column("display_name", sa.String(80), nullable=False),
        sa.Column("password_hash", sa.String(255), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("created_at", moment, **now),
        sa.Column("updated_at", moment, **now),
        sa.UniqueConstraint("email", name="uq_users_email"),
    )
    op.create_table(
        "refresh_tokens",
        sa.Column("id", uuid, primary_key=True),
        sa.Column("user_id", uuid, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("family_id", uuid, nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column("created_at", moment, nullable=False),
        sa.Column("expires_at", moment, nullable=False),
        sa.Column("used_at", moment),
        sa.Column("revoked_at", moment),
        sa.UniqueConstraint("token_hash", name="uq_refresh_tokens_token_hash"),
    )
    op.create_index("ix_refresh_tokens_user_id", "refresh_tokens", ["user_id"])
    op.create_index("ix_refresh_tokens_family_id", "refresh_tokens", ["family_id"])
    op.create_table(
        "conversations",
        sa.Column("id", uuid, primary_key=True),
        sa.Column("user_id", uuid, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("title", sa.String(80), nullable=False),
        sa.Column("summary", sa.Text(), server_default="", nullable=False),
        sa.Column("summary_until", sa.Integer(), server_default="0", nullable=False),
        sa.Column("created_at", moment, nullable=False),
        sa.Column("updated_at", moment, nullable=False),
        sa.UniqueConstraint("id", "user_id", name="uq_conversations_id"),
    )
    op.create_index("ix_conversations_user_recent", "conversations", ["user_id", "updated_at", "id"])
    op.create_table(
        "messages",
        sa.Column("id", uuid, primary_key=True),
        sa.Column("conversation_id", uuid, nullable=False),
        sa.Column("user_id", uuid, nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("role", sa.String(10), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("status", sa.String(20)),
        sa.Column("answer", postgresql.JSONB()),
        sa.Column("details", postgresql.JSONB()),
        sa.Column("created_at", moment, nullable=False),
        # La paire empêche d'écrire dans la discussion d'un autre : PostgreSQL ne protège pas les clés étrangères.
        sa.ForeignKeyConstraint(["conversation_id", "user_id"], ["conversations.id", "conversations.user_id"],
                                name="fk_messages_conversation_id_conversations", ondelete="CASCADE"),
        sa.UniqueConstraint("conversation_id", "position", name="uq_messages_conversation_id"),
        sa.CheckConstraint("role IN ('user', 'assistant')", name=op.f("ck_messages_role")),
    )
    op.create_table(
        "daily_usage",
        sa.Column("subject", sa.String(100), primary_key=True),
        sa.Column("day", sa.Date(), primary_key=True),
        sa.Column("questions", sa.Integer(), nullable=False),
    )

    # Avec l'API, ces deux colonnes restent vides : le texte est seulement dans messages.
    op.alter_column("chat_questions", "question", nullable=True)
    op.alter_column("chat_questions", "answer", nullable=True)

    for table in PRIVATE:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        mine = "user_id = NULLIF(current_setting('app.user_id', true), '')::uuid"
        op.execute(f"CREATE POLICY only_mine ON {table} USING ({mine}) WITH CHECK ({mine})")

    create_role()


def create_role() -> None:
    """Le compte de l'API. Son mot de passe est donné par backend/scripts/preparer_api.py : il n'est écrit dans aucune migration."""
    role, bind = quoted_role(), op.get_bind()
    if settings.api_database_user == settings.database_user:
        raise RuntimeError("API_DATABASE_USER doit être différent de DATABASE_USER.")
    if not bind.scalar(sa.text("SELECT 1 FROM pg_roles WHERE rolname = :name"), {"name": settings.api_database_user}):
        op.execute(f"CREATE ROLE {role} NOLOGIN")
    op.execute(f"ALTER ROLE {role} NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE")
    op.execute(f"GRANT USAGE ON SCHEMA public TO {role}")
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON users, refresh_tokens, conversations, messages, daily_usage TO {role}")
    op.execute(f"GRANT INSERT ON chat_questions, llm_calls TO {role}")
    op.execute(f"GRANT SELECT ON {', '.join(READ_ONLY)} TO {role}")


def downgrade() -> None:
    op.execute(f"DROP OWNED BY {quoted_role()}")          # retire ses droits dans cette base ; ce compte ne possède aucune table
    for table in ("daily_usage", "messages", "conversations", "refresh_tokens", "users"):
        op.drop_table(table)
    op.execute("UPDATE chat_questions SET question = coalesce(question, ''), answer = coalesce(answer, '')")
    op.alter_column("chat_questions", "question", nullable=False)
    op.alter_column("chat_questions", "answer", nullable=False)
