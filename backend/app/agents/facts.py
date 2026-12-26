"""Les chiffres officiels (XBRL) de la table financial_facts. Les requêtes sont écrites à l'avance, en lecture seule."""
from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal
from itertools import pairwise
from math import prod
from typing import Any

from app.rag.database import as_json

from .cache import Cache
from .catalog import Measure
from .corpus import Company, Filing
from .database import Database
from .formatting import RATIO
from .periods import Period

FACTS = """
    SELECT run_id, concept_name, label, period_start, period_end, unit, dimensions, value_numeric, metadata->>'decimals' AS decimals
    FROM financial_facts
    WHERE run_id IN :runs AND concept_name IN :concepts AND value_numeric IS NOT NULL AND NOT is_nil
"""
CONCEPTS = """
    SELECT concept_name, max(label) AS label, min(period_end) AS first, max(period_end) AS last
    FROM financial_facts WHERE run_id IN :runs AND value_numeric IS NOT NULL
    GROUP BY concept_name ORDER BY count(*) DESC
"""
# Axes qui découpent un chiffre par activité, produit ou région. Les autres axes (scénarios, comptes) ne sont pas des segments.
SEGMENT_AXES = {"StatementBusinessSegmentsAxis", "ProductOrServiceAxis", "StatementGeographicalAxis", "SubsegmentsAxis",
                "RegulatoryCapitalRequirementsForCalculationOfRiskWeightedAssetsAxis", "RiskWeightedAssetsCalculationMethodologyAxis"}
# ParentCompanyMember seul désigne les comptes de la maison mère, à ne pas confondre avec le groupe : voir Fact.segment.
NEUTRAL = {("ConsolidationItemsAxis", "OperatingSegmentsMember"), ("ConsolidatedEntitiesAxis", "ParentCompanyMember")}
SHARE_COUNTS = ("WeightedAverageNumberOfDilutedSharesOutstanding", "WeightedAverageNumberOfSharesOutstandingBasic")
LARGEST_SPLIT = 50


def local_name(text: str) -> str:
    return re.split(r"[}:]", text)[-1]


def readable(member: str) -> str:
    """« AmazonWebServicesSegmentMember » devient « Amazon Web Services »."""
    name = re.sub(r"(Segment)?(Member)?$", "", local_name(member))
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", name)


def read_unit(raw: Any) -> str:
    unit = as_json(raw) or {}
    top, bottom = ([local_name(name) for name in unit.get(side) or []] for side in ("numerator", "denominator"))
    names = {"shares": "actions" if not bottom else "action", "pure": RATIO}
    text = "·".join(names.get(name, name) for name in top) or RATIO
    return f"{text}/{'·'.join('action' if name == 'shares' else name for name in bottom)}" if bottom else text


@dataclass(frozen=True)
class Fact:
    concept: str
    label: str
    start: date | None
    end: date
    unit: str
    value: Decimal
    precision: float                               # nombre de décimales sûres : -6 veut dire « au million près »
    dimensions: frozenset[tuple[str, str]]
    filing: Filing = field(compare=False)

    @property
    def segment(self) -> str | None:
        """Le nom du segment, vide pour le total de l'entreprise, None si ce fait n'est pas un segment simple."""
        extra = {(axis, member) for axis, member in self.dimensions if (axis, member) not in NEUTRAL}
        if not extra:
            return "" if not self.dimensions else None
        return ", ".join(sorted(readable(member) for _, member in extra)) if all(axis in SEGMENT_AXES for axis, _ in extra) else None


@dataclass(frozen=True)
class Split:
    """Une division d'actions : 10 pour 1 donne le facteur 10. Un regroupement de 1 pour 10 donne 1/10."""

    factor: Decimal
    filed: date                                    # premier dépôt où les actions sont comptées de la nouvelle façon

    @property
    def label(self) -> str:
        return f"{self.factor} pour 1" if self.factor >= 1 else f"1 pour {round(1 / self.factor)}"


@dataclass
class Found:
    """Un chiffre retenu, avec ce qui le distingue d'une simple lecture."""

    fact: Fact
    first_value: Decimal | None = None             # la valeur publiée au départ, si l'entreprise l'a changée depuis
    split: Split | None = None                     # la division d'actions appliquée par notre code, et non par l'entreprise
    usual_concept: str = ""                        # le nom officiel des autres périodes, si celle-ci en utilise un autre


@dataclass
class Lookup:
    found: dict[Period, Found]
    versions: list[dict[Period, Found]]            # un ratio publié selon plusieurs méthodes : les autres versions
    segments: list[str]                            # segments qui existent pour cette mesure
    ends: list[date]                               # dates disponibles, pour expliquer une absence


class FactStore:
    def __init__(self, database: Database) -> None:
        self.database = database
        self._facts: Cache[list[Fact]] = Cache(300)
        self._concepts: Cache[list[dict[str, Any]]] = Cache(50)

    def facts(self, company: Company, concepts: Iterable[str]) -> list[Fact]:
        concepts = tuple(concepts)
        return self._facts.get((company.cik, concepts), lambda: self._read(company, concepts))

    def _read(self, company: Company, concepts: tuple[str, ...]) -> list[Fact]:
        filings = {filing.run_id: filing for filing in company.filings}
        return [Fact(row["concept_name"], row["label"] or row["concept_name"], row["period_start"], row["period_end"],
                     read_unit(row["unit"]), Decimal(row["value_numeric"]), read_precision(row["decimals"]),
                     read_dimensions(row["dimensions"]), filings[str(row["run_id"])])
                for row in self.database.read(FACTS, runs=list(filings), concepts=list(concepts))]

    def concepts(self, company: Company) -> list[dict[str, Any]]:
        """Tous les noms us-gaap chiffrés de l'entreprise, les plus fréquents d'abord."""
        return self._concepts.get(company.cik, lambda: self.database.read(
            CONCEPTS, runs=[filing.run_id for filing in company.filings]))

    def lookup(self, company: Company, measure: Measure, periods: Iterable[Period], segment: str = "") -> Lookup:
        periods = list(periods)
        facts = self.facts(company, measure.concepts)
        names = sorted({fact.segment for fact in facts if fact.segment})
        splits = self.splits(company) if measure.par_action else []

        def values(name: str) -> dict[Period, Found]:
            return self._values([fact for fact in facts if fact.segment == name], measure, periods, company.fiscal_month, splits)

        # Le nom d'un segment peut changer d'une année à l'autre : on prend le premier qui a des chiffres pour ces périodes.
        wanted = match_segments(segment, names) if segment else [""]
        chosen = next((name for name in wanted if values(name)), wanted[0] if wanted else None)
        found = values(chosen) if chosen is not None else {}
        versions = []
        if all(fact.unit == RATIO for fact in facts) and not (chosen == "" and found):
            versions = [other for name in names if name != chosen and (other := values(name))]
        return Lookup(found, versions, names, sorted({fact.end for fact in facts if fact.segment == chosen}))

    @staticmethod
    def _values(chosen: list[Fact], measure: Measure, periods: list[Period], fiscal_month: int, splits: list[Split]) -> dict[Period, Found]:
        by_concept = {}
        for concept in measure.concepts:
            same = same_line(chosen, concept, measure.concepts)
            options = {period: [found for name in same if (found := best(chosen, name, period, fiscal_month))] for period in periods}
            by_concept[concept] = {period: replace(adjust(found[0], splits), usual_concept="" if found[0].fact.concept == concept else concept)
                                   for period, found in options.items() if found}
        return max(by_concept.values(), key=len)                 # à égalité : l'ordre du catalogue

    def splits(self, company: Company) -> list[Split]:
        """Les divisions d'actions, lues dans les données : d'un rapport au suivant, le nombre d'actions est multiplié d'un coup."""
        counts: dict[tuple[date, str], Fact] = {}
        for fact in self.facts(company, SHARE_COUNTS):
            key = (fact.filing.filing_date, fact.concept)
            if fact.segment == "" and fact.value > 0 and (key not in counts or fact.end > counts[key].end):
                counts[key] = fact
        for concept in SHARE_COUNTS:
            series = [fact for (_, name), fact in sorted(counts.items()) if name == concept]
            if series:
                return [Split(factor, after.filing.filing_date) for before, after in pairwise(series)
                        if (factor := split_factor(after.value / before.value))]
        return []


def best(facts: list[Fact], concept: str, period: Period, fiscal_month: int) -> Found | None:
    """Le dépôt le plus récent gagne : il tient compte des corrections."""
    matching = [fact for fact in facts if fact.concept == concept and period.matches(fact.start, fact.end, fiscal_month)]
    if not matching:
        return None
    latest = max(matching, key=lambda fact: (fact.filing.filing_date, fact.precision))
    first = min(matching, key=lambda fact: (fact.filing.filing_date, -fact.precision))
    return Found(latest, None if close(first.value, latest.value) else first.value)


def same_line(facts: list[Fact], concept: str, others: Iterable[str]) -> list[str]:
    """`concept`, puis les noms qui désignent la même ligne : l'entreprise a publié les mêmes valeurs aux dates communes.
    Par exemple, Microsoft appelle sa charge d'intérêts InterestExpense, puis InterestExpenseNonoperating à partir de 2025.
    """
    def latest_values(name: str) -> dict[tuple[date | None, date], Decimal]:
        filed = sorted((fact for fact in facts if fact.concept == name), key=lambda fact: fact.filing.filing_date)
        return {(fact.start, fact.end): fact.value for fact in filed}

    reference, same = latest_values(concept), [concept]
    for other in others:
        values = latest_values(other)
        common = [(reference[dates], values[dates]) for dates in reference.keys() & values.keys()]
        # Deux lignes à zéro ne prouvent rien.
        if other != concept and any(ours for ours, _ in common) and all(close(ours, theirs) for ours, theirs in common):
            same.append(other)
    return same


def close(first: Decimal, second: Decimal) -> bool:
    """Un simple arrondi différent n'est pas une correction."""
    return abs(first - second) <= max(abs(second) * Decimal("0.001"), Decimal("0.005"))


def split_factor(growth: Decimal) -> Decimal | None:
    """10 si le nombre d'actions est multiplié par 10 environ. Les rachats et les émissions ne changent que quelques pour cent."""
    ratio = growth if growth >= 1 else 1 / growth
    whole = ratio.to_integral_value()
    if not 2 <= whole <= LARGEST_SPLIT or abs(ratio / whole - 1) > Decimal("0.05"):
        return None
    return whole if growth >= 1 else 1 / whole


def adjust(found: Found, splits: list[Split]) -> Found:
    """Met une valeur par action, ou un nombre d'actions, sur la base d'aujourd'hui si aucun dépôt récent ne l'a fait."""
    missing = [split for split in splits if split.filed > found.fact.filing.filing_date]
    if not missing:
        return found
    total = Split(prod((split.factor for split in missing), start=Decimal(1)), missing[-1].filed)
    value = found.fact.value / total.factor if "/" in found.fact.unit else found.fact.value * total.factor
    return Found(replace(found.fact, value=value), found.first_value or found.fact.value, total)


def match_segments(wanted: str, names: list[str]) -> list[str]:
    """Les segments qui contiennent tous les mots demandés, le plus court, donc le plus général, en premier."""
    def words(text: str) -> set[str]:
        return {word.rstrip("s") for word in re.findall(r"\w+", text.lower())}

    def joined(text: str) -> str:
        return re.sub(r"\W", "", text.lower())          # « iPhone » et « I Phone » sont le même nom

    return sorted((name for name in names if words(wanted) <= words(name) or joined(wanted) == joined(name)), key=len)


def read_dimensions(raw: Any) -> frozenset[tuple[str, str]]:
    return frozenset((local_name(axis), local_name(str(value.get("member") or value) if isinstance(value, dict) else str(value)))
                     for axis, value in (as_json(raw) or {}).items())


def read_precision(raw: str | None) -> float:
    try:
        return float(raw)           # « INF » devient l'infini : valeur exacte
    except (TypeError, ValueError):
        return -99
