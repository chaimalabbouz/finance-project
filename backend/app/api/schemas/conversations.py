from __future__ import annotations

from typing import Any

from pydantic import BaseModel

from .common import ShortText, UtcDatetime


class RenameRequest(BaseModel):
    title: ShortText


class ConversationOut(BaseModel):
    id: str
    title: str
    updated_at: UtcDatetime


class ConversationList(BaseModel):
    items: list[ConversationOut]
    next_cursor: str | None


class ConversationDetail(ConversationOut):
    has_more: bool
    messages: list[dict[str, Any]]      # la réponse est rendue telle qu'elle a été enregistrée par le chat
