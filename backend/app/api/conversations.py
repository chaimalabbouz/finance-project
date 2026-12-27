"""La barre des discussions. L'identité vient toujours du jeton."""
from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query

from app.api.schemas.common import no_store
from app.api.schemas.conversations import ConversationDetail, ConversationList, ConversationOut, RenameRequest
from app.security.current_user import RequiredUser
from app.services import conversations

router = APIRouter(prefix="/api/conversations", tags=["Discussions"], dependencies=[Depends(no_store)])


@router.get("")
async def list_conversations(user: RequiredUser, limit: Annotated[int, Query(ge=1, le=100)] = 30,
                             cursor: str | None = None) -> ConversationList:
    return ConversationList.model_validate(await conversations.list_page(user.id, limit, cursor))


@router.get("/{conversation_id}")
async def open_conversation(user: RequiredUser, conversation_id: UUID, limit: Annotated[int, Query(ge=1, le=100)] = 50,
                            before: Annotated[int | None, Query(ge=1, le=2**31 - 1)] = None) -> ConversationDetail:
    return ConversationDetail.model_validate(await conversations.read(user.id, conversation_id, limit, before))


@router.patch("/{conversation_id}")
async def rename_conversation(user: RequiredUser, conversation_id: UUID, body: RenameRequest) -> ConversationOut:
    return ConversationOut.model_validate(await conversations.rename(user.id, conversation_id, body.title))


@router.delete("/{conversation_id}", status_code=204)
async def delete_conversation(user: RequiredUser, conversation_id: UUID) -> None:
    await conversations.remove(user.id, conversation_id)
