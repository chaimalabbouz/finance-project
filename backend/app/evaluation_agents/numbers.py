"""Lit les nombres d'une réponse, en français ou en anglais, pour les comparer à la valeur attendue."""
from __future__ import annotations

import re
from dataclasses import dataclass

from app.agents.evidence import REFERENCE

from .scenarios import ExpectedValue

SPACES = " \u00a0\u202f"
CITATION = re.compile(rf"\s*\[{REFERENCE}(?:\s*[,;]\s*{REFERENCE})*\]")
NUMBER = re.compile(
    rf"(?<![\w.,])(\d{{1,3}}(?:[{SPACES}]\d{{3}})+(?:[.,]\d+)?|\d+(?:[.,]\d+)*)[{SPACES}]*(?:\*\*)?[{SPACES}]*"
    r"(%|points?\b|pour cent\b|percent\b|milliards?\b|mds?\b|billions?\b|bn\b|b\b|millions?\b|m\b|milliers?\b|thousands?\b)?", re.I)
SCALES = (("milliard", 1e9), ("md", 1e9), ("b", 1e9), ("million", 1e6), ("millier", 1e3), ("thousand", 1e3), ("m", 1e6))
PERCENT = ("%", "point", "pour cent", "percent")
DEFAULT_TOLERANCE = {"%": 0.1, "USD": 0.005, "personnes": 0.01}
PER_SHARE = 0.0005      # 7,49 n'est pas un arrondi de 7,46 : un montant par action se compare au centime


@dataclass(frozen=True)
class Found:
    value: float
    percent: bool
    scaled: bool        # une échelle (millions, milliards) était écrite


def without_citations(text: str) -> str:
    return CITATION.sub("", text)


def _readings(raw: str) -> set[float]:
    """« 391,035 » vaut 391035 en anglais et 391.035 en français : on garde les deux lectures."""
    raw = re.sub(rf"[{SPACES}]", "", raw)
    marks = re.findall(r"[.,]", raw)
    if not marks:
        return {float(raw)}
    readings = set()
    if len(marks) == 1 or marks[-1] != marks[0]:        # le dernier signe peut être la virgule décimale
        head, _, tail = raw.replace(",", ".").rpartition(".")
        readings.add(float(f"{head.replace('.', '')}.{tail}"))
    if re.fullmatch(r"\d{1,3}([.,]\d{3})+", raw) and len(set(marks)) == 1:
        readings.add(float(re.sub(r"[.,]", "", raw)))
    return readings or {float(re.sub(r"[.,]", "", raw))}


def read_numbers(text: str) -> list[Found]:
    found = []
    for raw, unit in NUMBER.findall(without_citations(text)):
        unit = unit.lower()
        percent = unit.startswith(PERCENT)
        scale = 1.0 if percent else next((value for name, value in SCALES if unit.startswith(name)), 1.0)
        found += [Found(value * scale, percent, scale != 1) for value in _readings(raw)]
    return found


def contains(text: str, expected: ExpectedValue) -> bool:
    """La valeur attendue est-elle écrite dans la réponse ? Le signe est ignoré : « une perte de 19 milliards »."""
    default = PER_SHARE if expected.unite == "USD" and abs(expected.valeur) < 1000 else DEFAULT_TOLERANCE[expected.unite]
    tolerance = default if expected.tolerance is None else expected.tolerance
    in_millions = re.search(r"\bmillions?\b", text, re.I) is not None      # tableau « en millions de dollars »
    for target in map(abs, (expected.valeur, *expected.autres)):
        for number in read_numbers(text):
            if number.percent != (expected.unite == "%"):
                continue
            if expected.unite == "%":
                if abs(number.value - target) <= tolerance + 1e-9:
                    return True
                continue
            values = [number.value] + ([number.value * 1e6] if in_millions and not number.scaled else [])
            if any(abs(value - target) <= tolerance * target for value in values):
                return True
    return False
