"""Le parcours d'une question, avec LangGraph. Les trois agents sont trois blocs.

                    ┌──→ recherche ──┐
    orchestrateur ──┤                ├──→ orchestrateur ──→ controler ─── tout est prouvé ─────────→ fin
                    └──→ analyse ────┘                          ├── erreur : corriger → controler ─┤
                    (en même temps)                             └── encore une erreur : nettoyer ──┘
"""
from __future__ import annotations

from collections.abc import Sequence
from typing import Annotated, Any, TypedDict

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.runtime import Runtime
from langgraph.types import Send

from . import citations
from .agents import Agent
from .changes import prove_changes
from .config import AgentSettings
from .contracts import ReponseFinale
from .delegation import Delegate, summarize
from .errors import CallLimitReached
from .session import AgentContext, Handover, Session


class ChatState(TypedDict, total=False):
    question: str
    history: list[tuple[str, str]]              # ("user" ou "assistant", texte)
    messages: Annotated[list[AnyMessage], add_messages]     # la conversation interne de l'orchestrateur
    handovers: list[Handover]                   # tâches que l'orchestrateur vient de confier
    answer: ReponseFinale | None
    problems: list[citations.Problem]
    corrected: bool


def build_chat_graph(orchestrator: Agent[ReponseFinale], delegates: Sequence[Delegate], settings: AgentSettings) -> Any:
    def orchestrateur(state: ChatState, runtime: Runtime[Session]) -> ChatState:
        """Répond, ou confie des tâches. Il repasse ici quand les agents ont fini."""
        session = runtime.context
        messages = state.get("messages")
        if not messages:
            past = [HumanMessage(text) if role == "user" else AIMessage(text) for role, text in state.get("history", [])]
            messages = [*past, HumanMessage(state["question"])]
        context = session.orchestrator = session.orchestrator or AgentContext(session, orchestrator.name, settings.orchestrator_calls)
        context.handovers.clear()
        try:
            answer, messages = orchestrator.run(messages, context)
        except CallLimitReached:
            answer = answer_from_tasks(session)
        return {"answer": answer, "messages": messages, "handovers": list(context.handovers.values()), "corrected": False}

    def agent_node(delegate: Delegate) -> Any:
        def work(handover: Handover, runtime: Runtime[Session]) -> ChatState:
            return {"messages": [delegate.work(handover, runtime.context)]}
        return work

    def confier(state: ChatState) -> str | list[Send]:
        """Une tâche par agent : LangGraph les lance en même temps, et attend la fin de toutes."""
        return [Send(handover.agent, handover) for handover in state["handovers"]] or "controler"

    def controler(state: ChatState, runtime: Runtime[Session]) -> ChatState:
        session = runtime.context
        text = prove_changes(citations.clean(state["answer"].texte), session.book, session.calculator)
        answer = state["answer"].model_copy(update={"texte": text})
        return {"answer": answer, "problems": citations.check(answer, session.book)}

    def corriger(state: ChatState, runtime: Runtime[Session]) -> ChatState:
        errors = "\n".join(f"- {problem.reason}{f' Phrase : {problem.sentence}' if problem.sentence else ''}" for problem in state["problems"])
        request = HumanMessage(f"Le contrôle automatique a trouvé ces erreurs dans ta réponse :\n{errors}\n\n"
                               "Corrige seulement ces phrases avec les bonnes preuves, ou retire-les. Rends la réponse complète.")
        context = AgentContext(runtime.context, orchestrator.name, max_calls=1, round=2)
        try:
            answer, messages = orchestrator.run([*state["messages"], request], context)
        except CallLimitReached:
            return {"corrected": True}
        return {"answer": answer, "messages": messages, "corrected": True}

    def nettoyer(state: ChatState, runtime: Runtime[Session]) -> ChatState:
        return {"answer": citations.remove(state["answer"], state["problems"], runtime.context.book)}

    def suite(state: ChatState) -> str:
        if not state["problems"]:
            return END
        return "nettoyer" if state["corrected"] else "corriger"

    graph = StateGraph(ChatState, context_schema=Session)
    for node in (orchestrateur, controler, corriger, nettoyer):
        graph.add_node(node.__name__, node)
    for delegate in delegates:
        graph.add_node(delegate.name, agent_node(delegate))
        graph.add_edge(delegate.name, "orchestrateur")
    graph.add_edge(START, "orchestrateur")
    graph.add_conditional_edges("orchestrateur", confier, [*(delegate.name for delegate in delegates), "controler"])
    graph.add_conditional_edges("controler", suite, ["corriger", "nettoyer", END])
    graph.add_edge("corriger", "controler")
    graph.add_edge("nettoyer", END)
    return graph.compile()


def answer_from_tasks(session: Session) -> ReponseFinale:
    """L'orchestrateur n'a pas su conclure : on rend ce que les agents ont écrit, avec leurs preuves."""
    if session.tasks:
        return ReponseFinale(statut="partielle", texte="\n\n".join(record.result.reponse for record in session.tasks),
                             manque=[item for record in session.tasks for item in record.result.manque])
    figures = [summarize(item) for item in session.book.items.values() if item.kind in ("chiffre", "resultat")]
    if figures:
        return ReponseFinale(statut="partielle", texte="Voici les chiffres trouvés :\n" + "\n".join(f"- {line}" for line in figures),
                             manque=["L'analyse n'est pas terminée"])
    return ReponseFinale(statut="introuvable", texte="Je n'ai pas trouvé la réponse dans les documents.")
