"""Lecture d'une case dans un tableau déjà découpé par `app.rag.chunking`."""
from __future__ import annotations

import re
from decimal import Decimal

from app.rag.chunking import CHECK_UNIT

from .contracts import Evidence
from .errors import ToolInputError
from .formatting import PERCENT

AMOUNT = re.compile(r"\(?-?\s*[$€£¥]?\s*\(?(\d[\d,]*(?:\.\d+)?)\s*\)?\s*(%?)\s*\)?\s*(%?)")
PER_SHARE = re.compile(r"per (?:common |diluted |basic )?share|earnings per|dividends? per", re.I)


def number_lines(content: str) -> str:
    """Ajoute le numéro de chaque ligne de montants, pour que l'agent puisse désigner une case."""
    return "\n".join(f"{i}. {line}" if " | " in line and not line.startswith("Columns:") else line
                     for i, line in enumerate(content.split("\n"), 1))


def read_cell(table: Evidence, reference: str) -> tuple[Decimal, str, str]:
    """« T1_3_2 » : ligne 3, deuxième montant. Rend la valeur en unités, l'unité et le nom de la ligne."""
    try:
        _, line_number, column = reference.split("_")
        label, *cells = table.metadata["content"].split("\n")[int(line_number) - 1].split(" | ")
        text = cells[int(column) - 1].strip() if int(column) >= 1 else ""
    except (ValueError, IndexError):
        raise ToolInputError(f"« {reference} » ne désigne pas une case. Écris T1_3_2 pour la ligne 3 et le 2e montant du tableau T1.") from None
    match = AMOUNT.fullmatch(text)
    if not match:
        raise ToolInputError(f"La case {reference} contient « {text} », qui n'est pas un nombre.")
    value = Decimal(match[1].replace(",", "")) * (-1 if "(" in text or "-" in text else 1)
    if "%" in text:
        return value / 100, PERCENT, label
    if CHECK_UNIT in label:
        raise ToolInputError(f"L'unité de la ligne « {label} » n'est pas sûre dans le document : ne calcule pas avec elle.")
    if PER_SHARE.search(label):
        return value, "USD/action", label
    if table.metadata.get("scale_missing"):
        raise ToolInputError(f"Le document ne dit pas l'échelle du tableau {table.id} : ne calcule pas avec ses montants.")
    return value * (table.metadata.get("scale") or 1), table.unit, label




def find_cells(table: Evidence, number: Decimal) -> list[str]:
    """Les cases qui affichent ce nombre. Un montant entre parenthèses est négatif : « -T1_16_8 » rend alors le nombre écrit."""
    found = []
    for i, line in enumerate(table.metadata["content"].split("\n"), 1):
        if line.startswith("Columns:"):
            continue
        for j, cell in enumerate(line.split(" | ")[1:], 1):
            match = AMOUNT.fullmatch(cell.strip())
            if match and "%" not in cell and Decimal(match[1].replace(",", "")) == number:
                found.append(f"{'-' if '(' in cell or '-' in cell else ''}{table.id}_{i}_{j}")
    return found
