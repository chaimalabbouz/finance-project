"""Les outils des agents. Chaque outil rend un texte court pour le LLM, et les numéros de preuve pour le suivi.

Les docstrings et les descriptions des arguments sont lues par le LLM : elles font partie des prompts.
"""
from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import date
from itertools import product
from typing import Annotated, Any, Literal

from langchain.tools import ToolRuntime
from langchain_core.documents import Document
from langchain_core.tools import BaseTool, StructuredTool
from pydantic import Field

from .calculator import Calcul
from .catalog import Catalog, Measure
from .config import AgentSettings
from .contracts import Evidence
from .corpus import Company, Corpus
from .errors import ToolInputError
from .facts import FactStore, Found
from .passages import PassageSearch
from .periods import FORMATS, Period
from .session import AgentContext, Session
from .skills import SkillLibrary
from .tables import number_lines

Output = tuple[str, list[str]]
Runtime = ToolRuntime[AgentContext]
Companies = Annotated[list[str], Field(description="Codes des entreprises, par exemple ['AAPL', 'MSFT']")]
Periods = Annotated[list[str], Field(description=f"Périodes fiscales : {FORMATS}")]
EnglishText = Annotated[str, Field(min_length=3, description=(
    "Ce que tu cherches, en anglais car les documents sont en anglais, avec les mots qu'une entreprise écrirait. "
    "Ne mets ni le nom de l'entreprise ni l'année : ils ont leurs propres arguments"))]
MAX_MISSING_DATES = 8


def document_name(company: str, form: str, filed: date) -> str:
    return f"{company}, {form} déposé le {filed:%d/%m/%Y}"


class Toolbox:
    def __init__(self, corpus: Corpus, catalog: Catalog, facts: FactStore, passages: PassageSearch, skills: SkillLibrary,
                 settings: AgentSettings) -> None:
        self.corpus, self.catalog, self.facts = corpus, catalog, facts
        self.passages, self.skills, self.settings = passages, skills, settings

    def select(self, *names: str) -> list[BaseTool]:
        return [StructuredTool.from_function(getattr(self, name), name=name, response_format="content_and_artifact") for name in names]

    # --- textes et tableaux ----------------------------------------------------------------

    def hybrid_search(self, texte: EnglishText, runtime: Runtime, entreprises: Companies = [], periodes: Periods = [],  # noqa: B006
                      types: Annotated[list[Literal["10-K", "10-Q", "8-K"]], Field(
                          description="10-K : rapport annuel. 10-Q : rapport trimestriel. 8-K : annonce. Vide : tous")] = []) -> Output:  # noqa: B006
        """Cherche des passages dans les documents SEC : risques, causes, stratégie, explications de la direction.
        Rend les 6 meilleurs passages, numérotés P1, P2... Avec plusieurs entreprises ou périodes, chacune a sa part.
        """
        context = runtime.context
        documents, notes = self._search(context, texte, entreprises, periodes, types, [], self.settings.passages)
        items = [self._passage(context, document) for document in documents]
        if items and sum(item.id in context.seen for item in items) > len(items) / 2:
            notes.append("Tu connaissais déjà la plupart de ces passages : cette idée est épuisée. Cherche autre chose si la tâche le demande, sinon conclus.")
        return self._output(context, items, notes)

    def lire_autour(self, numero: Annotated[str, Field(description="Un numéro de passage, par exemple P2")], runtime: Runtime) -> Output:
        """Lit les passages juste avant et juste après un passage déjà trouvé, quand il est coupé ou incomplet."""
        context = runtime.context
        item = context.session.book.get(numero)
        if "chunk_id" not in item.metadata:
            raise ToolInputError(f"{item.id} n'est pas un passage de document.")
        neighbours = [Document(id=str(row["id"]), page_content=f"{row['context']}\n{row['content']}", metadata=row["metadata"])
                      for row in self.passages.around(item.metadata["chunk_id"])]
        return self._output(context, [self._passage(context, document) for document in neighbours], [])

    def chercher_tableau(self, texte: EnglishText, entreprise: Annotated[str, Field(description="Code d'une seule entreprise")],
                         runtime: Runtime, periodes: Periods = []) -> Output:  # noqa: B006
        """Cherche un tableau quand un chiffre précis n'existe pas dans les données officielles : détail d'une note, ratio
        bancaire, répartition. Rend des tableaux numérotés T1, T2... Leurs lignes de montants sont numérotées.
        T1_3_2 désigne la ligne 3 et le 2e montant de T1.
        """
        context = runtime.context
        documents, notes = self._search(context, texte, [entreprise], periodes, [], ["table"], self.settings.tables)
        return self._output(context, [self._table(context, document) for document in documents], notes)

    def _search(self, context: AgentContext, text: str, companies: Sequence[str], periods: Sequence[str], forms: Sequence[str],
                kinds: list[str], limit: int) -> tuple[list[Document], list[str]]:
        groups, notes = self._groups(self.corpus.find(companies), [Period.parse(period) for period in periods], forms, limit)
        if not groups:
            return [], notes
        if kinds:
            groups = [{**group, "kind": kinds} for group in groups]
        documents, call = self.passages.search(text, groups, limit)
        if call:
            context.session.calls.append(call)
        return documents, notes

    def _groups(self, companies: list[Company], periods: list[Period], forms: Sequence[str],
                limit: int) -> tuple[list[dict[str, list[Any]]], list[str]]:
        """Les filtres de la recherche. On filtre par filing : les dates sont plus sûres que l'étiquette de l'année."""
        everyone = list(self.corpus.companies.values())
        by_period = [[period] for period in periods] or [[]]
        if len(companies or [1]) * len(by_period) > limit:
            by_period = [periods]
        groups, notes = [], []
        for members, wanted in product([[company] for company in companies] or [everyone], by_period):
            filings = [filing.id for company in members for filing in company.filings_for(wanted, forms)]
            if not filings:
                notes.append(f"Aucun document pour {members[0].ticker if companies else 'ces entreprises'} "
                             f"{', '.join(period.label for period in wanted)} {' '.join(forms)}".strip() + f". {self._coverage(members)}")
                continue
            group: dict[str, list[Any]] = {"cik": [members[0].cik]} if companies else {}
            if wanted or forms:
                group["filing_id"] = filings
            groups.append(group)
        return groups, notes

    @staticmethod
    def _coverage(companies: Iterable[Company]) -> str:
        years = sorted({year for company in companies for year in company.years})
        return f"La base couvre les années fiscales {years[0]} à {years[-1]}." if years else ""

    @staticmethod
    def _source(document: Document) -> dict[str, Any]:
        data = document.metadata
        period = data["filing_date"] if data["form_type"].startswith("8-K") else f"{data['fiscal_period'] or ''} {data['fiscal_year']}".strip()
        section = document.page_content.partition("\n")[0].split(" | ")[3:]
        return {"title": " | ".join([data["company"], data["form_type"], period, *section]), "url": data["url"],
                "company": data["company"], "period": period}

    @staticmethod
    def _origin(document: Document) -> dict[str, Any]:
        """De quel document vient ce passage, et quelle partie : sert à la liste des sources."""
        data = document.metadata
        section = document.page_content.partition("\n")[0].split(" | ")[4:]
        return {"chunk_id": str(document.id), "detail": " | ".join(section),
                "document": document_name(data["company"], data["form_type"], date.fromisoformat(str(data["filing_date"])[:10]))}

    def _passage(self, context: AgentContext, document: Document) -> Evidence:
        return context.session.book.add("passage", str(document.id), text=document.page_content,
                                        metadata=self._origin(document), **self._source(document))

    def _table(self, context: AgentContext, document: Document) -> Evidence:
        header, _, content = document.page_content.partition("\n")
        data = document.metadata
        return context.session.book.add(
            "tableau", str(document.id), text=f"{header}\n{number_lines(content)}", unit=(data.get("unit") or "USD").strip(" ?"),
            metadata={**self._origin(document), "content": content, "scale": data.get("scale"),
                      "scale_missing": data.get("scale_missing", False)}, **self._source(document))

    # --- chiffres et calculs ---------------------------------------------------------------

    def voir_disponible(self, entreprises: Companies, runtime: Runtime, texte: Annotated[str, Field(
            description="Mots anglais pour chercher une ligne comptable absente de la liste des mesures, par exemple 'lease liability'")] = "") -> Output:
        """Montre les mesures et les années présentes dans la base. Utile quand une mesure est introuvable ou absente de ta liste."""
        lines = []
        for company in self.corpus.find(entreprises):
            concepts = self.facts.concepts(company)
            lines.append(f"{company.ticker}. {self._coverage([company])}")
            if texte:
                words = texte.lower().split()
                matches = [row for row in concepts if all(word in f"{row['label']} {row['concept_name']}".lower() for word in words)]
                lines += [f"- {row['concept_name']} : {row['label']} ({row['first']:%Y} à {row['last']:%Y})" for row in matches[:15]]
                if not matches:
                    lines.append(f"- aucune ligne avec « {texte} ». Essaie un seul mot, ou un tableau.")
            else:
                present = {row["concept_name"] for row in concepts}
                lines.append("Mesures : " + ", ".join(name for name, measure in self.catalog.measures.items() if present & set(measure.concepts)))
        return "\n".join(lines), []

    def chercher_chiffres(self, mesures: Annotated[list[str], Field(min_length=1, description=(
                              "Noms de la liste des mesures, par exemple ['revenu', 'resultat_net'], ou un nom us-gaap exact"))],
                          entreprises: Companies, periodes: Periods, runtime: Runtime,
                          segment: Annotated[str, Field(description=(
                              "Activité, produit ou région, en anglais : 'iPhone', 'Amazon Web Services'. Vide : total de l'entreprise"))] = "") -> Output:
        """Lit les chiffres officiels déclarés à la SEC. Rend des chiffres numérotés C1, C2...
        Demande toutes les mesures, entreprises et périodes utiles en un seul appel.
        """
        context = runtime.context
        periods = [Period.parse(period) for period in periodes]
        if not periods:
            raise ToolInputError(f"Donne au moins une période : {FORMATS}.")
        items: list[Evidence] = []
        notes: list[str] = []
        for company, name in product(self.corpus.find(entreprises), dict.fromkeys(mesures)):
            found, problems = self._figures(context.session, company, self.catalog.find(name), periods, segment)
            items += found
            notes += problems
        sheets = dict.fromkeys(measure.fiche for name in mesures if (measure := self.catalog.find(name)).fiche)
        notes += [self._sheet(sheet) for sheet in sheets if context.first_time(f"fiche {sheet}")]
        return self._output(context, items, notes)

    def _figures(self, session: Session, company: Company, measure: Measure, periods: list[Period],
                 segment: str) -> tuple[list[Evidence], list[str]]:
        lookup = self.facts.lookup(company, measure, periods, segment)
        items, missing, notes = [], [], []
        for period in periods:
            if found := lookup.found.get(period):
                items.append(self._figure(session, company, measure, period, found))
            elif period.part == "Q4" and (derived := self._fourth_quarter(session, company, measure, period, segment)):
                items += derived
            elif not any(period in version for version in lookup.versions):
                missing.append(period.label)
        if lookup.versions:
            items += [self._figure(session, company, measure, period, found) for version in lookup.versions for period, found in version.items()]
            notes.append(f"{measure.nom}, {company.ticker} : publié en plusieurs versions. Donne-les toutes avec leur nom, "
                         "sauf si la question en demande une seule.")
        if not missing:
            return items, notes
        note = f"Non trouvé : {measure.nom}{f' ({segment})' if segment else ''}, {company.ticker}, {', '.join(missing)}."
        if lookup.ends:
            note += f" Dates présentes : {', '.join(f'{end:%d/%m/%Y}' for end in lookup.ends[-MAX_MISSING_DATES:])}."
        elif lookup.segments:
            note += f" Segments présents : {', '.join(lookup.segments[:25])}."
        return items, [*notes, f"{note} {measure.conseil}".strip()]

    @staticmethod
    def _figure(session: Session, company: Company, measure: Measure, period: Period, found: Found) -> Evidence:
        fact = found.fact
        dates = f"du {fact.start:%d/%m/%Y} au {fact.end:%d/%m/%Y}" if fact.start else f"au {fact.end:%d/%m/%Y}"
        text = f"{fact.concept}, {dates}, {fact.filing.form} déposé le {fact.filing.filing_date:%d/%m/%Y}"
        remarks = []
        if found.first_value is not None:
            remarks.append(f"publié au départ : {found.first_value.normalize():f}")
        if found.split:
            remarks.append(f"remis par calcul sur la base actuelle après la division d'actions {found.split.label}")
        if found.usual_concept:
            remarks.append(f"même ligne que {found.usual_concept} sous un autre nom")
        text = ", ".join([text, *remarks])
        name = f"{measure.nom} ({fact.segment})" if fact.segment else measure.nom
        return session.book.add(
            "chiffre", f"{company.cik}|{fact.concept}|{fact.segment}|{fact.start}|{fact.end}",
            title=f"{company.name}, {name}, {period.label}", text=text, url=fact.filing.url, company=company.name, period=period.label,
            metadata={"document": document_name(company.name, fact.filing.form, fact.filing.filing_date), "detail": ", ".join(remarks),
                      "measure": f"{measure.id} {fact.segment}".strip(), "end": fact.end.isoformat()},
            value=fact.value, unit=fact.unit, months=round((fact.end - fact.start).days / 30.44) if fact.start else None)

    def _fourth_quarter(self, session: Session, company: Company, measure: Measure, period: Period, segment: str) -> list[Evidence]:
        """Le 4e trimestre n'est pas publié : année entière moins 9 mois. Impossible pour une valeur par action ou un nombre moyen d'actions."""
        if measure.par_action:
            return []
        parts = [Period(period.year), Period(period.year, "9M")]
        lookup = self.facts.lookup(company, measure, parts, segment)
        if len(lookup.found) < 2 or any("/" in found.fact.unit or found.fact.start is None for found in lookup.found.values()):
            return []
        year, nine_months = (self._figure(session, company, measure, part, lookup.found[part]) for part in parts)
        quarter = session.book.add(
            "resultat", f"{year.id} - {nine_months.id}|montant", title=f"{company.name}, {measure.nom}, {period.label}", text="",
            formula=f"{year.id} - {nine_months.id}", value=year.value - nine_months.value, unit=year.unit, months=3,
            sources=[year.id, nine_months.id], company=company.name, period=period.label)
        return [year, nine_months, quarter]

    def calculer(self, calculs: Annotated[list[Calcul], Field(min_length=1, description="Tous les calculs utiles, dans l'ordre")],
                 runtime: Runtime) -> Output:
        """Fait des calculs exacts à partir de numéros de preuve. Rend des résultats numérotés R1, R2...
        Mets tous les calculs dans un seul appel : un calcul peut utiliser le nom d'un calcul précédent de la liste.
        """
        items, notes = [], []
        for calcul in calculs:
            try:
                item, warnings = runtime.context.session.calculator.run(calcul)
                items.append(item)
                notes += warnings
            except ToolInputError as exc:          # les autres calculs restent utiles
                notes.append(f"{calcul.nom} n'est pas calculé : {exc}")
        return self._output(runtime.context, items, notes)

    # --- méthodes --------------------------------------------------------------------------

    def ouvrir_skill(self, nom: Annotated[str, Field(description="Nom d'une fiche de la liste")], runtime: Runtime) -> Output:
        """Ouvre une fiche de méthode : formules et pièges. À utiliser seulement si tu n'es pas sûr de la méthode."""
        skill = self.skills.open(nom)
        if not runtime.context.first_time(f"fiche {skill.name}"):
            return f"La fiche {skill.name} est déjà affichée plus haut.", []
        return self._sheet(skill.name), []

    def _sheet(self, name: str) -> str:
        skill = self.skills.open(name)
        return f"Fiche {skill.name} : {skill.title}\n{skill.content}"

    @staticmethod
    def _output(context: AgentContext, items: list[Evidence], notes: list[str]) -> Output:
        parts = [context.show(items) if items else "Aucun résultat.", *notes]
        return "\n\n".join(parts), [item.id for item in items]
