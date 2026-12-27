"""« Voir comment j'ai trouvé » : traduit les outils des agents en phrases simples, sans aucun nom technique."""
from __future__ import annotations

from collections.abc import Callable, Mapping
from threading import Lock
from typing import Any

from app.agents.contracts import Step
from app.api.schemas.chat import StepItem

# Un outil absent de cette liste reste caché.
ACTIONS = {
    "hybrid_search": ("recherche", "Recherche dans les documents"),
    "lire_autour": ("lecture", "Lecture du passage en entier"),
    "chercher_tableau": ("tableau", "Recherche d'un tableau"),
    "chercher_chiffres": ("chiffres", "Lecture des chiffres officiels"),
    "voir_disponible": ("verification", "Vérification des données disponibles"),
    "calculer": ("calcul", "Calcul"),
    "ouvrir_skill": ("methode", "Consultation de la méthode"),
}
SEARCHED = ("texte", "mesures", "segment", "entreprises", "entreprise", "periodes", "types")     # dans l'ordre de l'affichage
MAX_DETAIL = 300


class StepFeed:
    """Reçoit chaque étape des agents, garde celles à montrer et les envoie tout de suite. Les agents travaillent dans plusieurs fils."""

    def __init__(self, send: Callable[[StepItem], None]) -> None:
        self.items: list[StepItem] = []
        self._send, self._lock = send, Lock()

    def __call__(self, step: Step) -> None:
        if step.tool not in ACTIONS or step.status not in ("ok", "failed"):
            return
        action, label = ACTIONS[step.tool]
        with self._lock:
            item = StepItem(n=len(self.items) + 1, action=action, label=label, detail=describe(step.arguments), status=step.status,
                            evidence_count=len(step.evidence), seconds=round(step.seconds, 1))
            self.items.append(item)
            self._send(item)


def describe(arguments: Mapping[str, Any]) -> str:
    """Ce qui a été cherché : « revenu · AAPL · 2024, 2023 ». Pour un calcul : les formules."""
    parts = [words(arguments.get(name)) for name in SEARCHED]
    parts[1] = parts[1].replace("_", " ")                    # « resultat_net » devient « resultat net »
    calculations = arguments.get("calculs")
    if isinstance(calculations, list):
        parts.append(", ".join(str(item["formule"]) for item in calculations if isinstance(item, Mapping) and item.get("formule")))
    text = " · ".join(part for part in parts if part)
    return text if len(text) <= MAX_DETAIL else f"{text[:MAX_DETAIL].rstrip()}…"


def words(value: Any) -> str:
    return ", ".join(map(str, value)) if isinstance(value, (list, tuple)) else str(value or "")
