"""Enregistre chaque question et ses tokens, par utilisateur."""
from __future__ import annotations

import logging

from sqlalchemy import insert

from app.models.usage import chat_questions, llm_calls

from .contracts import Answer
from .database import Database

log = logging.getLogger(__name__)


class UsageStore:
    def __init__(self, database: Database) -> None:
        self.database = database

    def save(self, answer: Answer, user_id: str, conversation_id: str | None) -> None:
        """Une panne ici ne doit pas priver l'utilisateur de sa réponse : elle est seulement notée dans le journal."""
        details = {"steps": [step.model_dump(mode="json") for step in answer.steps],
                   "tasks": [task.model_dump(mode="json") for task in answer.tasks],
                   "sources": [{"id": name, "title": answer.evidence[name].title, "url": answer.evidence[name].url} for name in answer.cited],
                   "missing": answer.missing, "problems": answer.problems}
        try:
            with self.database.engine.begin() as connection:
                connection.execute(insert(chat_questions).values(
                    id=answer.question_id, user_id=user_id, conversation_id=conversation_id, question=answer.question,
                    answer=answer.text, status=answer.status, llm_calls=len(answer.calls), input_tokens=answer.input_tokens,
                    output_tokens=answer.output_tokens, duration_ms=round(answer.seconds * 1000), details=details))
                if answer.calls:
                    connection.execute(insert(llm_calls), [
                        {"question_id": answer.question_id, "user_id": user_id, "duration_ms": round(call.seconds * 1000),
                         **call.model_dump(exclude={"seconds"})} for call in answer.calls])
        except Exception:
            log.exception("La question %s n'a pas été enregistrée", answer.question_id)
