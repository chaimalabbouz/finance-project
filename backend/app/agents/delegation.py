"""Comment l'orchestrateur confie une tâche à un autre agent.

1. L'orchestrateur appelle l'outil `agent_analyse` ou `agent_recherche` : `hand_over` vérifie la tâche et la met en attente.
2. Le graphe envoie la tâche au bloc de cet agent : `work` la fait, et son résultat remplace la réponse provisoire de l'outil.
"""
from __future__ import annotations

import logging
import time
from typing import Any

from langchain_core.messages import HumanMessage, ToolMessage
from langchain_core.tools import BaseTool, StructuredTool

from .agents import Agent
from .contracts import Evidence, Resultat, Tache, TaskRecord
from .corpus import Corpus
from .errors import CallLimitReached, ModelsUnavailable, ToolInputError
from .evidence import describe, references
from .session import AgentContext, Handover, Session
from .tools import Runtime

log = logging.getLogger(__name__)
MAX_GIVEN = 30


class Delegate:
    """Un agent à qui l'orchestrateur peut confier une tâche."""

    def __init__(self, agent: Agent[Resultat], description: str, calls: tuple[int, ...], kinds: tuple[str, ...], corpus: Corpus) -> None:
        """`calls` : appels LLM permis à chaque tour. `kinds` : les preuves déjà trouvées qui évitent une recherche à cet agent."""
        self.name, self.agent, self.description = agent.name, agent, description
        self.calls, self.kinds, self.corpus = calls, kinds, corpus

    def as_tool(self) -> BaseTool:
        return StructuredTool.from_function(self.hand_over, name=f"agent_{self.name}", description=self.description, args_schema=Tache)

    def hand_over(self, runtime: Runtime, **fields: Any) -> ToolMessage:
        task, context, call = Tache(**fields), runtime.context, runtime.tool_call_id
        for reference in task.preuves:
            context.session.book.get(reference)         # refuse un numéro inconnu
        turn = context.session.next_round(self.name)
        if turn > len(self.calls):
            raise ToolInputError(f"agent_{self.name} a déjà fait ses {len(self.calls)} tours. Réponds avec ce que tu as.")
        context.handovers[call] = Handover(self.name, task, turn, call)
        return self._message(call, "Tâche confiée.")

    def work(self, handover: Handover, session: Session) -> ToolMessage:
        """Fait la tâche. Une panne de cet agent n'arrête pas la question, sauf si plus aucun LLM ne répond."""
        step, started = handover.step, time.perf_counter()
        try:
            result = self._run(handover, session)
        except ModelsUnavailable:
            step.status, step.detail = "failed", "aucun modèle LLM disponible"
            raise
        except Exception as exc:
            log.exception("L'agent %s a échoué", self.name)
            step.status, step.detail = "failed", f"{type(exc).__name__}: {str(exc)[:200]}"
            session.orchestrator.forget(step)
            return self._message(handover.call, "Panne technique de cet agent. Continue sans lui, et signale-le dans `manque`.")
        finally:
            step.seconds = time.perf_counter() - started
            session.add_step(step)
        used = [session.book.items[name] for name in cited(result) if name in session.book.items]
        step.evidence = [item.id for item in used]
        lines = [f"Résultat de agent_{self.name} :", result.reponse]
        if used:
            lines += ["Preuves utilisées :", *map(summarize, used)]
        if result.manque:
            lines += ["Ce qui manque :", *(f"- {item}" for item in result.manque)]
        return self._message(handover.call, "\n".join(lines))

    def _run(self, handover: Handover, session: Session) -> Resultat:
        task, context = handover.task, AgentContext(session, self.name, self.calls[handover.round - 1], handover.round)
        given = {item.id: item for item in (*map(session.book.get, task.preuves), *self._already_found(task, session.orchestrator))}
        try:
            result, _ = self.agent.run([HumanMessage(write_task(task, context.show(list(given.values()))))], context)
        except CallLimitReached:
            result = unfinished(context)
        session.tasks.append(TaskRecord(agent=self.name, round=handover.round, task=task, result=result))
        return result

    def _already_found(self, task: Tache, caller: AgentContext) -> list[Evidence]:
        """Les chiffres de ces entreprises, ou les textes que l'orchestrateur a lus lui-même. Il oublie souvent de les transmettre."""
        try:
            names = {company.name for company in self.corpus.find(task.entreprises)}
        except ToolInputError:
            return []
        items = [item for item in list(caller.session.book.items.values()) if item.kind in self.kinds and names & set(item.company.split(" et "))]
        if "passage" in self.kinds:
            items = [item for item in items if item.id in caller.seen]
        return items[-MAX_GIVEN:]

    def _message(self, call: str, text: str) -> ToolMessage:
        """Même `id` pour la réponse provisoire et le résultat : dans la conversation, le deuxième remplace la première."""
        return ToolMessage(text, id=f"resultat-{call}", tool_call_id=call, name=f"agent_{self.name}")


def write_task(task: Tache, evidence: str) -> str:
    lines = [f"Tâche : {task.objectif}", f"Entreprises : {', '.join(task.entreprises)}",
             f"Périodes : {', '.join(task.periodes) or 'non précisées'}"]
    return "\n".join(lines) + (f"\n\nPreuves déjà trouvées, à utiliser sans les redemander :\n{evidence}" if evidence else "")


def cited(result: Resultat) -> list[str]:
    found = [reference.split("_")[0] for reference in references(result.reponse)]
    return list(dict.fromkeys([*found, *(item.strip("[] ").split("_")[0] for item in result.preuves)]))


def summarize(item: Evidence) -> str:
    """Un chiffre en entier, mais seulement le titre d'un passage : l'orchestrateur garde un contexte court."""
    return describe(item) if item.kind in ("chiffre", "resultat") else f"[{item.id}] {item.title}"


def unfinished(context: AgentContext) -> Resultat:
    """L'agent a atteint sa limite : on garde ce que ses outils ont trouvé."""
    names = list(dict.fromkeys(name for step in context.done.values() for name in step.evidence))
    return Resultat(reponse="L'agent s'est arrêté avant de conclure. Voici ce que ses outils ont trouvé, sans analyse.",
                    preuves=names, manque=["La tâche n'est pas terminée"])
