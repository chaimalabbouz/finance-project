"""Suivi des questions et des tokens. Le futur dashboard lira ces deux tables."""
from sqlalchemy import BigInteger, Column, DateTime, ForeignKey, Identity, Integer, MetaData, String, Table, Text, func
from sqlalchemy.dialects.postgresql import JSONB, UUID

metadata = MetaData()

# Une ligne par question. Avec l'API, `question` et `answer` restent vides et `details` vaut {}. Les index sont créés par la migration c3d58f21b604.
chat_questions = Table(
    "chat_questions", metadata,
    Column("id", UUID(as_uuid=False), primary_key=True),
    Column("user_id", String(100), nullable=False),
    Column("conversation_id", String(100)),
    Column("question", Text),
    Column("answer", Text),
    Column("status", String(20), nullable=False),
    Column("llm_calls", Integer, nullable=False),
    Column("input_tokens", Integer, nullable=False),
    Column("output_tokens", Integer, nullable=False),
    Column("duration_ms", Integer, nullable=False),
    Column("details", JSONB, nullable=False),          # tâches, outils appelés, preuves citées, erreurs
    Column("created_at", DateTime(timezone=True), server_default=func.now(), nullable=False),
)

# Une ligne par appel à un modèle, réussi ou non.
llm_calls = Table(
    "llm_calls", metadata,
    Column("id", BigInteger, Identity(), primary_key=True),
    Column("question_id", UUID(as_uuid=False), ForeignKey("chat_questions.id", ondelete="CASCADE"), nullable=False),
    Column("user_id", String(100), nullable=False),
    Column("agent", String(30), nullable=False),
    Column("provider", String(30), nullable=False),
    Column("model", String(100), nullable=False),
    Column("input_tokens", Integer, nullable=False),
    Column("output_tokens", Integer, nullable=False),
    Column("duration_ms", Integer, nullable=False),
    Column("status", String(100), nullable=False),
    Column("created_at", DateTime(timezone=True), server_default=func.now(), nullable=False),
)
