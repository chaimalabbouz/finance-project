"""Écriture des valeurs pour l'agent et pour l'utilisateur."""
from __future__ import annotations

from decimal import Decimal

SCALES = ((Decimal(10**9), "milliards"), (Decimal(10**6), "millions"))
RATIO, PERCENT, POINTS = "ratio", "%", "points"


def number(value: Decimal, digits: int) -> str:
    """1234567.891 devient « 1 234 567,89 »."""
    return f"{value:,.{digits}f}".replace(",", " ").replace(".", ",")


def show(value: Decimal, unit: str) -> str:
    if unit in (PERCENT, POINTS):
        return f"{number(value * 100, 1)} {unit}"
    if unit == RATIO:
        return number(value, 4 if abs(value) < 1 else 2)
    for scale, name in SCALES:
        if abs(value) >= scale:
            return f"{number(value / scale, 3)} {name} {unit}".strip()
    # Un dividende de 0,016 USD ne doit pas devenir 0,02.
    digits = 0 if value == value.to_integral_value() else 2 if abs(value) >= 1 else min(4, max(2, -value.normalize().as_tuple().exponent))
    return f"{number(value, digits)} {unit}".strip()
