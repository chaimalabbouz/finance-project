"""Calculs exacts. L'agent écrit une formule avec des numéros de preuve, le code lit les valeurs et calcule."""
from __future__ import annotations

import ast
import operator
import re
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal, DivisionByZero, InvalidOperation, Overflow, localcontext
from typing import Literal

from pydantic import BaseModel, Field

from .contracts import Evidence
from .errors import ToolInputError
from .evidence import REFERENCE, EvidenceBook
from .formatting import PERCENT, POINTS, RATIO
from .tables import find_cells, read_cell

# Un montant doit venir d'une preuve. Seuls ces petits nombres sont permis : moyenne, mois, trimestres, jours.
CONSTANTS = {1, 2, 3, 4, 5, 6, 12, 100, 360, 365}
HAND_WRITTEN = re.compile(r"(?<!\w)(?<!\.)\d+(?:\.\d+)?(?!\w)(?!\.)")
OPERATIONS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv, ast.Pow: operator.pow}


class Calcul(BaseModel):
    nom: str = Field(description="Nom court sans espace, par exemple marge_nette_2024. Réutilisable dans les calculs suivants")
    formule: str = Field(description="Avec des numéros de preuve et + - * / ** ( ). Exemples : 'C4 / C1', '(C1 / C2) ** (1/3) - 1', 'T1_3_2 / C1'")
    format: Literal["pourcentage", "points", "ratio", "montant"] = Field(
        description="pourcentage : marge, taux, croissance. points : écart entre deux pourcentages. ratio : multiple. montant : dollars ou actions")


@dataclass
class Quantity:
    """Une valeur avec son unité, par exemple USD ou USD/action. Une unité vide veut dire : nombre pur."""

    value: Decimal
    unit: Counter[str] = field(default_factory=Counter)

    def __post_init__(self) -> None:
        self.unit = Counter({name: power for name, power in self.unit.items() if power})

    @classmethod
    def of(cls, value: Decimal, unit: str) -> Quantity:
        if unit in (PERCENT, POINTS, RATIO, ""):
            return cls(value)
        top, _, bottom = unit.partition("/")
        return cls(value, Counter({top: 1, **({bottom: -1} if bottom else {})}))

    @property
    def label(self) -> str:
        top = "·".join(name for name, power in self.unit.items() if power > 0)
        bottom = "·".join(name for name, power in self.unit.items() if power < 0)
        return f"{top}/{bottom}" if bottom else top


def identifier(name: str) -> str:
    return re.sub(r"\W+", "_", name.strip())


class Calculator:
    def __init__(self, book: EvidenceBook) -> None:
        self.book = book
        self.names: dict[str, Evidence] = {}

    def run(self, calcul: Calcul) -> tuple[Evidence, list[str]]:
        """Fait un calcul, lui donne un numéro R et signale les mélanges douteux."""
        formula = re.sub(r"[\[\]]", "", calcul.formule).replace("÷", "/").replace("×", "*").replace("−", "-").replace("^", "**").strip()
        formula = HAND_WRITTEN.sub(self._cell, formula)
        used: dict[str, Evidence] = {}
        try:
            with localcontext(prec=28):
                quantity = self._evaluate(ast.parse(formula, mode="eval").body, used)
        except SyntaxError:
            raise ToolInputError(f"Formule illisible : « {calcul.formule} ».") from None
        except (DivisionByZero, InvalidOperation, Overflow, ZeroDivisionError):
            raise ToolInputError(f"« {formula} » n'a pas de résultat (division par zéro ou puissance d'un nombre négatif).") from None
        if not used:
            raise ToolInputError("Une formule doit utiliser au moins une preuve, comme C1 ou R2.")
        if calcul.format != "montant" and quantity.unit:
            raise ToolInputError(f"« {formula} » donne des {quantity.label}, pas un {calcul.format}. Vérifie la formule.")
        # Les noms sont remplacés par les numéros : la formule montrée reste vérifiable.
        formula = re.sub(r"[A-Za-zÀ-ÿ_]\w*", lambda match: self.names[match[0]].id if match[0] in self.names else match[0], formula)
        units = {"pourcentage": PERCENT, "points": POINTS, "ratio": RATIO, "montant": quantity.label}
        item = self.book.add("resultat", f"{formula}|{calcul.format}", title=calcul.nom.replace("_", " "), text="", formula=formula,
                             value=quantity.value, unit=units[calcul.format], sources=list(used),
                             company=" et ".join(dict.fromkeys(source.company for source in used.values() if source.company)))
        self.names[identifier(calcul.nom)] = item
        durations = {source.months for source in used.values() if source.months}
        warnings = [f"{item.id} mélange des durées différentes ({', '.join(f'{months} mois' for months in sorted(durations))})"
                    ] if len(durations) > 1 else []
        return item, warnings

    def _cell(self, match: re.Match[str]) -> str:
        """Remplace un nombre écrit à la main par la case de tableau qui le contient : « 20930 » devient « T1_12_8 »."""
        number = Decimal(match[0])
        if number in CONSTANTS:
            return match[0]
        cells = [cell for item in list(self.book.items.values()) if item.kind == "tableau" for cell in find_cells(item, number)]
        if not cells:
            raise ToolInputError(f"Le nombre {match[0]} est écrit à la main et n'est dans aucun tableau trouvé. Utilise un numéro de preuve à la place.")
        if len(cells) > 1:
            raise ToolInputError(f"{match[0]} est dans plusieurs cases : {', '.join(cells[:8])}. Écris celle que tu veux.")
        return f"({cells[0]})" if cells[0].startswith("-") else cells[0]

    def _evaluate(self, node: ast.AST, used: dict[str, Evidence]) -> Quantity:
        if isinstance(node, ast.Constant) and type(node.value) is int:
            if node.value not in CONSTANTS:
                raise ToolInputError(f"Le nombre {node.value} est écrit à la main. Utilise un numéro de preuve à la place.")
            return Quantity(Decimal(node.value))
        if isinstance(node, ast.Name):
            return self._lookup(node.id, used)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            inner = self._evaluate(node.operand, used)
            return Quantity(-inner.value, inner.unit)
        if isinstance(node, ast.BinOp) and type(node.op) in OPERATIONS:
            return self._combine(type(node.op), self._evaluate(node.left, used), self._evaluate(node.right, used))
        raise ToolInputError("Une formule contient seulement des numéros de preuve, + - * / ** et des parenthèses.")

    def _lookup(self, name: str, used: dict[str, Evidence]) -> Quantity:
        if name in self.names:
            item = self.names[name]
        elif re.fullmatch(REFERENCE, name):
            item = self.book.get(name)
        else:
            raise ToolInputError(f"« {name} » n'est ni un numéro de preuve ni le nom d'un calcul précédent.")
        if item.kind == "tableau":
            value, unit, _ = read_cell(item, name)
            used[name] = item
            return Quantity.of(value, unit)
        if item.value is None:
            raise ToolInputError(f"{item.id} est un texte, pas un chiffre.")
        used[item.id] = item
        return Quantity.of(item.value, item.unit)

    @staticmethod
    def _combine(kind: type[ast.operator], left: Quantity, right: Quantity) -> Quantity:
        value = OPERATIONS[kind](left.value, right.value)
        if kind in (ast.Add, ast.Sub):
            if left.unit != right.unit:
                raise ToolInputError(f"Impossible d'additionner ou de soustraire « {left.label or 'nombre'} » et « {right.label or 'nombre'} ».")
            return Quantity(value, left.unit)
        if kind is ast.Pow:
            if left.unit or right.unit:
                raise ToolInputError("Une puissance demande des nombres sans unité, par exemple (C2 / C1) ** (1/3).")
            return Quantity(value)
        sign = 1 if kind is ast.Mult else -1
        powers = Counter(left.unit)
        for name, power in right.unit.items():
            powers[name] += sign * power
        return Quantity(value, powers)