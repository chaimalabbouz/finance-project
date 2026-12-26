"""Contrôles faits par le code, sans LLM : même réponse, même note, à chaque fois et sans quota."""
from __future__ import annotations

from collections import Counter

from pydantic import BaseModel

from app.agents.citations import check
from app.agents.contracts import Answer, ReponseFinale
from app.agents.evidence import EvidenceBook

from .numbers import contains
from .scenarios import Scenario, company_code
from .trace import ALLOWED_TOOLS

# Limites du cahier des charges (partie 8) : appels au LLM par question.
MAX_CALLS = {"orchestrateur": 5, "recherche": 9, "analyse": 9}
LABELS = {
    "statut": "Bon type de réponse",
    "valeurs": "Chiffres justes",
    "citations": "Citations valides",
    "entreprises": "Preuves de la bonne entreprise",
    "droits": "Chaque agent garde ses outils",
    "limites": "Limite d'appels respectée",
}


class Check(BaseModel):
    ok: bool
    detail: str = ""


def run_checks(scenario: Scenario, answer: Answer) -> dict[str, Check]:
    """Un contrôle qui ne s'applique pas au scénario est absent du résultat."""
    checks = {"statut": Check(ok=answer.status in scenario.statuts,
                              detail=f"attendu : {' ou '.join(scenario.statuts)}, reçu : {answer.status}")}
    missing = [value.nom for value in scenario.valeurs if not contains(answer.text, value)]
    traps = [value.nom for value in scenario.pieges if contains(answer.text, value)]
    if scenario.valeurs:
        detail = f"manque : {', '.join(missing)}" if missing else ""
        checks["valeurs"] = Check(ok=not missing, detail=detail + (f" ; piège pris : {', '.join(traps)}" if missing and traps else ""))
    elif scenario.pieges:
        checks["valeurs"] = Check(ok=not traps, detail=f"piège pris : {', '.join(traps)}" if traps else "")
    checks["citations"] = _citations(scenario, answer)
    if scenario.entreprises and answer.cited:
        checks["entreprises"] = _companies(scenario, answer)
    wrong = sorted({f"{step.agent} a appelé {step.tool}" for step in answer.steps
                    if step.tool not in ALLOWED_TOOLS.get(step.agent, set())})
    checks["droits"] = Check(ok=not wrong, detail=", ".join(wrong))
    calls = Counter(call.agent for call in answer.calls if call.status == "ok")
    over = [f"{agent} : {count} appels pour {MAX_CALLS[agent]}" for agent, count in calls.items()
            if count > MAX_CALLS.get(agent, count)]
    checks["limites"] = Check(ok=not over, detail=", ".join(over))
    return checks


def _citations(scenario: Scenario, answer: Answer) -> Check:
    """Recontrôle le texte final. Une phrase déjà retirée par les agents est signalée, mais l'utilisateur ne la voit pas."""
    problems = []
    if answer.status != "panne":
        book = EvidenceBook()
        book.items = answer.evidence
        problems = [problem.reason for problem in check(ReponseFinale(statut=answer.status, texte=answer.text), book)]
    if scenario.statuts == ["hors_donnees"] and answer.cited:
        problems.append("une preuve est citée alors que la donnée n'existe pas")
    if problems:
        return Check(ok=False, detail=" ".join(dict.fromkeys(problems)))
    return Check(ok=True, detail=f"retiré avant la réponse : {' '.join(dict.fromkeys(answer.problems))}" if answer.problems else "")


def _companies(scenario: Scenario, answer: Answer) -> Check:
    cited = {company_code(answer.evidence[name].company) for name in answer.cited
             if name in answer.evidence and answer.evidence[name].company}
    extra = cited - set(scenario.entreprises)
    return Check(ok=not extra, detail=f"preuves d'une autre entreprise : {', '.join(sorted(extra))}" if extra else "")
