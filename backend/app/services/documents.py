"""Lit un document complet dans la table `chunks`, et retrouve la place d'une preuve dans son document."""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache
from typing import Any
from uuid import UUID

from app.agents.database import Database
from app.agents.tools import document_name
from app.api.errors import ApiError
from app.api.schemas.chat import BlockPage, DocumentInfo, Line, TableBlock, TextBlock
from app.core.config import settings

FIRST_BLOCK = "SELECT metadata FROM chunks WHERE document_id = :id ORDER BY position LIMIT 1"
COUNT = "SELECT count(*) AS blocks FROM chunks WHERE document_id = :id"
BLOCKS = """
    SELECT position, kind, section, content FROM chunks
    WHERE document_id = :id AND position >= :start AND position < :stop ORDER BY position
"""
PLACES = "SELECT id, document_id, position, section FROM chunks WHERE id IN :ids"
BY_URL = """
    SELECT d.source_url, d.id FROM documents d
    WHERE d.source_url IN :urls AND EXISTS (SELECT 1 FROM chunks c WHERE c.document_id = d.id)
"""
COLUMNS = "Columns:"


@dataclass(frozen=True)
class Place:
    document_id: str
    position: int
    section: str | None


@dataclass
class Places:
    """Où sont les preuves : par numéro de chunk pour un texte ou un tableau, par lien pour un chiffre officiel."""

    chunks: dict[str, Place] = field(default_factory=dict)
    documents: dict[str, str] = field(default_factory=dict)


@lru_cache
def api_database() -> Database:
    """Une seule connexion pour les agents et les documents, avec le compte limité de l'API."""
    return Database(settings.api_database_url)


def locate(database: Database, chunk_ids: Iterable[str], urls: Iterable[str]) -> Places:
    ids, links = list(dict.fromkeys(chunk_ids)), list(dict.fromkeys(filter(None, urls)))
    chunks = database.read(PLACES, ids=[UUID(name) for name in ids]) if ids else []
    documents = database.read(BY_URL, urls=links) if links else []
    return Places({str(row["id"]): Place(str(row["document_id"]), row["position"], row["section"]) for row in chunks},
                  {row["source_url"]: str(row["id"]) for row in documents})


def table_lines(content: str) -> list[Line]:
    """Même numérotation que `number_lines` dans les agents : [T1_3_2] désigne la ligne 3."""
    lines = []
    for n, line in enumerate(content.split("\n"), 1):
        if line.startswith(COLUMNS):
            lines.append(Line(n=n, kind="columns", cells=[line.removeprefix(COLUMNS).strip()]))
        elif " | " in line:
            lines.append(Line(n=n, kind="row", cells=[cell.strip() for cell in line.split(" | ")]))
        else:
            lines.append(Line(n=n, kind="text", cells=[line]))
    return lines


def read_document(database: Database, document_id: UUID) -> DocumentInfo:
    rows = database.read(FIRST_BLOCK, id=document_id)
    if not rows:
        raise not_found()
    data, filed = rows[0]["metadata"], date.fromisoformat(rows[0]["metadata"]["filing_date"][:10])
    return DocumentInfo(id=str(document_id), name=document_name(data["company"], data["form_type"], filed), company=data["company"],
                        form=data["form_type"], filing_date=filed, url=data["url"], blocks=count_blocks(database, document_id))


def read_blocks(database: Database, document_id: UUID, limit: int, around: int | None = None, after: int | None = None,
                before: int | None = None) -> BlockPage:
    """Les positions d'un document se suivent sans trou, à partir de 0. Sans repère, on lit le début."""
    if sum(place is not None for place in (around, after, before)) > 1:
        raise ApiError(422, "donnees_invalides", "Donne un seul repère : around, after ou before.")
    total = count_blocks(database, document_id)
    if not total:
        raise not_found()
    if before is not None:
        stop = min(before, total)
        start = max(0, stop - limit)
    else:
        start = after + 1 if after is not None else max(0, min((around or 0) - limit // 2, total - limit))
        stop = min(start + limit, total)
    rows = database.read(BLOCKS, id=document_id, start=start, stop=stop)
    return BlockPage(items=[read_block(row) for row in rows], has_before=min(start, total) > 0, has_after=stop < total)


def read_block(row: dict[str, Any]) -> TextBlock | TableBlock:
    place = {"position": row["position"], "section": row["section"]}
    if row["kind"] == "table":
        return TableBlock(**place, lines=table_lines(row["content"]))
    return TextBlock(**place, kind=row["kind"], text=row["content"])


def count_blocks(database: Database, document_id: UUID) -> int:
    return database.read(COUNT, id=document_id)[0]["blocks"]


def not_found() -> ApiError:
    return ApiError(404, "introuvable", "Ce document n'existe pas.")
