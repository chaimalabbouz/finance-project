"""Lire un document SEC en entier. Ces documents sont publics : un invité peut les lire aussi."""
from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query

from app.agents.database import Database
from app.api.schemas.chat import BlockPage, DocumentInfo
from app.services.documents import api_database, read_blocks, read_document

router = APIRouter(prefix="/api/documents", tags=["Documents"])
Source = Annotated[Database, Depends(api_database)]
Position = Annotated[int | None, Query(ge=0, le=1_000_000)]


# `def` et non `async def` : la lecture est synchrone, FastAPI la met dans un fil à part.
@router.get("/{document_id}")
def get_document(document_id: UUID, database: Source) -> DocumentInfo:
    return read_document(database, document_id)


@router.get("/{document_id}/blocks")
def get_blocks(document_id: UUID, database: Source, around: Position = None, after: Position = None, before: Position = None,
               limit: Annotated[int, Query(ge=1, le=100)] = 40) -> BlockPage:
    return read_blocks(database, document_id, limit, around, after, before)
