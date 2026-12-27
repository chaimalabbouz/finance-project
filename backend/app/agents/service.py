"""Le point d'entrée du chatbot. Le terminal l'utilise aujourd'hui, l'API l'utilisera ensuite de la même façon.

    assistant = FinancialAssistant.from_settings()
    answer = assistant.ask("Quel est le revenu d'Apple en 2024 ?", user_id="cyr")
"""
from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import Any

from .agents import Agent
from .catalog import Catalog
from .config import AgentSettings
from .contracts import Answer, ReponseFinale, Resultat
from .corpus import Corpus
from .database import Database
from .delegation import Delegate
from .errors import ModelsUnavailable
from .evidence import references
from .facts import FactStore
from .graph import build_chat_graph
from .llm import ModelChain
from .passages import PassageSearch
from .prompts import load_prompt
from .session import OnStep, Session
from .skills import SkillLibrary
from .tools import Toolbox
from .usage import UsageStore

log = logging.getLogger(__name__)
HISTORY_MESSAGES, HISTORY_CHARACTERS = 6, 1500
OUTAGE = "Problème technique : un service ne répond pas en ce moment. Ta question n'est pas en cause, réessaie dans quelques minutes."
SEARCH_TASK = ("Confie une tâche à l'agent de recherche : trouver des textes, des causes, des comparaisons de documents, ou un chiffre "
               "dans un tableau. Il ne calcule pas.")
SUMMARY = "Résumé du début de notre discussion. Ses chiffres ne sont pas des preuves : recherche-les de nouveau si tu en as besoin.\n"
ANALYSIS_TASK = ("Confie une tâche à l'agent d'analyse : trouver des chiffres officiels et faire des calculs (marges, évolutions, ratios, "
                 "ROIC). Il n'explique pas les causes.")


class FinancialAssistant:
    """Garde les connexions et les modèles. Une seule instance sert toutes les questions, même en parallèle."""

    def __init__(self, toolbox: Toolbox, models: ModelChain, settings: AgentSettings, usage: UsageStore | None = None) -> None:
        self.settings, self.models, self.usage = settings, models, usage
        texts = {"entreprises": toolbox.corpus.describe(), "mesures": toolbox.catalog.describe(), "fiches": toolbox.skills.describe()}

        def agent(name: str, tools: list[Any], result_type: type) -> Agent:
            return Agent(name, load_prompt(name, **texts), tools, result_type, models)

        search = agent("recherche", toolbox.select("hybrid_search", "lire_autour", "chercher_tableau", "ouvrir_skill"), Resultat)
        analysis = agent("analyse", toolbox.select("voir_disponible", "chercher_chiffres", "calculer", "ouvrir_skill"), Resultat)
        delegates = [Delegate(search, SEARCH_TASK, settings.search_calls, ("passage", "tableau"), toolbox.corpus),
                     Delegate(analysis, ANALYSIS_TASK, settings.analysis_calls, ("chiffre", "resultat"), toolbox.corpus)]
        orchestrator = agent("orchestrateur", [*toolbox.select("hybrid_search", "chercher_chiffres", "ouvrir_skill"),
                                               *(delegate.as_tool() for delegate in delegates)], ReponseFinale)
        self.graph = build_chat_graph(orchestrator, delegates, settings)

    @classmethod
    def from_settings(cls, settings: AgentSettings | None = None, database: Database | None = None) -> FinancialAssistant:
        """L'API donne sa propre `database`, avec un compte aux droits limités."""
        settings, database = settings or AgentSettings(), database or Database()
        toolbox = Toolbox(Corpus.load(database), Catalog(), FactStore(database), PassageSearch.from_settings(settings, database),
                          SkillLibrary(), settings)
        return cls(toolbox, ModelChain.from_settings(settings), settings, UsageStore(database))

    def ask(self, question: str, user_id: str = "local", conversation_id: str | None = None,
            history: Sequence[tuple[str, str]] = (), on_step: OnStep | None = None, *, question_id: str | None = None,
            summary: str = "", keep_text: bool = True) -> Answer:
        """`history` contient les messages précédents : ("user", texte) ou ("assistant", texte).
        `on_step` est appelé après chaque outil, pour montrer l'avancement.
        `summary` résume les messages plus anciens. Avec `keep_text=False`, le suivi des tokens ne garde aucun texte.
        """
        session = Session(question, self.settings.time_limit, user_id, conversation_id, on_step,
                          **({"id": question_id} if question_id else {}))
        recent = [(role, text[:HISTORY_CHARACTERS]) for role, text in history[-HISTORY_MESSAGES:]]
        if summary:
            recent = [("user", SUMMARY + summary), ("assistant", "C'est noté."), *recent]
        problems: list[str] = []
        try:
            # Un modèle local ne sert qu'un agent à la fois : les lancer ensemble les ferait seulement attendre l'un derrière l'autre.
            config = {"max_concurrency": 1} if self.settings.local else {}
            state = self.graph.invoke({"question": question, "history": recent}, context=session, config=config)
            final: ReponseFinale = state["answer"]
            problems = [problem.reason for problem in state["problems"]]
        except ModelsUnavailable as exc:
            final, problems = None, [str(exc)]
        except Exception as exc:
            log.exception("La question %s a échoué", session.id)
            final, problems = None, [f"{type(exc).__name__}: {str(exc)[:300]}"]
        failed = [step.detail for step in session.steps if step.status == "failed"]
        if final is None or (final.statut == "introuvable" and failed):      # une panne n'est pas une absence de réponse
            status, text, missing = "panne", OUTAGE, []
            problems += failed
        else:
            status, text, missing = final.statut, final.texte, final.manque
        answer = Answer(
            question_id=session.id, question=question, status=status, text=text, missing=missing, evidence=session.book.items,
            cited=list(dict.fromkeys(name.split("_")[0] for name in references(text))), tasks=session.tasks,
            steps=session.steps, calls=session.calls, problems=problems, seconds=session.seconds)
        if self.usage:
            self.usage.save(answer, user_id, conversation_id, keep_text)
        return answer
