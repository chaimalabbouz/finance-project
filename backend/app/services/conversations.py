"""Les discussions enregistrées. Chaque fonction demande `user_id`, qui vient du jeton.

Deux barrières : chaque requête filtre sur user_id, et PostgreSQL cache lui-même les lignes des autres.
"""
from __future__ import annotations

import base64
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Select, delete, func, select, tuple_, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.api.errors import ApiError, not_found
from app.api.schemas.common import iso
from app.db.api_session import transaction
from app.models.conversation import Conversation, Message

Id = str | uuid.UUID
HISTORY_PAIRS = 3                           # 3 questions et leurs réponses : 6 messages
SUMMARY_PAIRS = 20                          # au plus 40 messages à résumer d'un coup
ANSWER_TIMEOUT = timedelta(minutes=10)      # après ce délai, une réponse « en_cours » n'arrivera plus
TITLE_LENGTH = 80
SERVER_START = datetime.now(UTC)             # l'API est un seul processus : après un redémarrage, les réponses d'avant sont perdues
UNFINISHED = ("en_cours", "panne")
LOST_ANSWER = "La réponse n'est pas arrivée. Pose ta question de nouveau."


@dataclass(frozen=True)
class Turn:
    """Une question acceptée. `position` et `created_at` sont ceux de la réponse à venir."""

    conversation_id: str
    title: str
    history: list[tuple[str, str]]
    summary: str
    position: int
    created_at: datetime


@dataclass(frozen=True)
class PendingMessage:
    position: int
    role: str
    content: str


@dataclass(frozen=True)
class Pending:
    """Ce qui reste à résumer, avec le résumé actuel."""

    summary: str
    messages: list[PendingMessage]


def as_uuid(value: Id) -> uuid.UUID:
    return value if isinstance(value, uuid.UUID) else uuid.UUID(value)


def owned(user_id: Id, conversation_id: Id) -> tuple[Any, Any]:
    return Conversation.id == as_uuid(conversation_id), Conversation.user_id == as_uuid(user_id)


async def find(session: AsyncSession, user_id: Id, conversation_id: Id, lock: bool = False) -> Conversation:
    """La discussion, ou « introuvable » : la même réponse si elle n'existe pas ou si elle est à quelqu'un d'autre."""
    query = select(Conversation).where(*owned(user_id, conversation_id))
    if conversation := await session.scalar(query.with_for_update() if lock else query):
        return conversation
    raise not_found("Cette discussion n'existe pas.")


def summary_row(conversation: Conversation) -> dict[str, Any]:
    return {"id": str(conversation.id), "title": conversation.title, "updated_at": conversation.updated_at}


# --- la barre des discussions --------------------------------------------------------------


def write_cursor(conversation: Conversation) -> str:
    return base64.urlsafe_b64encode(f"{conversation.updated_at.isoformat()}|{conversation.id}".encode()).decode()


def read_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    try:
        moment, _, identifier = base64.urlsafe_b64decode(cursor).decode().partition("|")
        date = datetime.fromisoformat(moment)
        if date.tzinfo is None:
            raise ValueError("date sans fuseau")
        return date, uuid.UUID(identifier)
    except ValueError as exc:
        raise ApiError(422, "donnees_invalides", "Le curseur n'est pas valide.", field="cursor") from exc


async def list_page(user_id: Id, limit: int, cursor: str | None) -> dict[str, Any]:
    order = tuple_(Conversation.updated_at, Conversation.id)
    query = select(Conversation).where(Conversation.user_id == as_uuid(user_id)).order_by(
        Conversation.updated_at.desc(), Conversation.id.desc()).limit(limit + 1)
    if cursor:
        query = query.where(order < read_cursor(cursor))
    async with transaction(user_id) as session:
        rows = (await session.scalars(query)).all()
    page = rows[:limit]
    return {"items": [summary_row(row) for row in page], "next_cursor": write_cursor(page[-1]) if len(rows) > limit else None}


def as_json(message: Message) -> dict[str, Any]:
    shown = {"id": str(message.id), "role": message.role, "position": message.position, "content": message.content,
             "created_at": iso(message.created_at)}
    if message.role == "user":
        return shown
    status = message.status
    if status == "en_cours" and message.created_at < max(SERVER_START, datetime.now(UTC) - ANSWER_TIMEOUT):
        status, shown["content"] = "panne", LOST_ANSWER
    empty = {"missing": [], "evidence": [], "steps": [], "seconds": None}
    return {**empty, **(message.answer or {}), **shown, "status": status}


async def read(user_id: Id, conversation_id: Id, limit: int, before: int | None) -> dict[str, Any]:
    query = select(Message).where(Message.conversation_id == as_uuid(conversation_id), Message.user_id == as_uuid(user_id)).order_by(
        Message.position.desc()).limit(limit + 1)
    if before is not None:
        query = query.where(Message.position < before)
    async with transaction(user_id) as session:
        conversation = await find(session, user_id, conversation_id)
        rows = (await session.scalars(query)).all()
    return {**summary_row(conversation), "has_more": len(rows) > limit, "messages": [as_json(row) for row in reversed(rows[:limit])]}


async def rename(user_id: Id, conversation_id: Id, title: str) -> dict[str, Any]:
    async with transaction(user_id) as session:
        conversation = await find(session, user_id, conversation_id)
        conversation.title = title
    return summary_row(conversation)


async def remove(user_id: Id, conversation_id: Id) -> None:
    async with transaction(user_id) as session:
        result = await session.execute(delete(Conversation).where(*owned(user_id, conversation_id)))
    if not result.rowcount:
        raise not_found("Cette discussion n'existe pas.")


# --- pour le chat ---------------------------------------------------------------------------


def finished_pairs(user_id: Id, conversation_id: Id) -> tuple[Select[Any], Any]:
    """Les questions avec leur réponse, sans les pannes ni les réponses en cours."""
    asked, answered = aliased(Message), aliased(Message)
    query = select(asked, answered).join(
        answered, (answered.conversation_id == asked.conversation_id) & (answered.position == asked.position + 1)).where(
        asked.conversation_id == as_uuid(conversation_id), asked.user_id == as_uuid(user_id),
        asked.role == "user", answered.role == "assistant", answered.status.not_in(UNFINISHED))
    return query, answered.position


async def last_pairs(session: AsyncSession, user_id: Id, conversation_id: Id) -> list[Message]:
    query, position = finished_pairs(user_id, conversation_id)
    rows = (await session.execute(query.order_by(position.desc()).limit(HISTORY_PAIRS))).all()
    return [message for pair in reversed(rows) for message in pair]


def title_of(question: str) -> str:
    """Le début de la question, coupé entre deux mots."""
    text = " ".join(question.split())
    if len(text) <= TITLE_LENGTH:
        return text
    start = text[:TITLE_LENGTH - 1]
    return start.rpartition(" ")[0].rstrip(" ,;:") + "…" if " " in start else start + "…"


async def begin(user_id: Id, conversation_id: Id | None, question: str, question_id: Id) -> Turn:
    """Enregistre la question et une réponse « en_cours ». Sans conversation_id, crée la discussion."""
    now, owner = datetime.now(UTC), as_uuid(user_id)
    async with transaction(user_id) as session:
        if conversation_id is None:
            conversation = Conversation(id=uuid.uuid4(), user_id=owner, title=title_of(question), summary="", summary_until=0,
                                        created_at=now, updated_at=now)
            session.add(conversation)
            await session.flush()
            history, last = [], 0
        else:
            conversation = await find(session, user_id, conversation_id, lock=True)     # deux questions n'ont jamais la même position
            history = [(message.role, message.content) for message in await last_pairs(session, user_id, conversation.id)]
            last = await session.scalar(select(func.coalesce(func.max(Message.position), 0))
                                        .where(Message.conversation_id == conversation.id, Message.user_id == owner))
            conversation.updated_at = now
        place = {"conversation_id": conversation.id, "user_id": owner, "created_at": now}
        session.add_all([
            Message(id=uuid.uuid4(), position=last + 1, role="user", content=question, **place),
            Message(id=as_uuid(question_id), position=last + 2, role="assistant", content="", status="en_cours", **place),
        ])
    return Turn(str(conversation.id), conversation.title, history, conversation.summary, last + 2, now)


async def finish(user_id: Id, question_id: Id, message: dict[str, Any], details: dict[str, Any]) -> None:
    """Enregistre la réponse. Sans effet si la discussion a été supprimée entre-temps."""
    async with transaction(user_id) as session:
        conversation_id = await session.scalar(
            update(Message).where(Message.id == as_uuid(question_id), Message.user_id == as_uuid(user_id), Message.role == "assistant")
            .values(content=message["content"], status=message["status"], answer=message, details=details)
            .returning(Message.conversation_id))
        if conversation_id:
            await session.execute(update(Conversation).where(*owned(user_id, conversation_id)).values(updated_at=datetime.now(UTC)))


async def to_summarize(user_id: Id, conversation_id: Id) -> Pending:
    """Les messages finis, pas encore résumés, sans les 6 derniers : ceux-là partent en entier avec la prochaine question."""
    async with transaction(user_id) as session:
        conversation = await find(session, user_id, conversation_id)
        recent = await last_pairs(session, user_id, conversation_id)
        query, position = finished_pairs(user_id, conversation_id)
        query = query.where(position > conversation.summary_until, position < (recent[0].position if recent else 0))
        rows = (await session.execute(query.order_by(position).limit(SUMMARY_PAIRS))).all()
    return Pending(conversation.summary, [PendingMessage(item.position, item.role, item.content) for pair in rows for item in pair])


async def save_summary(user_id: Id, conversation_id: Id, summary: str, until: int) -> None:
    """`until` est la position du dernier message résumé. Un résumé plus ancien n'écrase jamais un plus récent."""
    async with transaction(user_id) as session:
        await session.execute(update(Conversation).where(*owned(user_id, conversation_id), Conversation.summary_until < until)
                              .values(summary=summary, summary_until=until))
