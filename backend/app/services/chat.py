"""Une question, du début à la fin : quota, réponse des agents en direct, enregistrement, puis résumé.

    vérifier → réserver une place → quota → créer la question → agents (dans un fil) → enregistrer → envoyer → résumer

Le travail continue même si la page se ferme : la réponse d'un utilisateur connecté est enregistrée quand même.
"""
from __future__ import annotations

import asyncio
import logging
import re
import traceback
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import partial
from threading import Lock
from typing import Any, TextIO
from uuid import uuid4

from app.agents.contracts import Answer
from app.agents.evidence import REFERENCE
from app.agents.service import OUTAGE, FinancialAssistant
from app.api.errors import ApiError
from app.api.schemas.chat import AssistantMessage, ChatRequest, StepItem
from app.security import quotas
from app.security.current_user import User

from . import conversations, memory
from .documents import api_database
from .evidence import public_evidence, public_text
from .steps import StepFeed

log = logging.getLogger(__name__)
MAX_RUNNING = 3                     # questions en même temps, pour tout le site
GUEST = "invite"
OLD_PROOFS = re.compile(rf"[ \u00a0]?\[{REFERENCE}(?:\s*[,;]\s*{REFERENCE})*\]")
INTERNAL_ERROR = ApiError(500, "erreur_interne", "Une erreur est arrivée de notre côté. Réessaie dans un moment.")
Event = tuple[str, dict[str, Any]]


@dataclass
class Exchange:
    """Une question en cours. La page lit `events`, le travail écrit avec `send`."""

    question: str
    user_id: str | None
    question_id: str = field(default_factory=lambda: str(uuid4()))
    conversation_id: str | None = None
    title: str | None = None
    history: list[tuple[str, str]] = field(default_factory=list)
    summary: str = ""
    position: int | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    _queue: asyncio.Queue[Event | None] = field(default_factory=asyncio.Queue)

    def send(self, name: str, data: dict[str, Any]) -> None:
        self._queue.put_nowait((name, data))

    def close(self) -> None:
        self._queue.put_nowait(None)

    async def events(self) -> AsyncIterator[Event]:
        while (event := await self._queue.get()) is not None:
            yield event


class AssistantLoader:
    """Charge l'assistant une seule fois. Après un échec (Docker arrêté, clé absente), la question suivante réessaie."""

    def __init__(self, load: Callable[[], FinancialAssistant]) -> None:
        self._load, self._lock, self._assistant = load, Lock(), None

    def get(self) -> FinancialAssistant:
        with self._lock:
            if self._assistant is None:
                self._assistant = self._load()
            return self._assistant


class ChatService:
    """Un seul par serveur : les places et les questions en cours sont gardées en mémoire."""

    def __init__(self, load: Callable[[], FinancialAssistant]) -> None:
        self.assistant = AssistantLoader(load)
        self._busy: set[str] = set()
        self._tasks: set[asyncio.Task[None]] = set()     # asyncio peut oublier une tâche que personne ne garde

    async def warm_up(self) -> None:
        """Charge l'assistant au démarrage. Une panne ici ne doit pas empêcher le reste du site de marcher."""
        try:
            await asyncio.to_thread(self.assistant.get)
        except Exception:
            log.exception("L'assistant n'a pas pu être chargé, il sera rechargé à la prochaine question")

    async def ask(self, user: User | None, ip: str, request: ChatRequest) -> Exchange:
        """Toutes les erreurs levées ici arrivent avant le direct : ce sont des réponses HTTP normales."""
        if user is None and request.conversation_id:
            raise ApiError(401, "connexion_requise", "Connecte-toi pour continuer cette discussion.")
        if user and request.history:
            raise ApiError(422, "donnees_invalides", "Le champ history est réservé aux invités.")
        person = f"user:{user.id}" if user else f"ip:{ip}"
        if person in self._busy:
            raise ApiError(409, "question_en_cours", "Attends la réponse à ta première question.")
        if len(self._busy) >= MAX_RUNNING:
            raise ApiError(503, "serveur_occupe", "Beaucoup de questions arrivent en ce moment. Réessaie dans une minute.")
        self._busy.add(person)
        try:
            await quotas.take(user, ip)
            try:
                exchange = await self._begin(user, request)
            except BaseException:
                await quotas.give_back(user, ip)
                raise
        except BaseException:
            self._busy.discard(person)
            raise
        conversation = {"id": exchange.conversation_id, "title": exchange.title} if user else None
        exchange.send("start", {"question_id": exchange.question_id, "conversation": conversation})
        task = asyncio.create_task(self._work(exchange, user, ip, person))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return exchange

    @staticmethod
    async def _begin(user: User | None, request: ChatRequest) -> Exchange:
        if user is None:
            return Exchange(request.question, None, history=[(message.role, message.content) for message in request.history])
        exchange = Exchange(request.question, str(user.id))
        turn = await conversations.begin(user.id, request.conversation_id, request.question, exchange.question_id)
        exchange.conversation_id, exchange.title = str(turn.conversation_id), turn.title
        exchange.history, exchange.summary = list(turn.history), turn.summary or ""
        exchange.position, exchange.created_at = turn.position, turn.created_at
        return exchange

    async def _work(self, exchange: Exchange, user: User | None, ip: str, person: str) -> None:
        loop = asyncio.get_running_loop()

        def show(step: StepItem) -> None:                # appelé depuis le fil des agents
            loop.call_soon_threadsafe(exchange.send, "step", step.model_dump(mode="json"))

        feed, assistant, name = StepFeed(show), None, "answer"
        try:
            try:
                assistant = await asyncio.to_thread(self.assistant.get)
                answer = await asyncio.to_thread(partial(
                    assistant.ask, exchange.question, exchange.user_id or GUEST, exchange.conversation_id, without_proofs(exchange.history),
                    feed, question_id=exchange.question_id, summary=exchange.summary, keep_text=False))
                message, details = await asyncio.to_thread(write_message, exchange, answer, feed.items), write_details(answer)
            except Exception as exc:
                log.exception("La question %s a échoué", exchange.question_id)
                message, details = outage(exchange, feed.items), {"problems": [type(exc).__name__]}
                name = "answer" if assistant is None else "error"          # pas chargé : une panne. Sinon : un bug
            data = message.model_dump(mode="json")
            if user:
                await self._quietly(conversations.finish(user.id, exchange.question_id, data, details))
            if message.status == "panne":
                await self._quietly(quotas.give_back(user, ip))
        finally:
            self._busy.discard(person)
        exchange.send(name, data if name == "answer" else INTERNAL_ERROR.body())
        exchange.close()
        if user and assistant and message.status != "panne":
            await memory.refresh(assistant, str(user.id), exchange.conversation_id, exchange.question_id)

    @staticmethod
    async def _quietly(work: Any) -> None:
        """L'utilisateur reçoit sa réponse même si l'enregistrement échoue."""
        try:
            await work
        except Exception:
            log.exception("La fin d'une question n'a pas été enregistrée")


def without_proofs(history: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Les numéros recommencent à chaque question : l'ancien [C1] ne doit pas être pris pour le nouveau."""
    return [(role, OLD_PROOFS.sub("", text) if role == "assistant" else text) for role, text in history]


def write_message(exchange: Exchange, answer: Answer, steps: list[StepItem]) -> AssistantMessage:
    return AssistantMessage(
        id=exchange.question_id, position=exchange.position, status=answer.status, content=public_text(answer.text),
        missing=[public_text(item) for item in answer.missing], evidence=public_evidence(answer, api_database()), steps=steps,
        seconds=round(answer.seconds, 1), created_at=exchange.created_at)


def write_details(answer: Answer) -> dict[str, Any]:
    """Pour le développeur, dans messages.details. L'API ne l'envoie jamais."""
    return {"steps": [step.model_dump(mode="json") for step in answer.steps],
            "tasks": [task.model_dump(mode="json") for task in answer.tasks], "problems": answer.problems}


def outage(exchange: Exchange, steps: list[StepItem]) -> AssistantMessage:
    seconds = (datetime.now(UTC) - exchange.created_at).total_seconds()
    return AssistantMessage(id=exchange.question_id, position=exchange.position, status="panne", content=OUTAGE, missing=[], evidence=[],
                            steps=steps, seconds=round(max(0, seconds), 1), created_at=exchange.created_at)


# --- le journal ne contient jamais une question ------------------------------------------------


class PrivateFormatter(logging.Formatter):
    """Garde l'endroit et le type de l'erreur, jamais ses valeurs : un message d'erreur peut contenir la question."""

    def format(self, record: logging.LogRecord) -> str:
        ours = record.name.startswith("app.")
        text = f"{self.formatTime(record)} {record.levelname} {record.name}:{record.lineno} {record.msg if ours else ''}".rstrip()
        error = record.exc_info[1] if record.exc_info else None
        while error is not None:
            text += f"\n{type(error).__module__}.{type(error).__name__}\n{''.join(traceback.format_tb(error.__traceback__))}".rstrip()
            error = error.__cause__ or error.__context__
        return text


PRIVATE_LOGGERS = ("app.agents", "app.rag", "app.services.chat", "app.services.documents", "app.services.evidence", "app.services.memory",
                   "langchain", "langchain_core", "langchain_google_genai", "langchain_groq", "langchain_cohere", "langgraph", "google_genai",
                   "groq", "cohere", "httpx", "httpcore", "qdrant_client", "ollama")


def protect_logs(stream: TextIO | None = None) -> None:
    """Le détail utile reste dans la base : le statut de chaque appel est dans llm_calls."""
    handler = logging.StreamHandler(stream)
    handler.setFormatter(PrivateFormatter())
    for name in PRIVATE_LOGGERS:
        logger = logging.getLogger(name)
        logger.handlers, logger.propagate = [handler], False
        logger.setLevel(logging.WARNING)


chat_service = ChatService(lambda: FinancialAssistant.from_settings(database=api_database()))
