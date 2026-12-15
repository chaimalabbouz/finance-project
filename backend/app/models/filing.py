from __future__ import annotations

from datetime import date, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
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


class Filing(Base, TimestampMixin):
    __tablename__ = "filings"

    id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid4,
    )

    company_id: Mapped[UUID] = mapped_column(
        ForeignKey("companies.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    accession_number: Mapped[str] = mapped_column(
        String(25),
        unique=True,
        index=True,
        nullable=False,
    )

    form_type: Mapped[str] = mapped_column(
        String(20),
        index=True,
        nullable=False,
    )

    filing_date: Mapped[date] = mapped_column(
        Date,
        index=True,
        nullable=False,
    )

    report_date: Mapped[date | None] = mapped_column(Date)

    acceptance_datetime: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )

    primary_document: Mapped[str | None] = mapped_column(String(512))

    filing_url: Mapped[str | None] = mapped_column(Text)

    is_amended: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default=text("false"),
        nullable=False,
    )

    fiscal_year: Mapped[int | None] = mapped_column(Integer)
    fiscal_period: Mapped[str | None] = mapped_column(String(10))

    raw_metadata: Mapped[dict[str, Any] | None] = mapped_column(JSONB)

    company: Mapped["Company"] = relationship(
        back_populates="filings"
    )

    documents: Mapped[list["Document"]] = relationship(
        back_populates="filing"
    )