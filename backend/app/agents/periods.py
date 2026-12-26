"""Périodes fiscales. L'année fiscale N est celle qui se termine pendant l'année N : 2025 pour NVIDIA finit en janvier 2025."""
from __future__ import annotations

import re
from calendar import monthrange
from dataclasses import dataclass
from datetime import date

from .errors import ToolInputError

TOLERANCE = 12       # jours : beaucoup d'entreprises finissent leur trimestre un samedi ou un dimanche
RESULTS_DELAY = 60   # jours : les résultats sont annoncés dans un 8-K quelques semaines après la fin de la période
# partie : (mois avant la fin de l'année fiscale, durée en mois)
PARTS = {"FY": (0, 12), "Q1": (9, 3), "Q2": (6, 3), "Q3": (3, 3), "Q4": (0, 3), "H1": (6, 6), "9M": (3, 9)}
NAMES = {"FY": "", "Q1": "T1 ", "Q2": "T2 ", "Q3": "T3 ", "Q4": "T4 ", "H1": "S1 ", "9M": "9 mois "}
FORMATS = "2024, 2024-Q3 (trimestre), 2024-H1 (6 premiers mois) ou 2024-9M (9 premiers mois)"


def month_end(year: int, month: int, shift: int = 0) -> date:
    """Dernier jour du mois, `shift` mois plus tôt."""
    index = year * 12 + month - 1 - shift
    year, month = index // 12, index % 12 + 1
    return date(year, month, monthrange(year, month)[1])


@dataclass(frozen=True)
class Period:
    year: int
    part: str = "FY"

    @classmethod
    def parse(cls, text: str) -> Period:
        clean = re.sub(r"[\s_\-/]+", "", str(text).upper()).replace("T", "Q").replace("S1", "H1")
        for pattern in (r"(?P<part>FY|Q[1-4]|H1|9M)?(?P<year>20\d\d)", r"(?P<year>20\d\d)(?P<part>FY|Q[1-4]|H1|9M)"):
            if match := re.fullmatch(pattern, clean):
                return cls(int(match["year"]), match["part"] or "FY")
        raise ToolInputError(f"Période « {text} » non reconnue. Écris : {FORMATS}.")

    @property
    def label(self) -> str:
        return f"{NAMES[self.part]}{self.year}"

    def end(self, fiscal_month: int) -> date:
        return month_end(self.year, fiscal_month, PARTS[self.part][0])

    def matches(self, start: date | None, end: date, fiscal_month: int) -> bool:
        """Une date seule (bilan) doit tomber à la fin de la période. Une durée doit aussi avoir la bonne longueur."""
        if abs((end - self.end(fiscal_month)).days) > TOLERANCE:
            return False
        return start is None or abs((end - start).days - PARTS[self.part][1] * 30.44) <= TOLERANCE

    def covers_filing(self, form: str, report_date: date, filing_date: date, fiscal_month: int) -> bool:
        """Les documents qui parlent de cette période : les rapports, et les 8-K publiés pendant ou juste après."""
        gap, length = PARTS[self.part]
        end = self.end(fiscal_month)
        start = month_end(self.year, fiscal_month, gap + length)
        if form.startswith("8-K"):
            return start < filing_date and (filing_date - end).days <= RESULTS_DELAY
        return (report_date - start).days > TOLERANCE and (report_date - end).days <= TOLERANCE
