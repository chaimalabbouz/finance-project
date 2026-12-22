"""Versioned processing results. Acquisition status remains independent."""
from __future__ import annotations
from sqlalchemy import Column, Table, String, Text, Integer, Boolean, Date, DateTime, Numeric, Uuid, ForeignKey, ForeignKeyConstraint, CheckConstraint
from sqlalchemy.dialects.postgresql import JSONB
from app.db.base import Base

processing_runs=Table("processing_runs",Base.metadata,
    Column("id",Uuid,primary_key=True),
    Column("filing_id",Uuid,ForeignKey("filings.id",ondelete="RESTRICT"),nullable=False,index=True),
    Column("fingerprint",String(64),nullable=False,unique=True),
    Column("version",String(64),nullable=False),
    Column("status",String(24),nullable=False),
    Column("started_at",DateTime(timezone=True),nullable=False),
    Column("finished_at",DateTime(timezone=True)),
    Column("report_key",Text),
    Column("details",JSONB,nullable=False),
    CheckConstraint("status IN ('running','complete','review_required','failed')",name="processing_run_status"),
)
processed_documents=Table("processed_documents",Base.metadata,
    Column("run_id",Uuid,ForeignKey("processing_runs.id",ondelete="CASCADE"),primary_key=True),
    Column("document_id",Uuid,ForeignKey("documents.id",ondelete="RESTRICT"),primary_key=True,index=True),
    Column("storage_key",Text,nullable=False),
    Column("blocks",Integer,nullable=False),
)
financial_tables=Table("financial_tables",Base.metadata,
    Column("run_id",Uuid,ForeignKey("processing_runs.id",ondelete="CASCADE"),primary_key=True),
    Column("table_id",String(32),primary_key=True),
    Column("document_id",Uuid,ForeignKey("documents.id",ondelete="RESTRICT"),nullable=False,index=True),
    Column("title",Text),Column("section",Text),Column("classification",String(20),nullable=False),
    Column("storage_key",Text,nullable=False),
    Column("metadata",JSONB,nullable=False),
)
financial_table_rows=Table("financial_table_rows",Base.metadata,
    Column("run_id",Uuid,primary_key=True),
    Column("table_id",String(32),primary_key=True),
    Column("row_index",Integer,primary_key=True),
    Column("row_data",JSONB,nullable=False),
    ForeignKeyConstraint(["run_id","table_id"],["financial_tables.run_id","financial_tables.table_id"],ondelete="CASCADE"),
)
financial_facts=Table("financial_facts",Base.metadata,
    Column("run_id",Uuid,ForeignKey("processing_runs.id",ondelete="CASCADE"),primary_key=True),
    Column("fact_key",String(64),primary_key=True),
    Column("filing_id",Uuid,ForeignKey("filings.id",ondelete="RESTRICT"),nullable=False,index=True),
    Column("document_id",Uuid,ForeignKey("documents.id",ondelete="RESTRICT"),nullable=False),
    Column("concept",Text,nullable=False),Column("concept_name",Text,nullable=False,index=True),
    Column("label",Text),Column("entity",Text,nullable=False,index=True),
    Column("period_kind",String(20),nullable=False),Column("period_start",Date),Column("period_end",Date,index=True),
    Column("unit",JSONB),Column("dimensions",JSONB,nullable=False),
    Column("value_numeric",Numeric(asdecimal=True)),Column("value_text",Text),
    Column("is_nil",Boolean,nullable=False),Column("possible_conflict",Boolean,nullable=False),
    Column("metadata",JSONB,nullable=False),
)
document_images=Table("document_images",Base.metadata,
    Column("run_id",Uuid,ForeignKey("processing_runs.id",ondelete="CASCADE"),primary_key=True),
    Column("image_id",String(32),primary_key=True),
    Column("document_id",Uuid,ForeignKey("documents.id",ondelete="RESTRICT"),nullable=False,index=True),
    Column("target_document_id",Uuid,ForeignKey("documents.id",ondelete="RESTRICT"),nullable=False),
    Column("section",Text),Column("image_type",String(40),nullable=False),
    Column("relevant",Boolean,nullable=False),Column("sha256",String(64),nullable=False,index=True),
    Column("storage_key",Text,nullable=False),Column("metadata",JSONB,nullable=False),
)
