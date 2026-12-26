"""Vérifie les variations que le modèle a écrites sans les calculer : « le revenu progresse de 2,0 % [C1][C2] ».

Si la variation est juste, le code fait le calcul, lui donne un numéro R et l'ajoute dans la phrase. Si elle est fausse, il ne change rien
et le contrôle des citations la signale. Une variation compare toujours la même mesure, sur la même durée.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from .calculator import Calcul, Calculator
from .citations import FIGURE, contains, mask, needs_check, same_value, sentences, with_sources
from .contracts import Evidence
from .evidence import REFERENCE, EvidenceBook, references
from .formatting import PERCENT, POINTS, RATIO

SAME_PERIOD = 45            # jours : deux entreprises finissent rarement leur année le même jour
SIGNS = {"+": 1, "-": -1, "−": -1}


@dataclass(frozen=True)
class Nature:
    """Ce que mesure une preuve. Deux preuves avec le même `what` se comparent."""

    what: str
    company: str
    end: date


def nature(item: Evidence, book: EvidenceBook) -> Nature | None:
    """Pour un calcul : sa formule, avec la nature de chaque chiffre à la place de son numéro."""
    if item.kind == "chiffre" and "measure" in item.metadata:
        return Nature(f"{item.metadata['measure']}, {item.months} mois", item.company, date.fromisoformat(item.metadata["end"]))
    if item.kind != "resultat":
        return None
    parts = {name: nature(book.get(name), book) for name in re.findall(REFERENCE, item.formula)}
    if not parts or None in parts.values() or len({part.company for part in parts.values()}) > 1:
        return None
    end = max(part.end for part in parts.values())
    what = re.sub(REFERENCE, lambda match: f"<{parts[match[0]].what}, {round((end - parts[match[0]].end).days / 30.44)} mois avant>", item.formula)
    return Nature(what, next(iter(parts.values())).company, end)


def pairs(cited: list[Evidence], book: EvidenceBook) -> Iterator[tuple[Evidence, Evidence, bool]]:
    """(récent, ancien, vrai) pour deux périodes d'une entreprise ; (l'un, l'autre, faux) pour deux entreprises à la même période.
    Une seule des deux périodes suffit dans la phrase : le calcul ajouté montre les deux.
    """
    natures = {name: found for name, item in list(book.items.items()) if (found := nature(item, book))}
    names = [item.id for item in cited if item.id in natures]
    for name in names:
        for other, theirs in natures.items():
            ours = natures[name]
            if other == name or theirs.what != ours.what or book.items[other].unit != book.items[name].unit:
                continue
            if theirs.company == ours.company and theirs.end != ours.end:
                recent, old = (name, other) if ours.end > theirs.end else (other, name)
                yield book.items[recent], book.items[old], True
            elif theirs.company != ours.company and other in names and abs((theirs.end - ours.end).days) <= SAME_PERIOD:
                yield book.items[name], book.items[other], False


def calculation(match: re.Match[str], first: Evidence, second: Evidence, over_time: bool) -> tuple[Decimal, Calcul] | None:
    """Le calcul que la phrase semble faire : un écart en points, une évolution en pourcentage, ou un écart en montant."""
    rate = first.unit in (PERCENT, POINTS, RATIO)
    if match["percent"] and re.match(r"(?:percentage )?p(?:oin)?ts?\b", match["percent"], re.I):
        if not rate:
            return None
        value, formula, kind, name = first.value - second.value, f"{first.id} - {second.id}", "points", "écart"
    elif match["percent"]:
        if rate or not over_time or second.value <= 0:            # une évolution depuis une perte ne veut rien dire
            return None
        value, formula, kind, name = first.value / second.value - 1, f"{first.id} / {second.id} - 1", "pourcentage", "évolution"
    else:
        if rate:
            return None
        value, formula, kind, name = first.value - second.value, f"{first.id} - {second.id}", "montant", "écart"
    return value, Calcul(nom=f"{name} : {label(first)} par rapport à {label(second)}", formule=formula, format=kind)


def label(item: Evidence) -> str:
    return item.title if item.kind == "chiffre" else f"{item.title} [{item.id}]"


def prove_changes(text: str, book: EvidenceBook, calculator: Calculator) -> str:
    return "\n".join(" ".join(_prove(sentence, book, calculator) for sentence in line) for line in sentences(text))


def _prove(sentence: str, book: EvidenceBook, calculator: Calculator) -> str:
    known = [name for name in references(sentence) if name.split("_")[0] in book.items]
    proofs = with_sources(known, book)
    for match in reversed(list(FIGURE.finditer(mask(sentence)))):         # depuis la fin : les positions restent bonnes
        if not needs_check(match) or any(contains(item, match) for item in proofs):
            continue
        sign = SIGNS.get(sentence[match.start() - 1]) if match.start() else None
        for first, second, over_time in pairs(proofs, book):
            found = calculation(match, first, second, over_time)
            if found and same_value(found[0], match) and (sign is None or sign * found[0] >= 0):
                item, _ = calculator.run(found[1])
                end = match.start() + len(match[0].rstrip())
                sentence = f"{sentence[:end]} [{item.id}]{sentence[end:]}"
                break
    return sentence
