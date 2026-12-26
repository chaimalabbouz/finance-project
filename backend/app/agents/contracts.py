"""Les formes de données échangées : entre les agents, puis vers l'écran, les tests et le futur dashboard.

Les descriptions des champs sont lues par le LLM : elles font partie des consignes.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field

# --- entre les agents : écrit par le LLM, vérifié par le code -------------------------------


class Tache(BaseModel):
    """Une tâche confiée à un agent."""

    objectif: str = Field(min_length=5, description="Ce qu'il faut trouver ou calculer, en une phrase précise")
    entreprises: list[str] = Field(min_length=1, description="Codes des entreprises, par exemple ['AAPL', 'MSFT']")
    periodes: list[str] = Field(default_factory=list, description="Années ou trimestres : '2024', '2024-Q3'. Vide si non précisé")
    preuves: list[str] = Field(default_factory=list, description="Numéros déjà trouvés qui peuvent aider, par exemple ['T1', 'R3']")


class Resultat(BaseModel):
    """Rends ton résultat à l'orchestrateur. Appelle cet outil quand tu as fini."""

    reponse: str = Field(description="Le nécessaire en quelques phrases. Chaque affirmation porte son numéro de preuve : [C1], [P2]")
    preuves: list[str] = Field(default_factory=list, description="Les numéros de preuve utilisés")
    manque: list[str] = Field(default_factory=list, description="Ce qui n'a pas été trouvé, et ce qui a été essayé")

    @classmethod
    def from_text(cls, text: str) -> Resultat:
        return cls(reponse=text)


Statut = Literal["complete", "partielle", "introuvable", "hors_donnees", "precision", "conversation"]


class ReponseFinale(BaseModel):
    """Donne la réponse finale à l'utilisateur. Appelle cet outil quand tu as fini."""

    statut: Statut = Field(description=(
        "complete : tout est répondu et prouvé. partielle : une partie manque. introuvable : rien trouvé après recherche. "
        "hors_donnees : la donnée n'existe pas dans des documents SEC. precision : il faut une précision de l'utilisateur. "
        "conversation : salutation ou question sur ce que tu sais faire"))
    texte: str = Field(min_length=1, description="La réponse, dans la langue de la question. Chaque fait et chaque chiffre porte son numéro : [C1]")
    manque: list[str] = Field(default_factory=list, description="Ce qui manque, en phrases courtes pour l'utilisateur")

    @classmethod
    def from_text(cls, text: str) -> ReponseFinale:
        return cls(statut="complete", texte=text)


# --- ce que le code garde ------------------------------------------------------------------


class Evidence(BaseModel):
    """Une preuve numérotée. P : passage, T : tableau, C : chiffre officiel, R : résultat d'un calcul."""

    id: str
    kind: Literal["passage", "tableau", "chiffre", "resultat"]
    title: str
    text: str
    url: str = ""
    company: str = ""
    period: str = ""
    value: Decimal | None = None
    unit: str = ""
    months: int | None = None          # durée couverte par un chiffre, vide pour une valeur à une date
    formula: str = ""
    sources: list[str] = Field(default_factory=list)      # preuves utilisées par un calcul
    metadata: dict[str, Any] = Field(default_factory=dict)


class Step(BaseModel):
    """Un appel d'outil, dans l'ordre où il a commencé."""

    agent: str                         # orchestrateur, recherche ou analyse
    round: int                         # 1 ou 2 : le tour de l'agent
    tool: str
    arguments: dict[str, Any]
    status: Literal["ok", "repeated", "refused", "failed"] = "ok"
    evidence: list[str] = Field(default_factory=list)
    detail: str = ""
    seconds: float = 0


class LLMCall(BaseModel):
    """Un appel à un modèle, réussi ou non. Sert à compter les tokens par utilisateur."""

    agent: str
    provider: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    seconds: float = 0
    status: str = "ok"                 # ok, ou la raison de l'échec


class TaskRecord(BaseModel):
    agent: str
    round: int
    task: Tache
    result: Resultat


class Answer(BaseModel):
    """Tout ce que rend une question."""

    question_id: str
    question: str
    status: Statut | Literal["panne"]
    text: str                          # garde les numéros : « 24,0 % [R9] »
    missing: list[str] = Field(default_factory=list)
    evidence: dict[str, Evidence] = Field(default_factory=dict)      # tout ce que les outils ont trouvé
    cited: list[str] = Field(default_factory=list)                   # les numéros présents dans le texte
    tasks: list[TaskRecord] = Field(default_factory=list)
    steps: list[Step] = Field(default_factory=list)
    calls: list[LLMCall] = Field(default_factory=list)
    problems: list[str] = Field(default_factory=list)                # erreurs vues par le contrôle des citations
    seconds: float = 0

    @property
    def input_tokens(self) -> int:
        return sum(call.input_tokens for call in self.calls)

    @property
    def output_tokens(self) -> int:
        return sum(call.output_tokens for call in self.calls)
