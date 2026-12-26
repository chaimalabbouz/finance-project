"""Le contrôle de la réponse : un numéro inventé ou un chiffre changé ne passe pas."""
from decimal import Decimal

import pytest

from app.agents import citations
from app.agents.contracts import ReponseFinale
from app.agents.evidence import EvidenceBook


@pytest.fixture
def book():
    book = EvidenceBook()
    book.add("chiffre", "1", title="Revenu 2024", text="", value=Decimal("391035000000"), unit="USD", url="https://sec.gov/a")
    book.add("resultat", "2", title="Marge nette", text="", value=Decimal("0.23971"), unit="%", formula="C2 / C1", sources=["C1"])
    book.add("passage", "3", title="Impôt", text="a one-time income tax charge of $10.2 billion, or 10,246 in millions, up 24.1%")
    return book


def problems(text, book, status="complete"):
    return citations.check(ReponseFinale(statut=status, texte=citations.clean(text)), book)


@pytest.mark.parametrize("text", [
    "Le revenu est de 391,0 milliards de dollars [C1].", "Revenue was $391.0 billion [C1].", "Le revenu est de 391 035 millions USD [C1].",
    "La marge nette est de 24,0 % [R1].", "En 2024, la marge atteint 23,97 %. [R1] Elle baisse.", "Une charge de 10,2 milliards [P1].",
    "Une charge de 10 246 millions de dollars [P1].", "Le taux monte de 24,1 % [P1].", "| 2024 | 24,0 % [R1] | 391,035 milliards [C1] |",
    "Selon le 10-K du 01/11/2024, 3 segments progressent [P1]."])
def test_true_figures_pass(text, book):
    assert problems(text, book) == []


@pytest.mark.parametrize(("text", "reason"), [
    ("La marge nette est de 25,0 % [R1].", "n'est pas dans R1"), ("Le revenu est de 401 milliards [C1].", "n'est pas dans C1"),
    ("Le revenu est de 391 millions [C1].", "n'est pas dans C1"), ("La marge est de 24,0 % [R7].", "R7 n'existe pas"),
    ("La marge est de 24,0 %. Le revenu baisse [C1].", "n'a pas de preuve"), ("Le revenu baisse.", "ne cite aucune preuve")])
def test_wrong_figures_are_found(text, reason, book):
    assert any(reason in problem.reason for problem in problems(text, book))


def test_links_written_by_the_model_are_removed():
    assert citations.clean("Voir [le rapport](https://faux.com) ou https://faux.com [C1].") == "Voir le rapport ou [C1]."


def test_unproven_sentences_are_removed(book):
    answer = ReponseFinale(statut="complete", texte="La marge est de 24,0 % [R1]. Le revenu est de 500 milliards [C1].")
    cleaned = citations.remove(answer, citations.check(answer, book), book)
    assert cleaned.statut == "partielle" and cleaned.texte == "La marge est de 24,0 % [R1]." and cleaned.manque


@pytest.mark.parametrize("text", [
    "Sans cet élément fiscal exceptionnel, le résultat net aurait progressé en ligne avec le résultat opérationnel.",
    "*Remarque :* Un ROIC aussi élevé est typique d'entreprises comme Apple qui rachètent beaucoup leurs actions.",
    "La croissance des services ne dépend pas des ventes de téléphones cette année.",
    "The company is not exposed to currency changes in the European market."])
def test_claims_without_proof_are_removed_without_blaming_the_rest(text, book):
    answer = ReponseFinale(statut="complete", texte=f"La marge est de 24,0 % [R1]. {text}")
    found = citations.check(answer, book)
    cleaned = citations.remove(answer, found, book)
    assert [problem.figure for problem in found] == [False]
    assert (cleaned.statut, cleaned.texte, cleaned.manque) == ("complete", "La marge est de 24,0 % [R1].", [])


@pytest.mark.parametrize("text", [
    "Voici le détail du calcul pour l'exercice 2024 :", "## Une évolution contrastée entre les deux années fiscales",
    "Le cours de l'action du jour n'est pas dans les documents SEC.", "Je n'ai pas cette donnée sur le cours de l'action aujourd'hui.",
    "Le cours de bourse ne figure pas dans la base.", "Les documents SEC ne donnent pas le cours de l'action du jour.",
    "Aucune information sur le cours actuel de cette action.", "Today's share price is not in the SEC documents.",
    "The filings do not give the current share price today.", "I don't have the current share price for this company.",
    "Je n'ai pas trouvé la cause de cette baisse dans les documents.", "La formule utilisée retire la trésorerie et les placements."])
def test_sentences_about_the_answer_need_no_proof(text, book):
    assert problems(f"La marge est de 24,0 % [R1].\n{text}", book) == []


def test_only_the_wrong_detail_is_removed(book):
    answer = ReponseFinale(statut="complete", texte="La marge est de 24,0 % (contre 31,0 % avant) [R1]. Elle atteint 24,0 %, soit 9,9 points de moins [R1].")
    cleaned = citations.remove(answer, citations.check(answer, book), book)
    assert cleaned.texte == "La marge est de 24,0 % [R1]. Elle atteint 24,0 % [R1]." and cleaned.statut == "partielle"


def test_nothing_left_means_not_found(book):
    answer = ReponseFinale(statut="complete", texte="Le revenu est de 500 milliards [C1].")
    assert citations.remove(answer, citations.check(answer, book), book).statut == "introuvable"
