"""Le parcours complet avec un faux LLM : délégation, limites, répétitions, pannes et changement de modèle."""
from dataclasses import replace

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from app.agents.contracts import LLMCall, Step
from app.agents.errors import ModelsUnavailable
from app.agents.llm import GEMINI_SIGNATURES, ModelChain, build_chat, fit, service_message, sign_foreign_calls
from app.agents.rendering import to_markdown
from app.agents.session import AgentContext, Session
from app.agents.testing import SETTINGS, build_assistant, build_toolbox, fake_model

MARGIN_TASK = {"objectif": "Calculer la marge nette et son évolution", "entreprises": ["AAPL"], "periodes": ["2023", "2024"]}
CAUSE_TASK = {"objectif": "Trouver pourquoi l'impôt augmente", "entreprises": ["AAPL"], "periodes": ["2024"]}
FIGURES = ("chercher_chiffres", {"mesures": ["revenu", "resultat_net"], "entreprises": ["AAPL"], "periodes": ["2023", "2024"]})
MARGINS = ("calculer", {"calculs": [{"nom": "marge_2023", "formule": "C3 / C1", "format": "pourcentage"},
                                    {"nom": "marge_2024", "formule": "C4 / C2", "format": "pourcentage"}]})
SEARCH = ("hybrid_search", {"texte": "effective tax rate increased due to", "entreprises": ["AAPL"], "periodes": ["2024"]})


def final(text, status="complete", missing=()):
    return [("ReponseFinale", {"statut": status, "texte": text, "manque": list(missing)})]


def result(text, proofs=(), missing=()):
    return [("Resultat", {"reponse": text, "preuves": list(proofs), "manque": list(missing)})]


def turn(messages):
    return sum(message.type == "ai" for message in messages)


def two_agents(agent, messages, tools):
    step = turn(messages)
    if agent == "analyse":
        return [[FIGURES], [MARGINS], result("La marge nette passe de 25,3 % [R1] à 24,0 % [R2].", ["R1", "R2"])][step]
    if agent == "recherche":
        return [[SEARCH], result("Une charge d'impôt unique de 10,2 milliards explique la hausse [P1].", ["P1"])][step]
    return [[("agent_analyse", MARGIN_TASK), ("agent_recherche", CAUSE_TASK)],
            final("La marge nette passe de 25,3 % [R1] à 24,0 % [R2]. Apple cite un impôt unique de 10,2 milliards de dollars [P1].")][step]


def test_two_agents_then_one_proven_answer():
    seen = []
    answer = build_assistant(two_agents).ask("Pourquoi la marge nette d'Apple baisse-t-elle ?", on_step=seen.append)
    assert (answer.status, answer.cited, answer.problems) == ("complete", ["R1", "R2", "P1"], [])
    assert {record.agent for record in answer.tasks} == {"analyse", "recherche"}
    assert {(step.agent, step.tool) for step in answer.steps} >= {("analyse", "calculer"), ("recherche", "hybrid_search"), ("orchestrateur", "agent_analyse")}
    assert len(answer.calls) == 7 and answer.input_tokens == 700 and seen == answer.steps
    page = to_markdown(answer)
    assert "- [R2] marge 2024 = 24,0 % (C4 / C2)" in page and "- Apple, 10-K déposé le 01/11/2024 : https://www.sec.gov/a24.htm" in page
    assert "  - [C4] Résultat net, part des actionnaires, 2024 = 93,736 milliards USD" in page and "  - [P1] Apple | 10-K" in page
    assert page.count("https://www.sec.gov/a24.htm") == 1


def test_simple_question_needs_two_calls():
    def script(agent, messages, tools):
        return [[("chercher_chiffres", {"mesures": ["revenu"], "entreprises": ["Apple"], "periodes": ["2024"]})],
                final("Le revenu d'Apple est de 391,0 milliards de dollars [C1].")][turn(messages)]

    answer = build_assistant(script).ask("Revenu d'Apple en 2024 ?")
    assert answer.status == "complete" and len(answer.calls) == 2


def test_repeated_tool_call_is_not_run_twice():
    toolbox = build_toolbox()

    def script(agent, messages, tools):
        return [[SEARCH, SEARCH], [SEARCH], final("Apple cite un impôt unique de 10,2 milliards [P1].")][turn(messages)]

    answer = build_assistant(script, toolbox=toolbox).ask("Pourquoi l'impôt monte-t-il ?")
    assert len(toolbox.passages.requests) == 1
    assert sorted(step.status for step in answer.steps) == ["ok", "repeated", "repeated"] and answer.status == "complete"


S27_SEARCHES = [        # les vraies recherches de la question « Pourquoi la marge nette d'Apple a-t-elle baissé en 2024 ? »
    "net income increased decreased primarily driven by due to fiscal year compared to 2023",
    "Net income decreased increased operating income provision for income taxes 2024 compared to 2023",
    "Operating income increased during 2024 compared to 2023 due primarily to",
    "Operating income increased during 2024 compared to 2023 due to higher net sales of Services cost savings",
    "Operating income increased during 2024 compared to 2023 due to higher total net sales and higher gross margin"]


def statuses(texts, **filters):
    context = AgentContext(Session("Question", 60), "recherche", 4)
    steps = [Step(agent="recherche", round=1, tool="hybrid_search", arguments={"texte": text, **filters}) for text in texts]
    return ["repeated" if context.repeated(step.tool, step.arguments, step) else "ok" for step in steps]


def test_same_idea_with_another_supposed_cause_is_not_searched_again():
    assert statuses(S27_SEARCHES, entreprises=["AAPL"]) == ["ok", "ok", "ok", "repeated", "repeated"]


@pytest.mark.parametrize("texts", [
    ["iPhone net sales increased 2024 compared to 2023 due to", "Services net sales increased 2024 compared to 2023 due to"],
    ["gross margin 2023", "gross margin 2024"], ["risk factors competition", "risk factors regulation"], ["due to tariffs", "due to interest rates"]])
def test_another_subject_or_year_is_searched(texts):
    assert statuses(texts) == ["ok", "ok"]


def test_failed_search_can_be_tried_again():
    context = AgentContext(Session("Question", 60), "recherche", 4)
    first, second = (Step(agent="recherche", round=1, tool="hybrid_search", arguments={"texte": text}) for text in S27_SEARCHES[2:4])
    context.repeated(first.tool, first.arguments, first)
    context.forget(first)
    assert context.repeated(second.tool, second.arguments, second) is None


def test_analyst_receives_figures_the_orchestrator_forgot_to_give():
    def script(agent, messages, tools):
        if agent == "analyse":
            assert "à utiliser sans les redemander" in messages[0].text and "[C4]" in messages[0].text
            return [[MARGINS], result("La marge nette passe de 25,3 % [R1] à 24,0 % [R2].")][turn(messages)]
        return [[FIGURES], [("agent_analyse", MARGIN_TASK)], final("La marge nette passe de 25,3 % [R1] à 24,0 % [R2].")][turn(messages)]

    answer = build_assistant(script).ask("Marge ?")
    assert answer.status == "complete" and [step.tool for step in answer.steps] == ["chercher_chiffres", "calculer", "agent_analyse"]
    assert answer.steps[-1].evidence == ["R1", "R2"]


def test_the_three_agents_are_three_blocks_of_the_graph():
    graph = build_assistant(two_agents).graph
    edges = {(edge.source, edge.target) for edge in graph.get_graph().edges}
    assert {("orchestrateur", "recherche"), ("orchestrateur", "analyse"), ("recherche", "orchestrateur"), ("analyse", "orchestrateur"),
            ("orchestrateur", "controler")} <= edges
    passages = [set(update) for update in graph.stream({"question": "Pourquoi ?"}, context=Session("Pourquoi ?", 60), stream_mode="updates")]
    assert passages[0] == {"orchestrateur"} and passages[1] | passages[2] == {"analyse", "recherche"}
    assert passages[3:] == [{"orchestrateur"}, {"controler"}]


def test_orchestrator_reads_the_result_in_place_of_the_waiting_message():
    def script(agent, messages, tools):
        if agent == "orchestrateur" and turn(messages):
            replies = [message.text for message in messages if message.type == "tool"]
            assert len(replies) == 3 and "Tâche confiée." not in replies and sum("Résultat de agent_" in text for text in replies) == 2
        if agent == "orchestrateur" and not turn(messages):
            return [FIGURES, *two_agents(agent, messages, tools)]
        return two_agents(agent, messages, tools)

    assert build_assistant(script).ask("Pourquoi ?").status == "complete"


def test_agent_failure_does_not_stop_the_question(monkeypatch):
    show = AgentContext.show
    monkeypatch.setattr(AgentContext, "show", lambda self, items: 1 / 0 if self.agent == "analyse" else show(self, items))

    def script(agent, messages, tools):
        if agent == "orchestrateur" and turn(messages):
            return final("Apple cite un impôt unique de 10,2 milliards [P1].", "partielle", ["Les marges"])
        return two_agents(agent, messages, tools)

    answer = build_assistant(script).ask("Pourquoi ?")
    assert answer.status == "partielle" and [step.status for step in answer.steps if step.tool == "agent_analyse"] == ["failed"]


def test_agent_that_never_stops_is_forced_to_conclude():
    def script(agent, messages, tools):
        if agent == "analyse":
            if tools == ["Resultat"]:
                return result("Rien de plus.", missing=["La réponse"])
            return [("chercher_chiffres", {"mesures": ["revenu"], "entreprises": ["AAPL"], "periodes": [str(2010 + turn(messages))]})]
        if tools == ["ReponseFinale"] or turn(messages):
            return final("Je n'ai pas trouvé.", "introuvable")
        return [("agent_analyse", MARGIN_TASK)]

    answer = build_assistant(script).ask("Question sans fin")
    assert sum(call.agent == "analyse" for call in answer.calls) == 6 and answer.status == "introuvable"


def test_third_round_is_refused():
    def script(agent, messages, tools):
        if agent == "analyse":
            return result("Rien.", missing=["Tout"])
        if tools == ["ReponseFinale"]:
            return final("Je n'ai pas trouvé.", "introuvable")
        return [("agent_analyse", {**MARGIN_TASK, "objectif": f"Essai numéro {turn(messages)}"})]

    answer = build_assistant(script).ask("Encore")
    assert len(answer.tasks) == 2 and answer.steps[-1].status == "refused"


def test_wrong_figure_is_corrected_once():
    def script(agent, messages, tools):
        if "contrôle automatique" in messages[-1].text:
            assert "39,0 milliards" in messages[-1].text and tools == ["ReponseFinale"]
            return final("Le revenu est de 391,0 milliards [C1].")
        return [[("chercher_chiffres", {"mesures": ["revenu"], "entreprises": ["AAPL"], "periodes": ["2024"]})],
                final("Le revenu est de 39,0 milliards [C1].")][turn(messages)]

    answer = build_assistant(script).ask("Revenu ?")
    assert answer.text == "Le revenu est de 391,0 milliards [C1]." and answer.status == "complete" and not answer.problems


def test_memory_answer_without_proof_is_blocked():
    answer = build_assistant(lambda agent, messages, tools: final("Le revenu est de 391 milliards.")).ask("Revenu d'Apple ?")
    assert answer.status == "introuvable" and "391" not in answer.text


def test_history_is_given_to_the_orchestrator():
    def script(agent, messages, tools):
        assert [message.text for message in messages] == ["Quelle est la marge ?", "De quelle entreprise ?", "Apple"]
        return final("Quelle année ?", "precision")

    answer = build_assistant(script).ask("Apple", history=[("user", "Quelle est la marge ?"), ("assistant", "De quelle entreprise ?")])
    assert answer.status == "precision"


class ServiceError(Exception):
    def __init__(self, status, text="erreur"):
        super().__init__(text)
        self.status_code = status


def failing(status, text="erreur"):
    def script(agent, messages, tools):
        raise ServiceError(status, text)
    return script


def greeting(agent, messages, tools):
    return final("Bonjour.", "conversation")


def test_next_model_takes_over_and_the_first_is_left_alone():
    pauses = []
    assistant = build_assistant(failing(429, "Quota exceeded: requests per day"), greeting, pauses=pauses)
    assert [call.status for call in assistant.ask("Bonjour").calls] == ["quota du jour ou du mois atteint", "ok"]
    assert [call.model for call in assistant.ask("Bonjour").calls] == ["faux-2"] and pauses == []


def test_temporary_failure_is_retried_with_longer_pauses():
    attempts, pauses = [], []

    def script(agent, messages, tools):
        attempts.append(1)
        if len(attempts) < 3:
            raise ServiceError(503)
        return greeting(agent, messages, tools)

    assert build_assistant(script, pauses=pauses).ask("Bonjour").status == "conversation"
    assert len(pauses) == 2 and 1.5 < pauses[0] < 2.5 < pauses[1] < 5


def test_empty_answer_goes_to_the_next_model():
    answer = build_assistant(lambda agent, messages, tools: [], greeting).ask("Bonjour")
    assert [call.status for call in answer.calls] == ["réponse sans appel d'outil"] * 3 + ["ok"]


def test_total_failure_is_a_technical_problem_not_an_absence_of_answer():
    answer = build_assistant(failing(401), failing(500)).ask("Revenu d'Apple ?")
    assert answer.status == "panne" and "Problème technique" in answer.text


def test_broken_tool_is_a_technical_problem(monkeypatch):
    toolbox = build_toolbox()
    monkeypatch.setattr("langchain.agents.middleware.tool_retry.time.sleep", lambda seconds: None)
    toolbox.passages.search = lambda *arguments: (_ for _ in ()).throw(ConnectionError("qdrant"))

    def script(agent, messages, tools):
        return [[SEARCH], final("Je n'ai pas trouvé.", "introuvable")][turn(messages)]

    answer = build_assistant(script, toolbox=toolbox).ask("Risques ?")
    assert answer.status == "panne" and "ConnectionError" in answer.problems[0]


def test_minute_limit_waits_only_when_no_other_model_is_free():
    pauses = []
    model = fake_model(greeting, calls_per_minute=1)
    chain = ModelChain([model], SETTINGS, sleep=pauses.append)
    model.started(LLMCall(agent="x", provider="x", model="x"))
    with pytest.raises(ModelsUnavailable):
        chain.call("orchestrateur", [HumanMessage("bonjour")], lambda *_: None, lambda call: None)


def conversation():
    """Deux recherches : la première est ancienne, la deuxième n'a pas encore été lue par le modèle."""
    call = [{"name": "hybrid_search", "args": {}, "id": "a"}]
    return [HumanMessage("question"), AIMessage("", tool_calls=call), ToolMessage("ancien " * 1000, tool_call_id="a"),
            AIMessage("", tool_calls=[{**call[0], "id": "b"}]), ToolMessage("nouveau " * 500, tool_call_id="b")]


def test_small_model_loses_old_results_but_never_the_new_ones():
    shorter = fit(conversation(), 3500)
    assert "raccourci" in shorter[2].text and "raccourci" not in shorter[4].text
    assert fit(conversation(), 2000) is None


def groq_refusal(text):
    """Le refus de Groq quand le modèle écrit sa réponse au lieu d'appeler l'outil final."""
    error = ServiceError(400, "Tool choice is required, but model did not call a tool")
    error.body = {"error": {"message": str(error), "code": "tool_use_failed", "failed_generation": text}}
    return error


def test_answer_written_as_text_is_kept_when_it_has_proofs():
    def script(agent, messages, tools):
        if turn(messages) == 0:
            return [("chercher_chiffres", {"mesures": ["revenu"], "entreprises": ["AAPL"], "periodes": ["2024"]})]
        raise groq_refusal("Le revenu est de 391,0 milliards [C1].")

    answer = build_assistant(script).ask("Revenu ?")
    assert (answer.status, answer.text, len(answer.calls)) == ("complete", "Le revenu est de 391,0 milliards [C1].", 2)
    assert answer.calls[1].status == "ok" and answer.calls[1].input_tokens > 0


def test_text_without_proof_is_not_kept():
    def script(agent, messages, tools):
        raise groq_refusal("Le revenu est de 391 milliards.")

    calls = build_assistant(script, greeting).ask("Revenu ?").calls
    assert [call.status for call in calls] == ["réponse sans appel d'outil"] * 3 + ["ok"]


def test_tokens_per_minute_are_respected():
    model = fake_model(greeting, tokens_per_minute=7000)
    model.started(LLMCall(agent="x", provider="x", model="x", input_tokens=4000, output_tokens=200))
    assert model.wait(2000) == 0 and 55 < model.wait(5300) <= 60


def test_change_of_model_is_announced_once(caplog):
    caplog.set_level("INFO", logger="app.agents.llm")
    build_assistant(failing(401), greeting).ask("Bonjour")
    assert [record.short for record in caplog.records if hasattr(record, "short")] == ["faux-1 : clé refusée. faux-2 prend le relais."]


def test_cohere_receives_the_whole_tool_description():
    chat = build_chat("cohere", "command-a-03-2025", replace(SETTINGS, cohere_api_key="x"))
    sent = chat.bind_tools(build_toolbox().select("chercher_chiffres", "calculer"), tool_choice="any").kwargs
    figures, calculs = (tool["function"]["parameters"]["properties"] for tool in sent["tools"])
    assert sent["tool_choice"] == "REQUIRED"
    assert figures["mesures"]["items"] == {"type": "string"} and "minItems" not in figures["mesures"]
    assert {"nom", "formule", "format"} <= set(calculs["calculs"]["items"]["properties"])


def test_service_message_has_no_headers():
    assert service_message(groq_refusal("x")) == "Tool choice is required, but model did not call a tool"


def test_gemini_accepts_calls_made_by_another_model():
    own = AIMessage("", tool_calls=[{"name": "x", "args": {}, "id": "c"}], additional_kwargs={GEMINI_SIGNATURES: {"c": "vraie"}})
    signed = sign_foreign_calls([*conversation(), own])
    assert set(signed[1].additional_kwargs[GEMINI_SIGNATURES]) == {"a"} and signed[-1] is own


def test_plain_text_question_uses_the_same_models():
    model = fake_model(greeting)
    model.chat = model.chat.model_copy()
    object.__setattr__(model.chat, "invoke", lambda messages: AIMessage("quatre"))
    calls = []
    assert ModelChain([model], SETTINGS).ask_text("juge", "2 + 2 ?", calls.append) == "quatre" and calls[0].agent == "juge"
