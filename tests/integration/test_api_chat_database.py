"""Le chat avec la vraie base et le compte limité rag_api, mais un faux LLM : rien n'est dépensé.

Le test crée ses propres comptes et ses questions, puis les efface.
"""
import asyncio
import json
import time
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from app.agents.contracts import LLMCall
from app.agents.testing import build_assistant
from app.agents.usage import UsageStore
from app.api import chat as chat_api
from app.core.config import settings
from app.main import app
from app.security import quotas
from app.services.chat import chat_service
from app.services.documents import api_database

SECRET = "motsecret" + uuid4().hex[:8]
ANSWER = "Le revenu d'Apple est de 391,0 milliards de dollars [C1]."


def revenue(agent, messages, tools):
    step = sum(message.type == "ai" and bool(message.tool_calls) for message in messages)
    return [[("chercher_chiffres", {"mesures": ["revenu"], "entreprises": ["AAPL"], "periodes": ["2024"]})],
            [("ReponseFinale", {"statut": "complete", "texte": ANSWER, "manque": []})]][step]


@pytest.fixture
def client(monkeypatch):
    mark, admin = uuid4().hex[:12], create_engine(settings.database_url)
    assistant = build_assistant(revenue)
    assistant.usage = UsageStore(api_database())
    monkeypatch.setattr(chat_service.assistant, "_assistant", assistant)
    monkeypatch.setattr(quotas, "ALL_GUESTS", f"test:{mark}")
    monkeypatch.setattr(chat_api, "client_ip", lambda request: mark)
    guest = quotas.counters(None, mark, quotas.today())[0][0]
    monkeypatch.setattr(settings, "cookie_secure", False)
    quotas.registrations._times.clear()
    # psycopg demande cette boucle sous Windows.
    with TestClient(app, base_url="https://testserver", backend_options={"loop_factory": asyncio.SelectorEventLoop}) as client:
        client.mark, client.admin, client.assistant, client.questions = mark, admin, assistant, []
        yield client
    with admin.begin() as connection:
        connection.execute(text("DELETE FROM chat_questions WHERE id = ANY(CAST(:ids AS uuid[]))"), {"ids": client.questions})
        connection.execute(text("DELETE FROM daily_usage WHERE subject IN (:total, :guest) OR subject IN "
                                "(SELECT 'user:' || id FROM users WHERE email LIKE :mine)"),
                           {"total": f"test:{mark}", "guest": guest, "mine": f"%{mark}@example.com"})
        connection.execute(text("DELETE FROM users WHERE email LIKE :mine"), {"mine": f"%{mark}@example.com"})
    admin.dispose()


def register(client, name):
    answer = client.post("/api/auth/register", json={"email": f"{name}-{client.mark}@example.com", "password": "une phrase assez longue", "display_name": name})
    assert answer.status_code == 201, answer.text
    return {"Authorization": f"Bearer {answer.json()['access_token']}"}


def ask(client, headers=None, **body):
    response = client.post("/api/chat", json=body, headers=headers)
    assert response.status_code == 200, response.text
    events = [(lines[0].removeprefix("event: "), json.loads(lines[1].removeprefix("data: ")))
              for part in response.text.split("\n\n") if (lines := part.split("\n"))[0].startswith("event: ")]
    client.questions.append(events[0][1]["question_id"])
    return events


def usage(client, question_id):
    with client.admin.connect() as connection:
        row = connection.execute(text("SELECT question, answer, details, llm_calls FROM chat_questions WHERE id = :id"), {"id": question_id}).one()
        return tuple(row), connection.scalar(text("SELECT count(*) FROM llm_calls WHERE question_id = :id"), {"id": question_id})


def test_guest_leaves_no_text(client):
    events = ask(client, question=f"Revenu {SECRET} d'Apple ?")
    assert [name for name, _ in events] == ["start", "step", "answer"] and events[-1][1]["content"] == ANSWER
    assert usage(client, events[0][1]["question_id"]) == ((None, None, {}, 2), 2)
    with client.admin.connect() as connection:
        assert connection.scalar(text("SELECT count(*) FROM messages WHERE content LIKE :word"), {"word": f"%{SECRET}%"}) == 0


def test_connected_user_finds_the_same_answer_again(client):
    ali, sara = register(client, "ali"), register(client, "sara")
    events = ask(client, ali, question="Quel est le revenu d'Apple ?")
    conversation, answer = events[0][1]["conversation"]["id"], events[-1][1]
    saved = client.get(f"/api/conversations/{conversation}", headers=ali).json()["messages"]
    assert saved[1] == answer and answer["position"] == 2
    assert usage(client, answer["id"]) == ((None, None, {}, 2), 2)
    assert ask(client, ali, question="Et encore ?", conversation_id=conversation)[-1][1]["position"] == 4

    before = client.get("/api/me", headers=sara).json()["quota"]["used"]
    stolen = client.post("/api/chat", json={"question": "Et ici ?", "conversation_id": conversation}, headers=sara)
    assert stolen.status_code == 404 and client.get("/api/me", headers=sara).json()["quota"]["used"] == before


def test_long_conversation_gets_a_summary(client, monkeypatch):
    def write(agent, prompt, record):
        record(LLMCall(agent=agent, provider="test", model="faux"))
        return "On parle du revenu d'Apple."

    monkeypatch.setattr(client.assistant.models, "ask_text", write)
    ali, conversation = register(client, "ali"), None
    for number in range(6):
        events = ask(client, ali, question=f"Question {number} ?", conversation_id=conversation)
        conversation = events[0][1]["conversation"]["id"]
    for _ in range(50):
        with client.admin.connect() as connection:
            summary = tuple(connection.execute(text("SELECT summary, summary_until FROM conversations WHERE id = :id"), {"id": conversation}).one())
        if summary[0]:
            break
        time.sleep(0.1)
    assert summary == ("On parle du revenu d'Apple.", 6)
    assert usage(client, events[0][1]["question_id"])[1] == 3
