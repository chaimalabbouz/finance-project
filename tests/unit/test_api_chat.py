"""POST /api/chat avec un faux LLM : le direct, les preuves, les limites, la mémoire et la vie privée. Sans Docker et sans clé."""
import asyncio
import io
import json
import logging
import time
from datetime import UTC, datetime
from decimal import Decimal
from threading import Event
from types import SimpleNamespace
from uuid import uuid4

import pytest

pytest.importorskip("app.security.quotas", reason="Les fichiers de l'étape 1A ne sont pas encore installés")
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from app.agents.contracts import Answer, Evidence, Step
from app.agents.testing import build_assistant
from app.agents.usage import UsageStore
from app.api import chat as chat_api
from app.api.errors import ApiError
from app.security import quotas
from app.security.current_user import User, optional_user
from app.services import chat as chat_module
from app.services import conversations, memory
from app.services.chat import PRIVATE_LOGGERS, ChatService, protect_logs, without_proofs
from app.services.documents import Place, Places
from app.services.evidence import public_evidence, public_text
from app.services.steps import StepFeed, describe

QUESTION = "Quel est le revenu secretissime d'Apple en 2024 ?"
ALI = User(id=str(uuid4()), email="ali@example.com", display_name="Ali")
FORBIDDEN = ("agent", "orchestrateur", "hybrid_search", "chercher_chiffres", "calculer", "faux-1", "gemini", "input_tokens")


def turn(messages):
    return sum(message.type == "ai" and bool(message.tool_calls) for message in messages)


def revenue(agent, messages, tools):
    return [[("chercher_chiffres", {"mesures": ["revenu"], "entreprises": ["AAPL"], "periodes": ["2024"]})],
            [("ReponseFinale", {"statut": "complete", "texte": "Le revenu d'Apple est de 391,0 milliards de dollars [C1].", "manque": []})]][turn(messages)]


class FakeEngine:
    """Garde les valeurs que UsageStore veut écrire."""

    def __init__(self):
        self.rows = []

    def begin(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *error):
        return False

    def execute(self, statement, rows=None):
        self.rows += rows or [statement.compile().params]


class World:
    """L'API avec un faux compte, de faux quotas et de fausses discussions."""

    def __init__(self, monkeypatch, script=revenue, user=None):
        self.events, self.finished, self.summaries, self.pending = [], [], [], []
        self.history, self.summary, self.engine = [], "", FakeEngine()
        self.assistant = build_assistant(script)
        self.assistant.usage = UsageStore(SimpleNamespace(engine=self.engine))
        self.service = ChatService(lambda: self.assistant)
        self.conversation_id = str(uuid4())
        monkeypatch.setattr(chat_api, "chat_service", self.service)
        monkeypatch.setattr(chat_module, "api_database", lambda: SimpleNamespace(read=lambda *args, **params: []))
        monkeypatch.setattr(quotas, "take", self.record("take"))
        monkeypatch.setattr(quotas, "give_back", self.record("give_back"))
        monkeypatch.setattr(conversations, "begin", self.begin)
        monkeypatch.setattr(conversations, "finish", self.finish)
        monkeypatch.setattr(conversations, "to_summarize", self.to_summarize)
        monkeypatch.setattr(conversations, "save_summary", self.save_summary)
        app = FastAPI()
        app.include_router(chat_api.router)
        app.add_exception_handler(ApiError, lambda request, error: JSONResponse(error.body(), error.status))
        app.dependency_overrides[optional_user] = lambda: user
        self.client = TestClient(app)

    def record(self, name):
        async def call(*args):
            self.events.append(name)
        return call

    async def begin(self, user_id, conversation_id, question, question_id):
        if conversation_id and str(conversation_id) != self.conversation_id:
            raise ApiError(404, "introuvable", "Cette discussion n'existe pas.")
        return SimpleNamespace(conversation_id=self.conversation_id, title=question[:80], history=self.history, summary=self.summary,
                               position=8, created_at=datetime(2026, 12, 27, 9, 29, tzinfo=UTC))

    async def finish(self, user_id, question_id, message, details):
        self.finished.append((user_id, question_id, message, details))

    async def to_summarize(self, user_id, conversation_id):
        return SimpleNamespace(summary="Ancien résumé.", messages=self.pending)

    async def save_summary(self, *args):
        self.summaries.append(args)

    def ask(self, **body):
        response = self.client.post("/api/chat", json={"question": QUESTION, **body})
        return response, read_events(response.text) if response.status_code == 200 else []


def read_events(text):
    events = []
    for part in text.split("\n\n"):
        fields = dict(line.split(": ", 1) for line in part.split("\n") if ": " in line and not line.startswith(":"))
        if "event" in fields:
            events.append((fields["event"], json.loads(fields["data"])))
    return events


def test_guest_gets_start_steps_and_answer(monkeypatch):
    world = World(monkeypatch)
    response, events = world.ask()
    assert response.headers["content-type"].startswith("text/event-stream")
    assert [name for name, _ in events] == ["start", "step", "answer"]
    start, step, answer = (data for _, data in events)
    assert start == {"question_id": answer["id"], "conversation": None}
    assert step == {"n": 1, "action": "chiffres", "label": "Lecture des chiffres officiels", "detail": "revenu · AAPL · 2024", "status": "ok",
                    "evidence_count": 1, "seconds": step["seconds"]}
    assert (answer["status"], answer["position"], answer["steps"]) == ("complete", None, [step])
    [proof] = answer["evidence"]
    assert (proof["id"], proof["kind"], proof["value"], proof["display"]) == ("C1", "chiffre", "391035000000", "391,035 milliards USD")
    assert proof["detail"] == "du 01/10/2023 au 28/09/2024"
    assert proof["document"] == {"id": None, "name": "Apple, 10-K déposé le 01/11/2024", "url": "https://www.sec.gov/a24.htm", "position": None}
    assert world.events == ["take"] and world.finished == [] and world.summaries == []
    assert not [word for word in FORBIDDEN if word in response.text.lower()]


def test_nothing_of_the_question_is_kept(monkeypatch):
    """Ni dans le suivi des tokens, ni dans le journal du serveur, même quand un service rend la question dans son erreur."""
    def broken(agent, messages, tools):
        raise RuntimeError(f"bad request: {messages[-1].text}")

    output = io.StringIO()
    for name in PRIVATE_LOGGERS:                                # remis comme avant à la fin du test
        logger = logging.getLogger(name)
        for setting in ("handlers", "propagate", "level"):
            monkeypatch.setattr(logger, setting, getattr(logger, setting))
    protect_logs(output)
    for script in (revenue, broken):
        world = World(monkeypatch, script)
        world.ask()
        assert world.engine.rows and "secretissime" not in str(world.engine.rows)
        first = world.engine.rows[0]
        assert (first["question"], first["answer"], first["details"], first["user_id"]) == (None, None, {}, "invite")
    assert "app.agents.llm" in output.getvalue() and "secretissime" not in output.getvalue()


def test_outage_gives_the_question_back(monkeypatch):
    def broken(agent, messages, tools):
        raise RuntimeError("503")

    world = World(monkeypatch, broken)
    _, events = world.ask()
    assert events[-1][0] == "answer" and events[-1][1]["status"] == "panne" and world.events == ["take", "give_back"]


def test_assistant_that_does_not_load_is_an_outage(monkeypatch):
    world = World(monkeypatch, user=ALI)

    def stopped():
        raise ConnectionError("Docker est arrêté")

    world.service.assistant._load = stopped
    _, events = world.ask()
    assert events[-1][1]["status"] == "panne" and world.finished[0][2]["status"] == "panne"
    world.service.assistant._load = lambda: world.assistant          # Docker est redémarré
    assert world.ask()[1][-1][1]["status"] == "complete"


def test_bug_sends_the_error_event(monkeypatch):
    world = World(monkeypatch, user=ALI)
    monkeypatch.setattr(chat_module, "public_evidence", lambda *args: 1 / 0)
    _, events = world.ask()
    assert events[-1] == ("error", chat_module.INTERNAL_ERROR.body()) and events[-1][1]["error"]["code"] == "erreur_interne"
    assert world.finished[0][2]["status"] == "panne" and world.events == ["take", "give_back"]


def test_connected_user_keeps_the_answer(monkeypatch):
    world = World(monkeypatch, user=ALI)
    _, events = world.ask(conversation_id=world.conversation_id)
    assert events[0][1]["conversation"] == {"id": world.conversation_id, "title": QUESTION}
    user_id, question_id, message, details = world.finished[0]
    assert (user_id, question_id, message) == (ALI.id, events[0][1]["question_id"], events[-1][1])
    assert (message["position"], message["created_at"]) == (8, "2026-12-27T09:29:00Z")
    assert details["steps"][0]["tool"] == "chercher_chiffres" and world.engine.rows[0]["question"] is None


def test_answer_is_sent_even_if_saving_fails(monkeypatch):
    world = World(monkeypatch, user=ALI)

    async def down(*args):
        raise ConnectionError

    monkeypatch.setattr(conversations, "finish", down)
    assert world.ask()[1][-1][1]["status"] == "complete"


@pytest.mark.parametrize(("user", "body", "status", "code"), [
    (None, {"conversation_id": str(uuid4())}, 401, "connexion_requise"),
    (ALI, {"history": [{"role": "user", "content": "Bonjour"}]}, 422, "donnees_invalides"),
    (ALI, {"conversation_id": str(uuid4())}, 404, "introuvable")])
def test_errors_before_the_stream(monkeypatch, user, body, status, code):
    world = World(monkeypatch, user=user)
    response, _ = world.ask(**body)
    assert (response.status_code, response.json()["error"]["code"]) == (status, code)
    assert world.events in ([], ["take", "give_back"]) and not world.service._busy


@pytest.mark.parametrize("body", [{"question": "   "}, {"question": "a" * 2001}, {"question": "a\0b"}, {"user_id": ALI.id},
                                  {"history": [{"role": "system", "content": "x"}]}, {"history": [{"role": "user", "content": "x"}] * 7}])
def test_invalid_requests(monkeypatch, body):
    assert World(monkeypatch).ask(**body)[0].status_code == 422


def test_one_question_at_a_time_and_three_places(monkeypatch):
    world = World(monkeypatch)
    world.service._busy = {"ip:testclient"}
    assert world.ask()[0].json()["error"]["code"] == "question_en_cours"
    world.service._busy = {"a", "b", "c"}
    assert world.ask()[0].json()["error"]["code"] == "serveur_occupe" and world.events == []


def test_work_goes_on_when_the_page_closes(monkeypatch):
    """La page n'écoute plus : la réponse est quand même enregistrée."""
    released = Event()

    def slow(agent, messages, tools):
        released.wait(5)
        return revenue(agent, messages, tools)

    world = World(monkeypatch, slow, user=ALI)

    async def ask():
        exchange = await world.service.ask(ALI, "1.2.3.4", chat_module.ChatRequest(question=QUESTION))
        events = exchange.events()
        assert (await anext(events))[0] == "start"
        await events.aclose()
        assert world.service._busy == {f"user:{ALI.id}"}
        released.set()
        await asyncio.gather(*world.service._tasks)

    asyncio.run(ask())
    assert world.finished[0][2]["status"] == "complete" and not world.service._busy


def test_history_and_summary_reach_the_assistant(monkeypatch):
    seen = []

    def script(agent, messages, tools):
        seen.append([message.text for message in messages])
        return [("ReponseFinale", {"statut": "conversation", "texte": "Bonjour", "manque": []})]

    world = World(monkeypatch, script, user=ALI)
    world.history, world.summary = [("user", "Revenu ?"), ("assistant", "391 milliards [C1, C2].")], "On parle d'Apple."
    world.ask()
    assert "On parle d'Apple." in seen[0][0] and seen[0][2:] == ["Revenu ?", "391 milliards.", QUESTION]
    assert without_proofs([("user", "[C1]"), ("assistant", "| 25,3 % [T1_3_2] |")]) == [("user", "[C1]"), ("assistant", "| 25,3 % |")]


def test_old_messages_become_a_summary(monkeypatch):
    world = World(monkeypatch, user=ALI)
    prompts = []

    def write(agent, prompt, record):
        prompts.append(prompt)
        return "Phrase utile. " * 200

    world.assistant.models.ask_text = write
    world.pending = [SimpleNamespace(position=n, role="user" if n % 2 else "assistant", content=f"message {n}") for n in range(1, 6)]
    with world.client:
        world.ask()
        assert not prompts                                      # 5 messages : trop tôt
        world.pending.append(SimpleNamespace(position=6, role="assistant", content="message 6"))
        world.ask()
        for _ in range(50):
            if world.summaries:
                break
            time.sleep(0.05)
    [(user_id, conversation_id, summary, until)] = world.summaries
    assert (user_id, conversation_id, until) == (ALI.id, world.conversation_id, 6)
    assert len(summary) <= memory.MAX_SUMMARY and summary.endswith("utile.") and "Ancien résumé." in prompts[0] and "message 6" in prompts[0]


def test_steps_hide_technical_calls():
    sent = []
    feed = StepFeed(sent.append)
    for tool, status in (("agent_analyse", "ok"), ("hybrid_search", "repeated"), ("hybrid_search", "refused"), ("nouvel_outil", "ok"), ("hybrid_search", "failed")):
        feed(Step(agent="recherche", round=1, tool=tool, status=status, arguments={"texte": "tax rate", "entreprises": ["AAPL"]}, detail="TimeoutError"))
    assert sent == feed.items and [(item.n, item.status, item.detail) for item in sent] == [(1, "failed", "tax rate · AAPL")]
    assert describe({"calculs": [{"nom": "marge", "formule": "C3 / C1"}, {"nom": "autre", "formule": "C4 / C2"}]}) == "C3 / C1, C4 / C2"
    assert describe({"mesures": ["resultat_net"], "periodes": "2024", "calculs": "illisible"}) == "resultat net · 2024"


def test_evidence_follows_the_calculations(monkeypatch):
    table = "Net sales\nColumns: Year | 2024 | 2023\nProducts | 294,866 | 298,085"
    evidence = {
        "P1": Evidence(id="P1", kind="passage", title="Risques", text="Apple | 10-K\nLigne 1\nLigne 2", url="https://sec.gov/a", metadata={"chunk_id": "p", "document": "Apple, 10-K"}),
        "P2": Evidence(id="P2", kind="passage", title="Pas cité", text="x\ny"),
        "T1": Evidence(id="T1", kind="tableau", title="Ventes", text="", url="https://sec.gov/a", metadata={"chunk_id": "t", "content": table, "document": "Apple, 10-K"}),
        "C1": Evidence(id="C1", kind="chiffre", title="Revenu", text="Revenues, au 28/09/2024, 10-K déposé le 01/11/2024", url="https://sec.gov/a", value=Decimal("1E+3"), unit="USD"),
        "R1": Evidence(id="R1", kind="resultat", title="part", text="", value=Decimal("0.25"), unit="%", formula="(T1_3_1 + T1_3_2) / C1", sources=["T1_3_1", "T1_3_2", "C1"]),
        "R2": Evidence(id="R2", kind="resultat", title="double", text="", value=Decimal("0.5"), unit="%", formula="R1 * 2", sources=["R1"])}
    monkeypatch.setattr("app.services.evidence.locate", lambda database, chunks, urls: Places({"t": Place("doc", 42, "Item 7")}, {"https://sec.gov/a": "doc"}))
    answer = Answer(question_id="q", question="?", status="complete", text="", cited=["R2", "P1", "C99"], evidence=evidence)
    items = {item.id: item for item in public_evidence(answer, None)}
    assert list(items) == ["R2", "P1", "R1", "T1", "C1"]
    assert items["R1"].sources == ["T1", "C1"] and items["R1"].document is None and items["R1"].display == "25,0 %"
    assert [(line.n, line.kind, line.cells) for line in items["T1"].lines] == [
        (1, "text", ["Net sales"]), (2, "columns", ["Year | 2024 | 2023"]), (3, "row", ["Products", "294,866", "298,085"])]
    assert (items["T1"].document.id, items["T1"].document.position, items["T1"].section) == ("doc", 42, "Item 7")
    assert (items["P1"].text, items["P1"].document.id, items["P1"].document.position) == ("Ligne 1\nLigne 2", "doc", None)
    assert (items["C1"].value, items["C1"].detail, items["C1"].document.id) == ("1000", "au 28/09/2024", "doc")


def test_internal_words_never_leave():
    text = public_text("L'agent s'est arrêté avant de conclure. Voici ce que ses outils ont trouvé, sans analyse. "
                       "L'agent de recherche et agent_analyse ont utilisé `calculer` et hybrid_search.")
    assert text == ("La recherche s'est arrêtée avant la fin. Voici ce qui a été trouvé, sans analyse. "
                    "La recherche et l'analyse ont utilisé `le calcul` et la recherche dans les documents.")
    untouched = "JPMorgan est l'agent administratif du prêt. Il faut calculer la marge."
    assert public_text(untouched) == untouched
