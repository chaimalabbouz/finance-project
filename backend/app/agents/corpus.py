"""Ce que contient la base : les entreprises, leurs filings et la fin de leur année fiscale."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from app.rag.companies import display, find_companies
from app.rag.config import PROCESSING_VERSION, USABLE_STATUSES
from app.rag.database import FILINGS

from .database import Database
from .errors import ToolInputError
from .periods import Period

PRIMARY_URLS = "SELECT filing_id, source_url FROM documents WHERE document_metadata->>'role' = 'primary'"
MONTHS = ("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre")


@dataclass(frozen=True)
class Filing:
    id: str
    run_id: str
    form: str
    accession: str
    filing_date: date
    report_date: date
    url: str


@dataclass
class Company:
    cik: str
    name: str
    ticker: str
    filings: list[Filing] = field(default_factory=list)

    @property
    def fiscal_month(self) -> int:
        """Mois de fin de l'année fiscale, lu dans le dernier 10-K."""
        reports = [filing.report_date for filing in self.filings if filing.form == "10-K"]
        # Une année qui finit le 1er ou le 2 du mois compte pour le mois d'avant.
        return (max(reports) - timedelta(days=7)).month if reports else 12

    @property
    def years(self) -> list[int]:
        """Années fiscales couvertes par au moins un 10-K ou un 10-Q."""
        dates = [filing.report_date for filing in self.filings if filing.form in ("10-K", "10-Q")]
        if not dates:
            return []
        return [year for year in range(min(dates).year, max(dates).year + 2)
                if any(Period(year, part).matches(None, day, self.fiscal_month)
                       for part in ("Q1", "Q2", "Q3", "FY") for day in dates)]

    def filings_for(self, periods: Iterable[Period], forms: Iterable[str] = ()) -> list[Filing]:
        periods, forms = list(periods), tuple(forms)
        return [filing for filing in self.filings
                if (not forms or filing.form.removesuffix("/A") in forms)
                and (not periods or any(period.covers_filing(filing.form, filing.report_date, filing.filing_date,
                                                             self.fiscal_month) for period in periods))]


class Corpus:
    def __init__(self, companies: Iterable[Company]) -> None:
        self.companies = {company.cik: company for company in companies}

    @classmethod
    def load(cls, database: Database) -> Corpus:
        urls = {row["filing_id"]: row["source_url"] for row in database.read(PRIMARY_URLS)}
        grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for row in database.read(FILINGS, version=PROCESSING_VERSION, statuses=list(USABLE_STATUSES)):
            grouped[row["cik"]].append(row)
        companies = []
        for cik, rows in grouped.items():
            name, ticker = display(cik, rows[0]["name"], rows[0]["ticker"])
            companies.append(Company(cik, name, ticker or cik, [
                Filing(str(row["filing_id"]), str(row["run_id"]), row["form_type"], row["accession_number"], row["filing_date"],
                       row["report_date"] or row["filing_date"], urls.get(row["filing_id"], "")) for row in rows]))
        return cls(sorted(companies, key=lambda company: company.name))

    def find(self, names: Iterable[str]) -> list[Company]:
        """Accepte un code (AAPL), un CIK ou un nom."""
        found: dict[str, Company] = {}
        for name in names:
            wanted = name.strip().lower()
            matches = [company for company in self.companies.values()
                       if wanted in (company.ticker.lower(), company.cik, company.name.lower())]
            matches = matches or [self.companies[cik] for cik in find_companies(name) if cik in self.companies]
            if not matches:
                raise ToolInputError(f"« {name} » n'est pas dans la base. Entreprises présentes : "
                                     + ", ".join(company.ticker for company in self.companies.values()))
            found.update({company.cik: company for company in matches})
        return list(found.values())

    def describe(self) -> str:
        """Le résumé de la base, montré aux agents."""
        return "\n".join(
            f"- {company.ticker} : {company.name}, années fiscales {company.years[0]} à {company.years[-1]}, "
            f"fin d'année fiscale en {MONTHS[company.fiscal_month - 1]}"
            for company in self.companies.values() if company.years)
