"""Lance une campagne : pose chaque question, garde la réponse, puis la fait noter.

Tout est écrit au fur et à mesure. Après une coupure ou un quota atteint, la même commande reprend où elle s'est arrêtée.
"""
from __future__ import annotations

import asyncio
import hashlib
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel, Field, ValidationError

from app.agents.contracts import Answer, LLMCall

from .checks import Check, run_checks
from .judge import JudgeLLM, JudgeUnavailable
from .metrics import JudgedMetrics, Score, rule_scores
from .scenarios import Scenario

USER = "evaluation"             # pour séparer ces tokens de ceux des vrais utilisateurs
MAX_OUTAGES = 2                 # pannes de suite avant de s'arrêter
OUTAGE_PAUSE = 60               # secondes : une limite par minute a le temps de se libérer
CRITICAL = ("statut", "valeurs", "citations", "entreprises", "droits", "limites")


class Assistant(Protocol):
    def ask(self, question: str, *, user_id: str, history: list[tuple[str, str]]) -> Answer: ...


class Record(BaseModel):
    """Le résultat enregistré d'un scénario."""

    scenario: str
    fingerprint: str
    date: str
    answer: Answer
    judged: dict[str, Score] = Field(default_factory=dict)
    judge_calls: list[LLMCall] = Field(default_factory=list)


class Outcome(BaseModel):
    """Un scénario prêt pour le rapport. Les contrôles sont recalculés, ils ne coûtent aucun appel."""

    scenario: Scenario
    record: Record
    checks: dict[str, Check]
    rules: dict[str, Score]

    @property
    def success(self) -> bool:
        return all(self.checks[name].ok for name in CRITICAL if name in self.checks)

    @property
    def scores(self) -> dict[str, Score]:
        return {**self.rules, **self.record.judged}


class Interrupted(Exception):
    """La campagne s'arrête et pourra reprendre."""


def fingerprint(scenario: Scenario) -> str:
    asked = scenario.model_dump_json(include={"question", "historique", "reference", "statuts"})
    return hashlib.sha256(asked.encode()).hexdigest()[:12]


def failed_tools(answer: Answer) -> list[str]:
    """Une réponse donnée pendant la panne d'un outil reste visible, mais la question sera reposée."""
    return sorted({step.tool for step in answer.steps if step.status == "failed"})


class Campaign:
    def __init__(self, folder: Path, sleep: Callable[[float], None] = time.sleep) -> None:
        self.folder, self.sleep = folder, sleep
        folder.mkdir(parents=True, exist_ok=True)

    def load(self, scenario: Scenario) -> Record | None:
        """La réponse déjà enregistrée, sauf si le scénario a changé depuis."""
        path = self._path(scenario)
        if not path.is_file():
            return None
        try:
            record = Record.model_validate_json(path.read_text(encoding="utf-8"))
        except ValidationError:
            return None
        return record if record.fingerprint == fingerprint(scenario) else None

    def save(self, scenario: Scenario, record: Record) -> None:
        temporary = self._path(scenario).with_suffix(".tmp")
        temporary.write_text(record.model_dump_json(indent=1), encoding="utf-8")
        temporary.replace(self._path(scenario))      # jamais de fichier à moitié écrit

    def outcomes(self, scenarios: list[Scenario]) -> list[Outcome]:
        async def build() -> list[Outcome]:
            return [Outcome(scenario=scenario, record=record, checks=run_checks(scenario, record.answer),
                            rules=await rule_scores(scenario, record.answer))
                    for scenario in scenarios if (record := self.load(scenario))]

        return asyncio.run(build())

    def answer_all(self, scenarios: list[Scenario], assistant: Assistant, say: Callable[[str], None]) -> None:
        outages = 0
        for position, scenario in enumerate(scenarios, 1):
            if (record := self.load(scenario)) and not failed_tools(record.answer):
                continue
            say(f"  {position}/{len(scenarios)}  {scenario.id}  {scenario.question[:90]}")
            answer = assistant.ask(scenario.question, user_id=USER, history=list(scenario.historique))
            if answer.status == "panne":        # une panne n'est pas une mauvaise réponse : on la rejouera
                outages += 1
                say(f"       problème technique, scénario à rejouer. {'; '.join(answer.problems)[:200]}")
                if outages >= MAX_OUTAGES:
                    raise Interrupted("Les modèles ne répondent plus, sans doute un quota atteint.")
                self.sleep(OUTAGE_PAUSE)
                continue
            outages = 0
            if tools := failed_tools(answer):
                say(f"       outil en panne : {', '.join(tools)}. Question à reposer au prochain lancement.")
            self.save(scenario, Record(scenario=scenario.id, fingerprint=fingerprint(scenario),
                                       date=datetime.now().isoformat(timespec="seconds"), answer=answer))

    def judge_all(self, scenarios: list[Scenario], metrics: JudgedMetrics, llm: JudgeLLM, say: Callable[[str], None]) -> None:
        asyncio.run(self._judge_all(scenarios, metrics, llm, say))

    async def _judge_all(self, scenarios, metrics, llm, say) -> None:
        for position, scenario in enumerate(scenarios, 1):
            if not (record := self.load(scenario)):
                continue
            todo = {name: score for name, score in metrics.plan(scenario, record.answer).items()
                    if name not in record.judged or record.judged[name].value is None}
            if todo:
                say(f"  {position}/{len(scenarios)}  {scenario.id}  {', '.join(todo)}")
            for name, score in todo.items():
                start = len(llm.calls)
                try:
                    record.judged[name] = await score()
                except JudgeUnavailable as exc:
                    raise Interrupted(f"Le juge ne répond plus, sans doute un quota atteint. ({exc})") from exc
                finally:
                    record.judge_calls += llm.calls[start:]
                    self.save(scenario, record)

    def _path(self, scenario: Scenario) -> Path:
        return self.folder / f"{scenario.id}.json"
