"""Périodes, chiffres, calculs et tableaux : la partie des agents qui doit être exacte, sans LLM."""
from datetime import date
from decimal import Decimal

import pytest

from app.agents.calculator import Calcul
from app.agents.catalog import Catalog
from app.agents.corpus import Company, Corpus
from app.agents.errors import ToolInputError
from app.agents.evidence import references
from app.agents.facts import FactStore, readable
from app.agents.formatting import show
from app.agents.periods import Period
from app.agents.session import AgentContext, Session
from app.agents.skills import SkillLibrary
from app.agents.testing import APPLE, FACTS, IPHONE, NVIDIA, PER_SHARE, TABLE, USD, FakeDatabase, build_toolbox, fact, filing


class FakeRuntime:
    def __init__(self) -> None:
        self.context = AgentContext(Session("question", 100), "analyse", 6)


@pytest.fixture
def runtime():
    return FakeRuntime()


@pytest.fixture
def toolbox():
    return build_toolbox()


@pytest.mark.parametrize(("text", "expected"), [
    ("2024", Period(2024)), ("FY2024", Period(2024)), ("2024-Q3", Period(2024, "Q3")), ("T3 2024", Period(2024, "Q3")),
    ("Q1 2023", Period(2023, "Q1")), ("S1 2024", Period(2024, "H1")), ("2024-9M", Period(2024, "9M"))])
def test_periods_are_read(text, expected):
    assert Period.parse(text) == expected


def test_unknown_period_is_explained():
    with pytest.raises(ToolInputError, match="2024-Q3"):
        Period.parse("l'année dernière")


def test_fiscal_year_ends_in_its_own_year():
    assert Period(2025).end(NVIDIA.fiscal_month) == date(2025, 1, 31)
    assert Period(2025, "Q3").matches(date(2024, 7, 29), date(2024, 10, 27), NVIDIA.fiscal_month)
    assert not Period(2024, "Q3").matches(date(2023, 10, 1), date(2024, 6, 29), APPLE.fiscal_month)      # 9 mois, pas 3
    assert APPLE.years == [2022, 2023, 2024] and NVIDIA.years == [2024, 2025]


def test_filings_of_a_period():
    assert [item.accession for item in APPLE.filings_for([Period(2024)])] == ["a24", "a24q3", "a24r"]
    assert [item.accession for item in APPLE.filings_for([Period(2024, "Q3")])] == ["a24q3"]
    assert [item.accession for item in APPLE.filings_for([Period(2024)], ["10-K"])] == ["a24"]
    assert APPLE.filings_for([Period(2019)]) == []


def test_companies_are_found_by_ticker_or_name():
    corpus = Corpus([APPLE, NVIDIA])
    assert corpus.find(["aapl", "Nvidia", "AAPL"]) == [APPLE, NVIDIA]
    with pytest.raises(ToolInputError, match="AAPL, NVDA"):
        corpus.find(["Tesla"])


def test_figures_have_a_number_and_a_source(toolbox, runtime):
    text, names = toolbox.chercher_chiffres(["revenu", "resultat_net"], ["AAPL"], ["2023", "2024"], runtime)
    assert names == ["C1", "C2", "C3", "C4"]
    assert "[C2] Apple, Chiffre d'affaires total, 2024 = 391,035 milliards USD" in text
    assert runtime.context.session.book.get("C2").url == "https://www.sec.gov/a24.htm"


def test_quarter_is_not_the_nine_month_total(toolbox, runtime):
    toolbox.chercher_chiffres(["revenu"], ["AAPL"], ["2024-Q3", "2024-9M"], runtime)
    values = [item.value for item in runtime.context.session.book.items.values()]
    assert values == [Decimal("85777000000"), Decimal("296105000000")]


def test_fourth_quarter_is_calculated(toolbox, runtime):
    text, names = toolbox.chercher_chiffres(["revenu"], ["AAPL"], ["2024-Q4"], runtime)
    assert names == ["C1", "C2", "R1"] and "94,930 milliards USD (calcul : C1 - C2)" in text


def test_split_adjusted_value_wins_and_the_first_one_is_shown(toolbox, runtime):
    text, _ = toolbox.chercher_chiffres(["bpa_dilue"], ["NVDA"], ["2024", "2025"], runtime)
    assert "2024 = 1,19 USD/action" in text and "publié au départ : 11.93" in text


def test_segment_is_never_confused_with_the_total(toolbox, runtime):
    text, _ = toolbox.chercher_chiffres(["revenu"], ["AAPL"], ["2024"], runtime, segment="iPhone")
    assert "201,183 milliards" in text
    text, names = toolbox.chercher_chiffres(["revenu"], ["AAPL"], ["2024"], runtime, segment="Mac")
    assert not names and "Segments présents : I Phone" in text


def test_missing_figure_gives_a_useful_reason(toolbox, runtime):
    text, names = toolbox.chercher_chiffres(["marge_brute", "revenu"], ["AAPL"], ["2019"], runtime)
    assert not names and "revenu - cout_des_ventes" in text and "28/09/2024" in text


def test_trap_measures_come_with_their_sheet_once(toolbox, runtime):
    first, _ = toolbox.chercher_chiffres(["ratio_cet1"], ["AAPL"], ["2024"], runtime)
    second, _ = toolbox.chercher_chiffres(["ratio_cet1"], ["NVDA"], ["2024"], runtime)
    assert "Fiche banques" in first and "Fiche banques" not in second


def test_facts_are_read_once():
    database = FakeDatabase(FACTS)
    store, measure = FactStore(database), Catalog().find("revenu")
    for year in (2022, 2023, 2024):
        store.lookup(APPLE, measure, [Period(year)])
    assert database.queries == 1


def company_with(*facts):
    """Une entreprise dont chaque dépôt annuel est daté par l'année donnée. `facts` : (dépôt, nom officiel, année, valeur, unité, segment)."""
    filings = [filing(str(year), "10-K", date(year, 12, 31), date(year + 1, 2, 1)) for year in sorted({item[0] for item in facts})]
    rows = [fact(str(filed), concept, date(year, 1, 1), date(year, 12, 31), value, unit, dimensions)
            for filed, concept, year, value, unit, dimensions in ((*item, *(USD, None)[len(item) - 4:]) for item in facts)]
    return Company("1", "Test", "TEST", filings), FactStore(FakeDatabase(rows))


SHARES = {"numerator": ["{http://www.xbrl.org/2003/instance}shares"], "denominator": []}
DILUTED, EPS = "WeightedAverageNumberOfDilutedSharesOutstanding", "EarningsPerShareDiluted"
SPLIT = [(2022, DILUTED, 2022, "2535", SHARES), (2023, DILUTED, 2022, "2535", SHARES), (2023, DILUTED, 2023, "2507", SHARES),
         (2024, DILUTED, 2023, "25070", SHARES), (2024, DILUTED, 2024, "24940", SHARES),
         (2023, EPS, 2022, "3.85", PER_SHARE), (2023, EPS, 2023, "1.74", PER_SHARE), (2024, EPS, 2023, "0.17", PER_SHARE)]


def test_split_is_applied_to_years_the_company_never_restated():
    company, store = company_with(*SPLIT)
    assert [split.label for split in store.splits(company)] == ["10 pour 1"]
    earnings = store.lookup(company, Catalog().find("bpa_dilue"), [Period(2022), Period(2023)]).found
    assert [found.fact.value for found in earnings.values()] == [Decimal("0.385"), Decimal("0.17")]
    assert earnings[Period(2022)].first_value == Decimal("3.85") and earnings[Period(2023)].split is None
    assert store.lookup(company, Catalog().find("actions_diluees"), [Period(2022)]).found[Period(2022)].fact.value == 25350


def test_buybacks_are_not_a_split():
    company, store = company_with((2022, DILUTED, 2022, "1000", SHARES), (2023, DILUTED, 2023, "900", SHARES), (2024, DILUTED, 2024, "1450", SHARES))
    assert store.splits(company) == []


def test_renamed_line_completes_the_missing_year():
    company, store = company_with(
        (2023, "InterestExpense", 2022, "2063"), (2023, "InterestExpense", 2023, "1968"),
        (2025, "InterestExpenseNonoperating", 2023, "1968"), (2025, "InterestExpenseNonoperating", 2025, "2385"))
    found = store.lookup(company, Catalog().find("charge_interets"), [Period(2022), Period(2023), Period(2024), Period(2025)]).found
    assert {period.year: found[period].fact.value for period in found} == {2022: 2063, 2023: 1968, 2025: 2385}      # 2024 reste absent
    assert found[Period(2025)].usual_concept == "InterestExpense"


def test_different_lines_are_never_mixed():
    company, store = company_with((2023, "CommercialPaper", 2023, "100"), (2024, "ShortTermBorrowings", 2023, "150"),
                                  (2024, "ShortTermBorrowings", 2024, "160"))
    found = store.lookup(company, Catalog().find("emprunts_court_terme"), [Period(2023), Period(2024)]).found
    assert {item.fact.concept for item in found.values()} == {"ShortTermBorrowings"}
    company, store = company_with((2023, "CommercialPaper", 2022, "0"), (2023, "CommercialPaper", 2023, "7"), (2024, "DebtCurrent", 2022, "0"),
                                  (2024, "DebtCurrent", 2024, "9"))
    assert len(store.lookup(company, Catalog().find("emprunts_court_terme"), [Period(2023), Period(2024)]).found) == 1


def test_total_debt_is_never_given_as_long_term_part():
    company, store = company_with((2024, "LongTermDebt", 2024, "13000"))
    assert not store.lookup(company, Catalog().find("dette_long_terme"), [Period(2024)]).found
    assert store.lookup(company, Catalog().find("dette_long_terme_totale"), [Period(2024)]).found


def test_capital_ratio_of_the_group_is_separate_from_its_bank():
    concept, unit = "CommonEquityTier1CapitaltoRiskWeightedAssets", {"numerator": ["{x}pure"], "denominator": []}
    method = {"{x}RiskWeightedAssetsCalculationMethodologyAxis": {"member": "{jpm}BaselIIIStandardizedMember"}}
    group = {**method, "{x}ConsolidatedEntitiesAxis": {"member": "{srt}ParentCompanyMember"}}
    bank = {**method, "{x}LegalEntityAxis": {"member": "{jpm}JpmorganChaseBankNAMember"}}
    parent_only = {"{x}ConsolidatedEntitiesAxis": {"member": "{srt}ParentCompanyMember"}}
    company, store = company_with((2025, concept, 2025, "0.146", unit, group), (2025, concept, 2025, "0.153", unit, bank),
                                  (2025, concept, 2025, "0.9", unit, parent_only))
    lookup = store.lookup(company, Catalog().find("ratio_cet1"), [Period(2025)], "Standardized")
    assert lookup.versions == []
    assert lookup.found[Period(2025)].fact.value == Decimal("0.146") and len(lookup.segments) == 1
    assert not store.lookup(company, Catalog().find("ratio_cet1"), [Period(2025)]).found


def cet1(*rows):
    concept, unit = "CommonEquityTier1CapitaltoRiskWeightedAssets", {"numerator": ["{x}pure"], "denominator": []}
    return company_with(*((year, concept, year, value, unit, {
        "{x}RiskWeightedAssetsCalculationMethodologyAxis": {"member": f"{{jpm}}{member}Member"},
        "{x}ConsolidatedEntitiesAxis": {"member": "{srt}ParentCompanyMember"}}) for year, member, value in rows))


@pytest.mark.parametrize("segment", ["", "Standardized"])
def test_every_version_of_a_ratio_is_shown(toolbox, runtime, segment):
    company, toolbox.facts = cet1((2022, "BaselIIIStandardizedTransitional", "0.119"), (2022, "BaselIIIAdvancedTransitional", "0.127"),
                                  (2025, "BaselIIIStandardized", "0.146"), (2025, "BaselIIIAdvanced", "0.141"))
    toolbox.corpus = Corpus([company])
    text, names = toolbox.chercher_chiffres(["ratio_cet1"], ["TEST"], ["2022"], runtime, segment=segment)
    assert len(names) == 2 and "0,1190" in text and "0,1270" in text
    assert "plusieurs versions" in text and "Non trouvé" not in text


def test_segments_of_an_amount_are_not_versions_of_the_total(toolbox, runtime):
    company, toolbox.facts = company_with((2024, "Revenues", 2024, "10", USD, IPHONE))
    toolbox.corpus = Corpus([company])
    text, names = toolbox.chercher_chiffres(["revenu"], ["TEST"], ["2024"], runtime)
    assert not names and "Segments présents : I Phone" in text


def test_small_amounts_per_share_keep_their_decimals():
    assert show(Decimal("0.016"), "USD/action") == "0,016 USD/action" and show(Decimal("0.17"), "USD/action") == "0,17 USD/action"


def test_member_names_are_readable():
    assert readable("{x}AmazonWebServicesSegmentMember") == "Amazon Web Services"


def calculate(toolbox, runtime, *formulas):
    calculs = [Calcul(nom=name, formule=formula, format=kind) for name, formula, kind in formulas]
    return toolbox.calculer(calculs, runtime)


def test_margins_and_their_change(toolbox, runtime):
    toolbox.chercher_chiffres(["revenu", "resultat_net"], ["AAPL"], ["2023", "2024"], runtime)
    text, names = calculate(toolbox, runtime, ("marge_2023", "C3 / C1", "pourcentage"), ("marge_2024", "C4 / C2", "pourcentage"),
                            ("ecart", "marge_2024 - marge_2023", "points"))
    assert names == ["R1", "R2", "R3"]
    assert "25,3 %" in text and "24,0 %" in text and "-1,3 points (calcul : R2 - R1)" in text


@pytest.mark.parametrize(("formula", "kind", "reason"), [
    ("C1 / 391035000000", "ratio", "écrit à la main"), ("C1 + C3 / C1", "montant", "Impossible d'additionner"),
    ("C1 - C3", "pourcentage", "donne des USD"), ("C1 / (C1 - C1)", "ratio", "division par zéro"), ("C99 / C1", "ratio", "n'existe pas"),
    ("__import__('os')", "ratio", "contient seulement"), ("C1 /", "ratio", "illisible")])
def test_wrong_formulas_are_refused(toolbox, runtime, formula, kind, reason):
    toolbox.chercher_chiffres(["revenu", "resultat_net"], ["AAPL"], ["2023", "2024"], runtime)
    text, names = calculate(toolbox, runtime, ("essai", formula, kind))
    assert not names and reason in text


def test_average_growth(toolbox, runtime):
    toolbox.chercher_chiffres(["revenu"], ["AAPL"], ["2022", "2024"], runtime)
    text, _ = calculate(toolbox, runtime, ("croissance", "(C2 / C1) ** (1/2) - 1", "pourcentage"))
    assert "-0,4 %" in text


def test_mixed_durations_are_reported(toolbox, runtime):
    toolbox.chercher_chiffres(["revenu"], ["AAPL"], ["2024", "2024-Q3"], runtime)
    assert "durées différentes (3 mois, 12 mois)" in calculate(toolbox, runtime, ("part", "C2 / C1", "pourcentage"))[0]


def test_table_cell_can_be_used_in_a_calculation(toolbox, runtime):
    text, names = toolbox.chercher_tableau("commercial paper", "AAPL", runtime, ["2024"])
    assert names == ["T1"] and "4. Commercial paper | 9,967 | 5,985" in text
    text, _ = calculate(toolbox, runtime, ("hausse", "T1_4_1 - T1_4_2", "montant"), ("taux", "T1_5_1 + 0*C1", "pourcentage"))
    assert "3,982 milliards USD" in text
    assert references("La dette monte [T1_4_1, C2]. Le taux baisse [R1][P2].") == ["T1_4_1", "C2", "R1", "P2"]
    assert TABLE.metadata["scale"] == 1_000_000


def test_text_is_shown_once_to_the_same_agent(toolbox, runtime):
    first, _ = toolbox.hybrid_search("income tax charge", runtime, ["AAPL"], ["2024"])
    second, names = toolbox.hybrid_search("state aid decision", runtime, ["AAPL"], ["2024"])
    assert "State Aid Decision" in first and second.startswith("Déjà affichés plus haut : P1") and "idée est épuisée" in second and names == ["P1"]


def test_each_company_and_year_keeps_its_place(toolbox, runtime):
    toolbox.hybrid_search("risk factors", runtime, ["AAPL", "NVDA"], ["2024", "2019"])
    _, groups, _ = toolbox.passages.requests[-1]
    assert [group["cik"] for group in groups] == [[APPLE.cik], [NVIDIA.cik]]


def test_skills_are_complete():
    skills, catalog = SkillLibrary(), Catalog()
    assert len(skills.skills) == 10 and all(skill.content for skill in skills.skills.values())
    assert all(measure.fiche in skills.skills for measure in catalog.measures.values() if measure.fiche)
