"""Le catalogue des mesures : il dit au code où est un chiffre. Les skills disent à l'agent comment l'analyser."""
from __future__ import annotations

from difflib import get_close_matches
from pathlib import Path

import yaml
from pydantic import BaseModel

MEASURES = Path(__file__).with_name("measures.yaml")


class Measure(BaseModel):
    id: str
    nom: str
    concepts: list[str]
    conseil: str = ""
    fiche: str = ""
    par_action: bool = False


class Catalog:
    def __init__(self, path: Path = MEASURES) -> None:
        entries = yaml.safe_load(path.read_text(encoding="utf-8"))
        self.measures = {name: Measure(id=name, **entry) for name, entry in entries.items()}

    def find(self, name: str) -> Measure:
        """Une mesure du catalogue, sinon un nom us-gaap donné directement par l'agent."""
        clean = name.strip()
        per_share = any(clean in measure.concepts for measure in self.measures.values() if measure.par_action)
        return self.measures.get(clean.lower()) or Measure(id=clean, nom=clean, concepts=[clean], conseil=self._suggest(clean), par_action=per_share)

    def _suggest(self, name: str) -> str:
        close = get_close_matches(name.lower(), self.measures, n=3, cutoff=0.5)
        return f"Mesures proches : {', '.join(close)}" if close else "Cherche son nom avec voir_disponible."

    def describe(self) -> str:
        return ", ".join(self.measures)
