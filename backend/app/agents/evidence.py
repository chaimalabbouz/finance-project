"""Le carnet de preuves d'une question. Le code donne les numéros, jamais le LLM."""
from __future__ import annotations

import re
from collections import Counter
from threading import Lock
from typing import Any

from .contracts import Evidence
from .errors import ToolInputError
from .formatting import show

LETTERS = {"passage": "P", "tableau": "T", "chiffre": "C", "resultat": "R"}
REFERENCE = r"[PTCR]\d+(?:_\d+_\d+)?"          # P1, C4, ou T1_3_2 : tableau 1, ligne 3, colonne 2


class EvidenceBook:
    def __init__(self) -> None:
        self.items: dict[str, Evidence] = {}
        self._by_key: dict[tuple[str, str], str] = {}
        self._counts: Counter[str] = Counter()
        self._lock = Lock()           # les deux agents écrivent en même temps

    def add(self, kind: str, key: str, **fields: Any) -> Evidence:
        """La même source garde toujours le même numéro, quel que soit l'agent qui la trouve."""
        with self._lock:
            if known := self._by_key.get((kind, key)):
                return self.items[known]
            self._counts[kind] += 1
            item = Evidence(id=f"{LETTERS[kind]}{self._counts[kind]}", kind=kind, **fields)
            self.items[item.id] = item
            self._by_key[kind, key] = item.id
            return item

    def get(self, reference: str) -> Evidence:
        item = self.items.get(reference.strip().strip("[]").split("_")[0])
        if item is None:
            raise ToolInputError(f"La preuve « {reference} » n'existe pas. Numéros connus : {', '.join(self.items) or 'aucun'}")
        return item

    def origins(self, reference: str) -> list[Evidence]:
        """Les documents derrière une preuve. Pour un calcul : ceux de tous les chiffres utilisés."""
        item = self.get(reference)
        if item.kind != "resultat":
            return [item]
        return list({origin.id: origin for source in item.sources for origin in self.origins(source)}.values())


def references(text: str) -> list[str]:
    """Les numéros cités entre crochets, sans doublon : « [C1, C2] » et « [C1][C2] »."""
    groups = re.findall(rf"\[((?:{REFERENCE})(?:\s*[,;]\s*(?:{REFERENCE}))*)\]", text)
    return list(dict.fromkeys(reference for group in groups for reference in re.findall(REFERENCE, group)))


def describe(item: Evidence) -> str:
    """Ce que l'agent lit."""
    if item.kind == "chiffre":
        return f"[{item.id}] {item.title} = {show(item.value, item.unit)}" + (f" ({item.text})" if item.text else "")
    if item.kind == "resultat":
        return f"[{item.id}] {item.title} = {show(item.value, item.unit)} (calcul : {item.formula})"
    return f"[{item.id}] {item.text}"
