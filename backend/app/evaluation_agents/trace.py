"""Relit le journal des agents : qui a appelé quel outil, et était-ce le bon choix ?

Le journal est écrit par les agents (Answer.steps). Ici on le lit seulement, on ne l'enregistre pas une deuxième fois.
"""
from __future__ import annotations

from typing import Any

from ragas.messages import AIMessage, HumanMessage, ToolCall, ToolMessage

from app.agents.contracts import Answer, Step
from app.agents.evidence import describe

from .numbers import without_citations
from .scenarios import ExpectedCall, Scenario, company_code

# Les outils que le cahier des charges donne à chaque agent (partie 3).
ALLOWED_TOOLS = {
    "orchestrateur": {"hybrid_search", "chercher_chiffres", "ouvrir_skill", "agent_recherche", "agent_analyse"},
    "recherche": {"hybrid_search", "lire_autour", "chercher_tableau", "ouvrir_skill"},
    "analyse": {"voir_disponible", "chercher_chiffres", "calculer", "ouvrir_skill"},
}
# Ces outils aident un agent sans changer le chemin suivi : les utiliser ou non n'est pas une erreur.
HELPERS = {"ouvrir_skill", "voir_disponible", "lire_autour", "chercher_tableau"}
EXCERPT = 300


def companies(arguments: dict[str, Any]) -> list[str]:
    value = arguments.get("entreprises") or arguments.get("entreprise") or []
    return sorted({company_code(str(name)) for name in ([value] if isinstance(value, str) else value)})


def _call(agent: str, tool: str, names: list[str]) -> ToolCall:
    return ToolCall(name=f"{agent}.{tool}", args={"entreprises": sorted(names)} if names else {})


def expected_calls(path: list[ExpectedCall]) -> list[ToolCall]:
    return [_call(item.agent, item.outil, item.entreprises) for item in path]


def chosen_calls(steps: list[Step]) -> list[ToolCall]:
    """Les choix d'outils, comparables à ceux attendus. Un même choix refait compte une fois.

    On garde l'agent, l'outil et les entreprises. Le texte cherché change à chaque essai : le comparer mot à mot
    donnerait zéro à une bonne recherche.
    """
    names: dict[str, set[str]] = {}
    for step in steps:
        if step.tool not in HELPERS:
            names.setdefault(f"{step.agent}.{step.tool}", set()).update(companies(step.arguments))
    return [ToolCall(name=name, args={"entreprises": sorted(found)} if found else {}) for name, found in names.items()]


def only_orchestrator(calls: list[ToolCall]) -> list[ToolCall]:
    return [call for call in calls if call.name.startswith("orchestrateur.")]


def as_messages(calls: list[ToolCall]) -> list[AIMessage]:
    return [AIMessage(content="", tool_calls=calls)]


def response_text(answer: Answer) -> str:
    """Ce que lit l'utilisateur, sans les numéros de preuve : la réponse, puis ce qui manque."""
    missing = "\nCe qui manque : " + " ; ".join(answer.missing) if answer.missing else ""
    return without_citations(answer.text) + missing


def conversation(scenario: Scenario, answer: Answer) -> list[HumanMessage | AIMessage | ToolMessage]:
    """La conversation complète, au format Ragas, pour juger si le but est atteint."""
    messages: list[HumanMessage | AIMessage | ToolMessage] = [
        HumanMessage(content=text) if role == "user" else AIMessage(content=text) for role, text in scenario.historique]
    messages.append(HumanMessage(content=scenario.question))
    for step in answer.steps:
        messages.append(AIMessage(content="", tool_calls=[ToolCall(name=f"{step.agent}.{step.tool}", args=step.arguments)]))
        texts = [f"{describe(answer.evidence[name])[:EXCERPT]}" for name in step.evidence[:3] if name in answer.evidence]
        messages.append(ToolMessage(content=" | ".join(texts) or step.detail[:EXCERPT] or step.status))
    messages.append(AIMessage(content=response_text(answer)))
    return messages
