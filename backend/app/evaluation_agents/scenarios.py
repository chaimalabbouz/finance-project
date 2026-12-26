"""Les scénarios de test et leurs réponses attendues, lus dans scenarios.json."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.agents.contracts import Statut
from app.rag.companies import COMPANIES, find_companies

SCENARIOS = Path(__file__).with_name("scenarios.json")
CIK_BY_CODE = {code: cik for cik, (_, code, _) in COMPANIES.items()}
WITH_ANSWER = {"complete", "partielle"}


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ExpectedValue(Strict):
    nom: str
    valeur: float                                       # en dollars entiers, en pourcents ou en nombre
    unite: Literal["USD", "%", "personnes"]
    tolerance: float | None = None                      # relative pour un montant, en points pour un pourcentage
    autres: list[float] = Field(default_factory=list)   # autres valeurs justes, si plusieurs formules existent
    calcul: str = ""                                    # l'opération, avec les chiffres du document


class ExpectedCall(Strict):
    agent: Literal["orchestrateur", "recherche", "analyse"]
    outil: str
    entreprises: list[str] = Field(default_factory=list)


class Proof(Strict):
    """Un texte qui doit exister dans la base, sinon le scénario ne peut pas réussir."""

    entreprise: str
    motif: str


class Scenario(Strict):
    id: str
    categorie: str
    rapide: bool
    but: str
    question: str
    historique: list[tuple[str, str]] = Field(default_factory=list)
    statuts: list[Statut]
    reference: str
    entreprises: list[str] = Field(default_factory=list)
    valeurs: list[ExpectedValue] = Field(default_factory=list)
    pieges: list[ExpectedValue] = Field(default_factory=list)
    chemins: list[list[ExpectedCall]] | None = None     # plusieurs chemins peuvent être bons. None : non noté
    base: list[Proof] = Field(default_factory=list)

    @property
    def expects_answer(self) -> bool:
        """Vrai si une réponse prouvée est la seule bonne issue. Sinon, noter les passages n'a pas de sens."""
        return set(self.statuts) <= WITH_ANSWER


def load_scenarios(quick: bool = False, only: list[str] | None = None) -> list[Scenario]:
    scenarios = [Scenario.model_validate(item) for item in json.loads(SCENARIOS.read_text(encoding="utf-8"))]
    if only:
        wanted = {name.upper() for name in only}
        if unknown := wanted - {scenario.id for scenario in scenarios}:
            raise ValueError(f"scénario inconnu : {', '.join(sorted(unknown))}")
        return [scenario for scenario in scenarios if scenario.id in wanted]
    return [scenario for scenario in scenarios if scenario.rapide or not quick]


def company_code(name: str) -> str:
    """« Apple », « AAPL » et « 0000320193 » donnent tous « AAPL »."""
    ciks = [name] if name in COMPANIES else find_companies(name)
    return COMPANIES[ciks[0]][1] if ciks else name.strip().upper()


def missing_proofs(scenarios: list[Scenario]) -> dict[str, list[Proof]]:
    """Cherche dans Postgres les textes attendus. Rend, par scénario, ceux qui manquent."""
    from app.rag.evaluation import good_chunks

    pairs = [(scenario.id, proof) for scenario in scenarios for proof in scenario.base]
    found = good_chunks([{"cik": CIK_BY_CODE[proof.entreprise], "content": proof.motif} for _, proof in pairs])
    missing: dict[str, list[Proof]] = {}
    for (name, proof), chunks in zip(pairs, found):
        if not chunks:
            missing.setdefault(name, []).append(proof)
    return missing
