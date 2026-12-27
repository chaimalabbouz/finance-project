"""Enregistre chaque question et ses tokens, par utilisateur."""
from __future__ import annotations

import logging
from collections.abc import Sequence

from sqlalchemy import Connection, insert

from app.models.usage import chat_questions, llm_calls

from .contracts import Answer, LLMCall
from .database import Database

log = logging.getLogger(__name__)


class UsageStore:
    """Les ajouts sont faits avec `inline()` : ils marchent aussi avec un compte qui a le droit d'écrire, mais pas de lire."""

    def __init__(self, database: Database) -> None:
        self.database = database

    def save(self, answer: Answer, user_id: str, conversation_id: str | None, keep_text: bool = True) -> None:
        """Une panne ici ne doit pas priver l'utilisateur de sa réponse : elle est seulement notée dans le journal.

        Avec `keep_text=False`, seuls les nombres sont gardés : ni la question, ni la réponse, ni les mots cherchés.
        """
        details = {"steps": [step.model_dump(mode="json") for step in answer.steps],
                   "tasks": [task.model_dump(mode="json") for task in answer.tasks],
                   "sources": [{"id": name, "title": answer.evidence[name].title, "url": answer.evidence[name].url} for name in answer.cited],
                   "missing": answer.missing, "problems": answer.problems} if keep_text else {}
        try:
            with self.database.engine.begin() as connection:
                connection.execute(insert(chat_questions).inline().values(
                    id=answer.question_id, user_id=user_id, conversation_id=conversation_id, question=answer.question if keep_text else None,
                    answer=answer.text if keep_text else None, status=answer.status, llm_calls=len(answer.calls),
                    input_tokens=answer.input_tokens, output_tokens=answer.output_tokens, duration_ms=round(answer.seconds * 1000),
                    details=details))
                self._add_calls(connection, answer.question_id, user_id, answer.calls)
        except Exception:
            log.exception("La question %s n'a pas été enregistrée", answer.question_id)

    def save_calls(self, question_id: str, user_id: str, calls: Sequence[LLMCall]) -> None:
        """Des appels faits après la réponse, comme le résumé d'une longue discussion."""
        try:
            with self.database.engine.begin() as connection:
                self._add_calls(connection, question_id, user_id, calls)
        except Exception:
            log.exception("Les appels de la question %s n'ont pas été enregistrés", question_id)

    @staticmethod
    def _add_calls(connection: Connection, question_id: str, user_id: str, calls: Sequence[LLMCall]) -> None:
        if calls:
            connection.execute(insert(llm_calls).inline(), [
                {"question_id": question_id, "user_id": user_id, "duration_ms": round(call.seconds * 1000),
                 **call.model_dump(exclude={"seconds"})} for call in calls])
