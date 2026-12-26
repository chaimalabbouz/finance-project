"""L'évaluation des agents, avec de faux agents et un faux juge : aucun quota utilisé."""
from __future__ import annotations

import asyncio
import json
import re

import pytest
from langchain_core.embeddings import DeterministicFakeEmbedding

from app.agents.contracts import Answer, Evidence, LLMCall, Step
from app.agents.errors import ModelsUnavailable
from app.agents.testing import build_assistant
from app.evaluation_agents.checks import run_checks
from app.evaluation_agents.judge import JudgeLLM, LocalEmbeddings
from app.evaluation_agents.metrics import CONTEXT_CHARS, JudgedMetrics, read_contexts, rule_scores
from app.evaluation_agents.numbers import contains
from app.evaluation_agents.report import averages, write_csv, write_html
from app.evaluation_agents.runner import Campaign, Interrupted
from app.evaluation_agents.scenarios import CIK_BY_CODE, ExpectedValue, load_scenarios
from app.evaluation_agents.trace import ALLOWED_TOOLS

SCENARIOS = {scenario.id: scenario for scenario in load_scenarios()}
REVENUE, MARGIN, QUARTER, CAUSES, PRICE = "S01", "S12", "S05", "S27", "S31"


def step(agent, tool, evidence=(), status="ok", **arguments):
    return Step(agent=agent, round=1, tool=tool, arguments=arguments, evidence=list(evidence), status=status, seconds=0.2)


def answer(text="", status="complete", steps=(), evidence=(), **more):
    return Answer(question_id="q", question="", status=status, text=text, steps=list(steps), evidence={item.id: item for item in evidence},
                  cited=list(dict.fromkeys(re.findall(r"\[([PTCR]\d+)\]", text))),
                  calls=[LLMCall(agent="orchestrateur", provider="faux", model="faux-agent", input_tokens=900, output_tokens=80)], **more)


def figure(name="C1", company="Apple", title="Apple, revenu, 2024", value="391035000000"):
    return Evidence(id=name, kind="chiffre", title=title, text="", company=company, value=value, unit="USD")


def good_revenue():
    return answer("Le chiffre d'affaires d'Apple est de 391,0 milliards de dollars en 2024 [C1].", evidence=[figure()],
                  steps=[step("orchestrateur", "chercher_chiffres", ["C1"], mesures=["revenu"], entreprises=["AAPL"], periodes=["2024"])])


class FakeAssistant:
    def __init__(self, answers):
        self.answers, self.asked = answers, []

    def ask(self, question, *, user_id, history):
        self.asked.append(question)
        found = self.answers.pop(0)
        if isinstance(found, BaseException):
            raise found
        return found


def fake_judge(prompt, record):
    """Rend toujours un JSON favorable, selon le schéma demandé par Ragas."""
    record(LLMCall(agent="juge", provider="faux", model="faux-juge", input_tokens=500, output_tokens=50))
    schema = prompt.split("JSON Schema:\n", 1)[1].split("Do not use single quotes", 1)[0]
    return "<think>{réflexion}</think>```json\n" + json.dumps(_example(json.loads(schema))) + "\n```"


def _example(schema, root=None):
    root = root or schema
    if "$ref" in schema:
        return _example(root["$defs"][schema["$ref"].split("/")[-1]], root)
    if schema.get("type") == "object":
        return {name: 4 if name == "rating" else 0 if name == "noncommittal" else _example(item, root)
                for name, item in schema["properties"].items()}
    if schema.get("type") == "array":
        return [_example(schema["items"], root)]
    if "enum" in schema:
        return int(schema["enum"][-1])      # un nombre au lieu du texte "1", comme beaucoup de vrais modèles
    return {"integer": 1, "number": 1, "boolean": True}.get(schema.get("type"), "texte")


def judged_metrics(ask=fake_judge):
    llm = JudgeLLM(ask)
    return JudgedMetrics(llm, LocalEmbeddings(DeterministicFakeEmbedding(size=8))), llm


# --- les scénarios --------------------------------------------------------------------------


def test_scenarios_are_usable():
    assert len({scenario.question + str(scenario.historique) for scenario in SCENARIOS.values()}) == len(SCENARIOS)
    assert 10 <= len(load_scenarios(quick=True)) <= 15
    for scenario in SCENARIOS.values():
        assert set(scenario.entreprises) <= set(CIK_BY_CODE), scenario.id
        assert all(proof.entreprise in CIK_BY_CODE and re.compile(proof.motif) for proof in scenario.base), scenario.id
        assert scenario.base or not scenario.expects_answer, f"{scenario.id} n'a pas de preuve à vérifier dans la base"
        for call in (call for path in scenario.chemins or [] for call in path):
            assert call.outil in ALLOWED_TOOLS[call.agent], scenario.id


def test_expected_calculations_and_references_agree():
    for scenario in SCENARIOS.values():
        for value in scenario.valeurs:
            if value.calcul:
                assert re.fullmatch(r"[\d+\-*/(). ]+", value.calcul)
                assert eval(value.calcul) == pytest.approx(value.valeur, abs=0.006), (scenario.id, value.nom)  # noqa: S307
            assert contains(scenario.reference, value), (scenario.id, value.nom)


# --- les nombres ----------------------------------------------------------------------------


@pytest.mark.parametrize(("text", "value", "unit", "expected"), [
    ("391,035 milliards de dollars [C1]", 391_035e6, "USD", True),
    ("$391.0 billion", 391_035e6, "USD", True),
    ("**391 035** millions de dollars", 391_035e6, "USD", True),
    ("$391,035 million", 391_035e6, "USD", True),
    ("| en millions | 2024 |\n| Revenu | 391 035 |", 391_035e6, "USD", True),
    ("391,0 Md$", 391_035e6, "USD", True),
    ("391 035 000 000 dollars", 391_035e6, "USD", True),
    ("en 2024 391 035 millions", 391_035e6, "USD", True),
    ("383,3 milliards", 391_035e6, "USD", False),
    ("391 millions", 391_035e6, "USD", False),
    ("391 035 dollars", 391_035e6, "USD", False),
    ("une perte de 19,2 milliards", -19_193e6, "USD", True),
    ("24,0 % [R9]", 23.97, "%", True),
    ("**24.0%**", 23.97, "%", True),
    ("24,0", 23.97, "%", False),
    ("25,3 %", 23.97, "%", False),
    ("7,46 dollars", 7.46, "USD", True),
    ("7,49 dollars", 7.46, "USD", False),
    ("1 576 000 personnes", 1_576_000, "personnes", True),
    ("1,576,000 people", 1_576_000, "personnes", True),
    ("environ 1,58 million de personnes", 1_576_000, "personnes", True),
    ("[C24] au T3", 24, "personnes", False),
])
def test_numbers(text, value, unit, expected):
    assert contains(text, ExpectedValue(nom="x", valeur=value, unite=unit)) is expected


# --- les contrôles --------------------------------------------------------------------------


def test_good_answer_passes_every_check():
    checks = run_checks(SCENARIOS[REVENUE], good_revenue())
    assert all(check.ok for check in checks.values()), checks
    assert set(checks) == {"statut", "valeurs", "citations", "entreprises", "droits", "limites"}


def test_cumulative_figure_is_named_as_a_trap():
    check = run_checks(SCENARIOS[QUARTER], answer("Le bénéfice net est de 44,0 milliards de dollars [C1].", evidence=[figure()]))["valeurs"]
    assert not check.ok and "cumul de neuf mois" in check.detail


def test_sentence_already_removed_is_not_an_error():
    cleaned = good_revenue()
    cleaned.problems = ["Cette phrase affirme quelque chose sans preuve."]
    check = run_checks(SCENARIOS[REVENUE], cleaned)["citations"]
    assert check.ok and "retiré" in check.detail


def test_errors_are_seen():
    bad = answer("391,0 milliards [C1] [C9]", evidence=[figure(company="Microsoft")], steps=[step("recherche", "calculer")])
    bad.calls = bad.calls * 6
    checks = run_checks(SCENARIOS[REVENUE], bad)
    assert {name for name, check in checks.items() if not check.ok} == {"citations", "entreprises", "droits", "limites"}
    invented = run_checks(SCENARIOS[PRICE], answer("NVIDIA vaut 180 dollars."))
    assert not invented["statut"].ok and not invented["citations"].ok


# --- le choix des outils, avec les vraies métriques Ragas -----------------------------------


def rules(name, *steps):
    return {metric: score.value for metric, score in asyncio.run(rule_scores(SCENARIOS[name], answer(steps=steps))).items()}


def test_right_tools_score_one():
    figures = step("analyse", "chercher_chiffres", entreprises=["Apple"])
    path = [step("orchestrateur", "agent_analyse", entreprises=["AAPL"]), step("analyse", "ouvrir_skill", nom="rentabilite"),
            figures, figures, step("analyse", "calculer", operation="division")]
    assert rules(MARGIN, *path) == {"tool_call_accuracy": 1, "tool_call_f1": 1}


def test_wrong_tools_lose_points():
    wrong_agent = rules(MARGIN, step("orchestrateur", "chercher_chiffres", entreprises=["AAPL"]))
    assert wrong_agent == {"tool_call_accuracy": 0, "tool_call_f1": 0}
    no_calculation = rules(MARGIN, step("orchestrateur", "agent_analyse", entreprises=["AAPL"]),
                           step("analyse", "chercher_chiffres", entreprises=["AAPL"]))
    assert no_calculation["tool_call_accuracy"] == 1 and no_calculation["tool_call_f1"] == pytest.approx(0.8)
    wrong_company = rules(REVENUE, step("orchestrateur", "chercher_chiffres", entreprises=["MSFT"]))
    assert wrong_company["tool_call_f1"] == 0


def test_no_tool_can_be_the_right_choice():
    assert rules(PRICE) == {"tool_call_accuracy": 1, "tool_call_f1": 1}
    assert rules(PRICE, step("orchestrateur", "hybrid_search", entreprises=["NVDA"])) == {"tool_call_accuracy": 0, "tool_call_f1": 0}


# --- le juge --------------------------------------------------------------------------------


def test_every_ragas_metric_runs():
    metrics, llm = judged_metrics()
    full = good_revenue()
    full.evidence["P1"] = Evidence(id="P1", kind="passage", title="", text="Total net sales 391,035")

    async def run():
        return {name: await score() for name, score in metrics.plan(SCENARIOS[REVENUE], full).items()}

    scores = asyncio.run(run())
    assert set(scores) == {"faithfulness", "answer_relevancy", "context_precision", "context_recall", "answer_accuracy", "agent_goal_accuracy"}
    assert all(score.value is not None for score in scores.values()), scores
    assert scores["faithfulness"].value == scores["answer_accuracy"].value == 1
    assert len(llm.calls) == 9 and llm.models == ["faux-juge"]


def test_refusal_is_judged_on_the_goal_only():
    metrics, _ = judged_metrics()
    assert set(metrics.plan(SCENARIOS[PRICE], answer("Je n'ai pas cette donnée.", status="hors_donnees"))) == {"agent_goal_accuracy"}


def test_judge_gets_its_error_back_then_gives_up():
    prompts = []

    def broken(prompt, record):
        prompts.append(prompt)
        return "pas de JSON"

    metrics, _ = judged_metrics(broken)
    score = asyncio.run(metrics.plan(SCENARIOS[PRICE], answer("Non."))["agent_goal_accuracy"]())
    assert score.value is None and len(prompts) == 3 and "rejected" in prompts[1]


def test_contexts_put_cited_proofs_and_their_sources_first():
    result = Evidence(id="R1", kind="resultat", title="Marge nette", text="", value="0.24", unit="%", formula="C2 / C1", sources=["C2"])
    long = Evidence(id="P1", kind="passage", title="", text="x" * CONTEXT_CHARS)
    texts, cut = read_contexts(answer("24 % [R1]", evidence=[long, figure("C2", title="Apple, bénéfice net", value="93736000000"), result]))
    assert texts == ["[R1] Marge nette = 24,0 % (calcul : C2 / C1)", "[C2] Apple, bénéfice net = 93,736 milliards USD"] and cut


# --- la campagne ----------------------------------------------------------------------------


def test_campaign_resumes_without_asking_twice(tmp_path):
    scenarios = [SCENARIOS[REVENUE], SCENARIOS[PRICE]]
    outage = answer(status="panne")
    refusal = answer("Je n'ai pas le cours de bourse.", status="hors_donnees")
    pauses = []
    campaign = Campaign(tmp_path, sleep=pauses.append)
    first = FakeAssistant([good_revenue(), outage])
    campaign.answer_all(scenarios, first, lambda _: None)
    assert [campaign.load(scenario) is not None for scenario in scenarios] == [True, False] and pauses == [60]
    second = FakeAssistant([refusal])
    campaign.answer_all(scenarios, second, lambda _: None)
    assert second.asked == [SCENARIOS[PRICE].question]
    changed = SCENARIOS[REVENUE].model_copy(update={"reference": "autre"})
    assert campaign.load(changed) is None
    with pytest.raises(Interrupted):
        Campaign(tmp_path / "autre", sleep=pauses.append).answer_all(scenarios, FakeAssistant([outage, outage]), lambda _: None)


def test_question_is_asked_again_after_a_tool_failure(tmp_path):
    scenario, campaign = SCENARIOS[REVENUE], Campaign(tmp_path)
    partial = answer("Je n'ai pas pu chercher.", status="partielle", steps=[step("orchestrateur", "chercher_chiffres", status="failed")])
    assistant = FakeAssistant([partial, good_revenue()])
    for expected in ("partielle", "complete", "complete"):
        campaign.answer_all([scenario], assistant, lambda _: None)
        assert campaign.load(scenario).answer.status == expected
    assert len(assistant.asked) == 2


def test_real_agents_can_be_evaluated(tmp_path):
    """Le vrai parcours LangGraph des agents, avec leur petite base en mémoire et un faux LLM."""
    scenario = SCENARIOS[CAUSES]
    task = {"entreprises": ["AAPL"], "periodes": ["2023", "2024"]}

    def script(agent, messages, tools):
        turn = sum(message.type == "ai" for message in messages)
        if agent == "analyse":
            return [[("chercher_chiffres", {"mesures": ["revenu", "resultat_net"], **task})],
                    [("calculer", {"calculs": [{"nom": "marge_2023", "formule": "C3 / C1", "format": "pourcentage"},
                                               {"nom": "marge_2024", "formule": "C4 / C2", "format": "pourcentage"}]})],
                    [("Resultat", {"reponse": "25,3 % [R1] puis 24,0 % [R2].", "preuves": ["R1", "R2"], "manque": []})]][turn]
        if agent == "recherche":
            return [[("hybrid_search", {"texte": "income tax charge", **task})],
                    [("Resultat", {"reponse": "Impôt unique [P1].", "preuves": ["P1"], "manque": []})]][turn]
        text = "La marge nette passe de 25,3 % [R1] à 24,0 % [R2], à cause d'un impôt unique de 10,2 milliards de dollars [P1]."
        return [[("agent_analyse", {"objectif": "Calculer les marges", **task}), ("agent_recherche", {"objectif": "Trouver la cause", **task})],
                [("ReponseFinale", {"statut": "complete", "texte": text, "manque": []})]][turn]

    campaign = Campaign(tmp_path)
    campaign.answer_all([scenario], build_assistant(script), lambda _: None)
    metrics, llm = judged_metrics()
    campaign.judge_all([scenario], metrics, llm, lambda _: None)
    [outcome] = campaign.outcomes([scenario])
    assert outcome.success, outcome.checks
    assert {name: score.value for name, score in outcome.rules.items()} == {"tool_call_accuracy": 1, "tool_call_f1": 1}
    assert len(outcome.record.judged) == 6 and any("391,035 milliards" in text for text in read_contexts(outcome.record.answer)[0])


def test_judge_quota_keeps_the_scores_already_paid(tmp_path):
    scenario = SCENARIOS[REVENUE]
    campaign = Campaign(tmp_path)
    campaign.answer_all([scenario], FakeAssistant([good_revenue()]), lambda _: None)
    count = 0

    def limited(prompt, record):
        nonlocal count
        count += 1
        if count > 3:
            raise ModelsUnavailable("quota")
        return fake_judge(prompt, record)

    metrics, llm = judged_metrics(limited)
    with pytest.raises(Interrupted):
        campaign.judge_all([scenario], metrics, llm, lambda _: None)
    assert count == 4                       # pas d'acharnement une fois le quota atteint
    kept = campaign.load(scenario)
    assert set(kept.judged) == {"agent_goal_accuracy"} and len(kept.judge_calls) == 3
    metrics, llm = judged_metrics()
    campaign.judge_all([scenario], metrics, llm, lambda _: None)
    assert len(campaign.load(scenario).judged) == 5
    assert len(llm.calls) == 6              # le but n'est pas noté une deuxième fois


def test_report_shows_results_and_escapes_text(tmp_path):
    scenarios = [SCENARIOS[REVENUE], SCENARIOS[MARGIN], SCENARIOS[PRICE]]
    campaign = Campaign(tmp_path)
    bad = answer("<script>alert(1)</script> 30 %")
    campaign.answer_all(scenarios[:2], FakeAssistant([good_revenue(), bad]), lambda _: None)
    outcomes = campaign.outcomes(scenarios)
    write_html(outcomes, scenarios, tmp_path / "r.html")
    write_csv(outcomes, tmp_path / "r.csv")
    page = (tmp_path / "r.html").read_text(encoding="utf-8")
    assert "1 scénarios réussis sur 2" in page and "1 scénarios sur 3" in page
    assert "<script>" not in page
    assert averages(outcomes)["tool_call_f1"] == (0.5, 2)
    assert len((tmp_path / "r.csv").read_text(encoding="utf-8-sig").splitlines()) == 3
