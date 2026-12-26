"""La mémoire de travail d'une question : preuves, outils déjà appelés, tâches, appels LLM."""
from __future__ import annotations

import json
import re
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from threading import Lock
from typing import Any
from uuid import uuid4

from .calculator import Calculator
from .contracts import Evidence, LLMCall, Step, Tache, TaskRecord
from .evidence import EvidenceBook, describe

OnStep = Callable[[Step], None]
SEARCHES = ("hybrid_search", "chercher_tableau")
SAME_SEARCH = 0.8               # part de mots en commun à partir de laquelle deux recherches sont la même
# Après ces mots vient une cause que l'agent suppose. Avant, il y a ce qu'il cherche vraiment.
CAUSE = re.compile(r"\b(?:due|driven|because|attributable|resulting|result of|reflecting)\b")
# Ces mots tournent la phrase sans dire ce qu'on cherche.
FILLERS = {
    "a", "an", "and", "as", "at", "by", "during", "for", "from", "in", "into", "its", "of", "on", "or", "our", "than", "that", "the", "their",
    "this", "to", "versus", "vs", "was", "were", "which", "with", "increase", "increased", "decrease", "decreased", "change", "changed",
    "higher", "lower", "rise", "rose", "fall", "fell", "grow", "grew", "growth", "decline", "declined", "improved", "primarily", "mainly",
    "partially", "compared", "fiscal", "year"}


def idea(text: str) -> set[str]:
    """Les mots qui disent ce qu'on cherche. « Operating income increased in 2024 due to » donne « operating », « income » et « 2024 »."""
    text = text.lower()
    for part in (CAUSE.split(text)[0], text):
        if words := {word.rstrip("s") for word in re.findall(r"\w{2,}", part) if word not in FILLERS}:
            return words
    return set()


@dataclass
class Handover:
    """Une tâche confiée à un agent, en attente dans le graphe."""

    agent: str
    task: Tache
    round: int
    call: str                       # l'appel d'outil de l'orchestrateur qui attend le résultat
    step: Step | None = None        # sa ligne dans le journal


@dataclass
class Session:
    """Partagée par l'orchestrateur et les deux agents pendant une question."""

    question: str
    timeout: float
    user_id: str = "local"
    conversation_id: str | None = None
    on_step: OnStep | None = None
    id: str = field(default_factory=lambda: str(uuid4()))
    book: EvidenceBook = field(default_factory=EvidenceBook)
    tasks: list[TaskRecord] = field(default_factory=list)
    steps: list[Step] = field(default_factory=list)
    calls: list[LLMCall] = field(default_factory=list)
    started: float = field(default_factory=time.monotonic)

    def __post_init__(self) -> None:
        self.orchestrator: AgentContext | None = None       # sa mémoire, gardée d'un passage dans le graphe à l'autre
        self.calculator = Calculator(self.book)
        self._rounds: Counter[str] = Counter()
        self._lock = Lock()

    @property
    def seconds(self) -> float:
        return time.monotonic() - self.started

    @property
    def out_of_time(self) -> bool:
        return self.seconds > self.timeout

    def next_round(self, agent: str) -> int:
        with self._lock:
            self._rounds[agent] += 1
            return self._rounds[agent]

    def add_step(self, step: Step) -> None:
        self.steps.append(step)
        if self.on_step:
            self.on_step(step)


@dataclass
class AgentContext:
    """Ce qu'un agent a déjà fait et déjà lu. Un nouvel objet pour chaque tâche, car sa conversation recommence à zéro."""

    session: Session
    agent: str
    max_calls: int
    round: int = 1
    calls: int = 0
    seen: set[str] = field(default_factory=set)            # preuves et fiches déjà affichées à cet agent
    done: dict[str, Step] = field(default_factory=dict)    # appels d'outils déjà faits
    searches: dict[str, list[tuple[set[str], Step]]] = field(default_factory=dict)     # mots déjà cherchés, par filtres
    handovers: dict[str, Handover] = field(default_factory=dict)       # tâches qu'il vient de confier
    lock: Any = field(default_factory=Lock)                # Any : Pydantic lit cette classe et ne connaît pas Lock

    def repeated(self, tool: str, arguments: dict[str, Any], step: Step) -> Step | None:
        """L'appel déjà fait qui donne la même chose, ou None. Alors `step` est retenu pour les appels suivants."""
        key = f"{tool} {json.dumps(arguments, sort_keys=True, ensure_ascii=False).lower()}"
        filters = {name: sorted(value, key=str) if isinstance(value, list) else value for name, value in arguments.items() if name != "texte"}
        group = f"{tool} {json.dumps(filters, sort_keys=True, ensure_ascii=False).lower()}"
        words = idea(arguments["texte"]) if tool in SEARCHES and isinstance(arguments.get("texte"), str) else set()
        with self.lock:
            if key in self.done:
                return self.done[key]
            if words:
                earlier = self.searches.setdefault(group, [])
                for before, its_step in earlier:
                    if len(words & before) > SAME_SEARCH * len(words | before):
                        return its_step
                earlier.append((words, step))
            self.done[key] = step
        return None

    def forget(self, step: Step) -> None:
        """Une panne n'interdit pas de réessayer plus tard."""
        with self.lock:
            self.done = {key: done for key, done in self.done.items() if done is not step}
            self.searches = {group: [search for search in searches if search[1] is not step] for group, searches in self.searches.items()}

    def show(self, items: list[Evidence]) -> str:
        """Un texte déjà lu par cet agent n'est pas renvoyé : son numéro suffit."""
        with self.lock:
            fresh = [item for item in items if item.id not in self.seen]
            known = [item.id for item in items if item.id in self.seen]
            self.seen.update(item.id for item in fresh)
        separator = "\n\n" if any(item.kind in ("passage", "tableau") for item in fresh) else "\n"
        parts = [separator.join(describe(item) for item in fresh)] if fresh else []
        if known:
            parts.append(f"Déjà affichés plus haut : {', '.join(known)}")
        return "\n\n".join(parts)

    def first_time(self, name: str) -> bool:
        with self.lock:
            fresh = name not in self.seen
            self.seen.add(name)
            return fresh
