"""Versioned, deterministic contracts. Values extracted from documents are untrusted data."""
from __future__ import annotations
import hashlib
import json
from typing import Any, Literal
from decimal import Decimal
from pydantic import BaseModel, ConfigDict, Field

VERSION = "document-processing-v1.3"

def canonical(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False, default=str).encode("utf-8")

def digest(value: Any) -> str:
    return hashlib.sha256(canonical(value)).hexdigest()

class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")

class Source(Contract):
    document_id: str
    filing_id: str
    accession: str
    cik: str
    ticker: str | None = None
    form_type: str
    fiscal_year: int | None = None
    filename: str
    url: str
    storage_key: str
    sha256: str
    mime_type: str
    role: str

class Link(Contract):
    href: str
    text: str
    xpath: str
    kind: Literal["internal", "local_document", "local_image", "missing_local", "sec_other", "external", "ignored"]
    target_url: str | None = None
    target_document_id: str | None = None
    target_xpath: str | None = None
    fragment: str | None = None

class Block(Contract):
    block_id: str
    type: Literal["heading","paragraph","list_item","table","image"]
    xpath: str
    section: str | None = None
    text: str = ""
    table_id: str | None = None
    image_id: str | None = None
    target_document_id: str | None = None
    level: int | None = None

class Cell(Contract):
    row: int
    col: int
    rowspan: int = 1
    colspan: int = 1
    text: str
    numeric_value: Decimal | None = None
    unit_hint: str | None = None
    header: bool = False
    covered: bool = False
    xpath: str
    ix_references: list[dict[str, str]] = Field(default_factory=list)

class Table(Contract):
    table_id: str
    document_id: str
    xpath: str
    section: str | None
    title: str | None
    classification: Literal["data","ambiguous","layout"]
    unit_hint: str | None = None
    scale_hint: int | None = None
    header_rows: list[int] = Field(default_factory=list)
    header_paths: list[list[str]] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
    rows: list[list[Cell | None]]
    warnings: list[str] = Field(default_factory=list)

class ImageOccurrence(Contract):
    image_id: str
    document_id: str
    target_document_id: str | None
    xpath: str
    section: str | None
    src: str
    alt: str = ""
    caption: str = ""
    nearby_text: str = ""

class ParsedDocument(Contract):
    version: str = VERSION
    source: Source
    blocks: list[Block]
    links: list[Link]
    tables: list[Table]
    images: list[ImageOccurrence]
    warnings: list[str] = Field(default_factory=list)
