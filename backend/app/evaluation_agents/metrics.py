"""Les métriques Ragas : lesquelles, sur quels scénarios, et avec quelles données."""
from __future__ import annotations

import math
import warnings
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from pydantic import BaseModel
from ragas.metrics.collections import (
    AgentGoalAccuracyWithReference,
    AnswerAccuracy,
    AnswerRelevancy,
    ContextPrecision,
    ContextRecall,
    Faithfulness,
    ToolCallAccuracy,
    ToolCallF1,
)

from app.agents.contracts import Answer
from app.agents.evidence import describe

from .judge import JudgeLLM, LocalEmbeddings
from .scenarios import Scenario
from .trace import as_messages, chosen_calls, conversation, expected_calls, only_orchestrator, response_text

CONTEXT_CHARS = 16_000      # environ 5 000 tokens, pour rester sous 8 000 tokens par minute chez Groq
RANKED_PASSAGES = 5         # ContextPrecision fait un appel par passage


class Score(BaseModel):
    value: float | None = None      # None : la métrique n'a pas pu être calculée
    detail: str = ""


@dataclass(frozen=True)
class Info:
    label: str
    question: str       # ce que la métrique mesure, en mots simples
    target: float       # objectif choisi pour ce projet, ce n'est pas une norme


RULES = {
    "tool_call_accuracy": Info("Tool Call Accuracy", "L'orchestrateur choisit-il le bon agent ou le bon outil ?", 0.85),
    "tool_call_f1": Info("Tool Call F1", "Tous les agents appellent-ils les bons outils, sans en oublier ni en ajouter ?", 0.80),
}
JUDGED = {
    "faithfulness": Info("Faithfulness", "Chaque affirmation est-elle prouvée par les textes trouvés ?", 0.90),
    "answer_relevancy": Info("Answer Relevancy", "La réponse parle-t-elle bien de la question ?", 0.75),
    "context_precision": Info("Context Precision", "Les passages utiles arrivent-ils en premier ?", 0.70),
    "context_recall": Info("Context Recall", "Tout ce qu'il fallait pour répondre a-t-il été trouvé ?", 0.80),
    "answer_accuracy": Info("Answer Accuracy", "La réponse dit-elle la même chose que la réponse attendue ?", 0.80),
    "agent_goal_accuracy": Info("Agent Goal Accuracy", "Le but de l'utilisateur est-il atteint à la fin ?", 0.85),
}
METRIC_INFO: dict[str, Info] = {**RULES, **JUDGED}


def read_contexts(answer: Answer) -> tuple[list[str], bool]:
    """Les textes lus, preuves citées en premier. Le second résultat dit si la limite de taille en a retiré."""
    first = list(answer.cited)
    for name in first:      # les chiffres utilisés par un calcul cité comptent aussi comme cités
        if name in answer.evidence:
            first += [source for source in answer.evidence[name].sources if source not in first]
    texts, size = [], 0
    for name in dict.fromkeys([*first, *answer.evidence]):
        if name not in answer.evidence:
            continue
        text = describe(answer.evidence[name])      # avec la valeur, comme l'agent l'a lue
        if texts and size + len(text) > CONTEXT_CHARS:
            return texts, True
        texts.append(text[:CONTEXT_CHARS])
        size += len(text)
    return texts, False


async def rule_scores(scenario: Scenario, answer: Answer) -> dict[str, Score]:
    """Les deux métriques Ragas sans LLM. Si plusieurs chemins sont bons, on garde le meilleur score."""
    if scenario.chemins is None:
        return {}
    chosen = chosen_calls(answer.steps)
    routing = only_orchestrator(chosen)
    paths = [expected_calls(path) for path in scenario.chemins]
    return {
        "tool_call_accuracy": await _best(ToolCallAccuracy(strict_order=False), routing, [only_orchestrator(p) for p in paths]),
        "tool_call_f1": await _best(ToolCallF1(), chosen, paths),
    }


async def _best(metric: ToolCallAccuracy | ToolCallF1, chosen, paths) -> Score:
    values = []
    for path in paths:
        if not path or not chosen:      # « aucun outil attendu et aucun appelé » est un bon choix, F1 rendrait 0
            values.append(float(not path and not chosen))
        else:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")     # Ragas prévient à l'écran que les nombres d'appels diffèrent
                values.append((await metric.ascore(user_input=as_messages(chosen), reference_tool_calls=path)).value)
    return Score(value=max(values), detail=" → ".join(call.name for call in chosen) or "aucun outil")


class JudgedMetrics:
    """Les métriques notées par un LLM."""

    def __init__(self, llm: JudgeLLM, embeddings: LocalEmbeddings) -> None:
        self.faithfulness = Faithfulness(llm=llm)
        # Une question générée au lieu de trois : trois fois moins d'appels, avec une note un peu moins stable.
        self.relevancy = AnswerRelevancy(llm=llm, embeddings=embeddings, strictness=1)
        self.precision = ContextPrecision(llm=llm)
        self.recall = ContextRecall(llm=llm)
        self.accuracy = AnswerAccuracy(llm=llm, max_retries=1)      # le juge relance déjà lui-même
        self.goal = AgentGoalAccuracyWithReference(llm=llm)

    def plan(self, scenario: Scenario, answer: Answer) -> dict[str, Callable[[], Awaitable[Score]]]:
        """Les métriques qui ont un sens pour ce scénario. Elles ne sont lancées que quand on les appelle."""
        question, reference = scenario.question, scenario.reference
        response = response_text(answer)
        plan = {"agent_goal_accuracy": lambda: _value(
            self.goal.ascore(user_input=conversation(scenario, answer), reference=reference))}
        if not scenario.expects_answer:
            return plan
        plan["answer_accuracy"] = lambda: _value(
            self.accuracy.ascore(user_input=question, response=response, reference=reference))
        if not scenario.historique:     # « Et en 2023 ? » ne veut rien dire sans la conversation
            plan["answer_relevancy"] = lambda: _value(self.relevancy.ascore(user_input=question, response=response))
        contexts, cut = read_contexts(answer)
        if not contexts:
            plan["context_recall"] = lambda: _fixed(0.0, "aucune preuve trouvée")
            return plan
        note = "textes les moins utiles retirés pour respecter la limite de taille" if cut else ""
        plan["faithfulness"] = lambda: _value(
            self.faithfulness.ascore(user_input=question, response=response, retrieved_contexts=contexts), note)
        plan["context_recall"] = lambda: _value(
            self.recall.ascore(user_input=question, retrieved_contexts=contexts, reference=reference), note)
        passages = [describe(item) for item in answer.evidence.values() if item.kind == "passage"][:RANKED_PASSAGES]
        if passages:
            plan["context_precision"] = lambda: _value(
                self.precision.ascore(user_input=question, reference=reference, retrieved_contexts=passages))
        return plan


async def _fixed(value: float, detail: str) -> Score:
    return Score(value=value, detail=detail)


async def _value(result: Awaitable, note: str = "") -> Score:
    try:
        value = float((await result).value)
    except Exception as exc:        # une note impossible ne doit pas arrêter toute la campagne
        return Score(detail=f"non calculée : {str(exc)[:200]}")
    if math.isnan(value):
        return Score(detail="non calculée : le juge n'a pas donné de note valable")
    return Score(value=min(max(value, 0.0), 1.0), detail=note)
