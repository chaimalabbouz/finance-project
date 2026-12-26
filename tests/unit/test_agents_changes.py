"""Les variations écrites sans calcul : une juste reçoit sa preuve, une fausse est signalée."""
import pytest

from app.agents import citations
from app.agents.calculator import Calcul
from app.agents.changes import prove_changes
from app.agents.contracts import ReponseFinale
from app.agents.session import AgentContext, Session
from app.agents.testing import build_toolbox


class Runtime:
    context = None


@pytest.fixture
def session():
    """C1, C2 : revenu d'Apple 2023 et 2024. C3, C4 : résultat net. R1, R2 : marges nettes."""
    session, runtime, toolbox = Session("question", 100), Runtime(), build_toolbox()
    runtime.context = AgentContext(session, "analyse", 6)
    toolbox.chercher_chiffres(["revenu", "resultat_net"], ["AAPL"], ["2023", "2024"], runtime)
    toolbox.calculer([Calcul(nom="marge_2023", formule="C3 / C1", format="pourcentage"),
                      Calcul(nom="marge_2024", formule="C4 / C2", format="pourcentage")], runtime)
    return session


def checked(text, session):
    text = prove_changes(citations.clean(text), session.book, session.calculator)
    return text, [problem.reason for problem in citations.check(ReponseFinale(statut="complete", texte=text), session.book)]


@pytest.mark.parametrize(("text", "formula"), [
    ("La marge passe de 25,3 % à 24,0 %, soit une baisse de 1,3 point [R1][R2].", "R2 - R1"),
    ("Le revenu progresse de 2,0 % [C1][C2].", "C2 / C1 - 1"), ("Le résultat net recule de 3,4 % [C3, C4].", "C4 / C3 - 1"),
    ("Le revenu progresse de 2,0 % [C2].", "C2 / C1 - 1"), ("Le résultat net varie de -3,4 % [C4].", "C4 / C3 - 1"),
    ("Le revenu gagne 7,8 milliards de dollars [C2].", "C2 - C1"), ("Net margin fell by 1.3 percentage points [R2].", "R2 - R1")])
def test_true_change_gets_its_calculation(text, formula, session):
    result, reasons = checked(text, session)
    assert reasons == [] and session.book.items["R3"].formula == formula and "[R3]" in result


@pytest.mark.parametrize("text", [
    "La marge baisse de 2,3 points [R1][R2].", "Le revenu progresse de 4,0 % [C1][C2].", "Le revenu varie de -2,0 % [C1][C2].",
    "La marge baisse de 1,3 % [R1][R2].", "Le revenu progresse de 3,4 % [C1][C2].", "Le revenu progresse de 2,0 %."])
def test_wrong_change_is_still_refused(text, session):
    result, reasons = checked(text, session)
    assert reasons and "R3" not in session.book.items and result == text


def test_real_answer_keeps_its_margins(session):
    text = ("En 2024, la marge nette d'Apple passe de 25,3 % à 24,0 % (environ 1,3 point de moins) [R1, R2]. "
            "Le revenu progresse de 2,0 % alors que le résultat net recule de 3,4 % [R1, C3, C1].")
    result, reasons = checked(text, session)
    assert reasons == [] and {session.book.items[name].formula for name in ("R3", "R4", "R5")} == {"R2 - R1", "C2 / C1 - 1", "C4 / C3 - 1"}
    assert "24,0 % (environ 1,3 point" in result
