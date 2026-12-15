from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    Integer,
    String,
    Text,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin


class Document(Base, TimestampMixin):
    __tablename__ = "documents"

    __table_args__ = (
        CheckConstraint(
            "corpus_type IN ('public', 'private')",
            name="corpus_type",
        ),
        CheckConstraint(
            "source_type IN ('sec_edgar', 'user_upload', 'other')",
            name="source_type",
        ),
        CheckConstraint(
            "status IN ('discovered', 'downloaded', "
            "'processing', 'indexed', 'failed')",
            name="status",
        ),
    )

    id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid4,
    )

    company_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("companies.id", ondelete="RESTRICT"),
        index=True,
    )

    filing_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("filings.id", ondelete="RESTRICT"),
        index=True,
    )

    source_type: Mapped[str] = mapped_column(
        String(30),
        default="sec_edgar",
        server_default=text("'sec_edgar'"),
        nullable=False,
    )

    corpus_type: Mapped[str] = mapped_column(
        String(20),
        default="public",
        server_default=text("'public'"),
        nullable=False,
    )

    title: Mapped[str | None] = mapped_column(String(512))
    original_filename: Mapped[str | None] = mapped_column(String(512))
    mime_type: Mapped[str | None] = mapped_column(String(150))

    source_url: Mapped[str | None] = mapped_column(Text)

    storage_key: Mapped[str | None] = mapped_column(
        String(1024),
        unique=True,
    )

    sha256: Mapped[str | None] = mapped_column(
        String(64),
        index=True,
    )

    file_size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    page_count: Mapped[int | None] = mapped_column(Integer)

    status: Mapped[str] = mapped_column(
        String(30),
        default="discovered",
        server_default=text("'discovered'"),
        nullable=False,
    )

    document_metadata: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB
    )

    company: Mapped["Company | None"] = relationship(
        back_populates="documents"
    )

    filing: Mapped["Filing | None"] = relationship(
        back_populates="documents"
    )