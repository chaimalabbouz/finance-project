"""L'API avec la vraie base : comptes, discussions, et surtout la séparation entre deux utilisateurs.

Le test crée ses propres comptes, puis les efface. Il n'utilise aucun LLM.
"""
import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError

from app.api.errors import ApiError
from app.core.config import settings
from app.db.api_session import transaction
from app.main import app
from app.security import quotas
from app.security.current_user import User
from app.services import conversations

PASSWORD = "une phrase assez longue"
ANSWER = {"status": "complete", "content": "391 milliards [C1].", "missing": [], "evidence": [{"id": "C1"}], "steps": [], "seconds": 1.5}


@pytest.fixture
def admin():
    engine = create_engine(settings.database_url)
    yield engine
    engine.dispose()


@pytest.fixture
def client(admin, monkeypatch):
    mark = uuid4().hex[:12]
    monkeypatch.setattr(quotas, "ALL_GUESTS", f"test:{mark}")
    monkeypatch.setattr(settings, "cookie_secure", False)
    quotas.login_failures._times.clear()
    quotas.registrations._times.clear()
    # psycopg demande cette boucle sous Windows.
    with TestClient(app, base_url="https://testserver", backend_options={"loop_factory": asyncio.SelectorEventLoop}) as client:
        client.mark = mark
        yield client
    guests = [quotas.counters(None, f"{mark}-{ip}", quotas.today())[0][0] for ip in "ab"]
    with admin.begin() as connection:
        connection.execute(text("DELETE FROM daily_usage WHERE subject = :total OR subject = ANY(:guests) OR subject IN "
                                "(SELECT 'user:' || id FROM users WHERE email LIKE :mine)"),
                           {"total": f"test:{mark}", "guests": guests, "mine": f"%{mark}@example.com"})
        connection.execute(text("DELETE FROM users WHERE email LIKE :mine"), {"mine": f"%{mark}@example.com"})


def register(client, name):
    answer = client.post("/api/auth/register", json={"email": f"{name}-{client.mark}@Example.com", "password": PASSWORD, "display_name": name})
    assert answer.status_code == 201, answer.text
    return answer.json()["user"]["id"], {"Authorization": f"Bearer {answer.json()['access_token']}"}


def ask(client, user_id, question, conversation_id=None, answer=ANSWER):
    question_id = str(uuid4())
    turn = client.portal.call(conversations.begin, user_id, conversation_id, question, question_id)
    if answer:
        client.portal.call(conversations.finish, user_id, question_id, answer, {"tools": ["secret"]})
    return turn


def code(answer):
    return answer.json()["error"]["code"]


def test_nobody_reaches_the_conversation_of_someone_else(client):
    ali, ali_headers = register(client, "ali")
    sara, sara_headers = register(client, "sara")
    chat = ask(client, ali, "Le secret d'Ali").conversation_id
    path = f"/api/conversations/{chat}"

    for answer in (client.get(path, headers=sara_headers), client.patch(path, json={"title": "à moi"}, headers=sara_headers),
                   client.delete(path, headers=sara_headers)):
        assert answer.status_code == 404 and code(answer) == "introuvable" and "secret" not in answer.text
    assert client.get("/api/conversations", headers=sara_headers).json() == {"items": [], "next_cursor": None}
    with pytest.raises(ApiError) as refused:
        ask(client, sara, "Je continue ta discussion", chat)
    assert refused.value.code == "introuvable"
    with pytest.raises(ApiError):
        client.portal.call(conversations.to_summarize, sara, chat)
    client.portal.call(conversations.save_summary, sara, chat, "faux résumé", 2)

    kept = client.get(path, headers=ali_headers).json()
    assert kept["title"] == "Le secret d'Ali" and len(kept["messages"]) == 2
    assert client.portal.call(conversations.to_summarize, ali, chat).summary == ""


def test_postgres_hides_the_rows_even_if_the_code_forgets(client):
    """La deuxième barrière, essayée avec des requêtes sans aucun filtre."""
    ali, _ = register(client, "ali")
    sara, _ = register(client, "sara")
    chat = ask(client, ali, "Le secret d'Ali").conversation_id

    async def run(user_id, query, **values):
        async with transaction(user_id) as session:
            result = await session.execute(text(query), values)
            return result.all() if result.returns_rows else result.rowcount

    def call(user_id, query, **values):
        return client.portal.call(lambda: run(user_id, query, **values))

    assert len(call(ali, "SELECT * FROM messages")) == 2
    for nobody in (sara, None):
        assert call(nobody, "SELECT * FROM messages") == [] and call(nobody, "SELECT * FROM conversations") == []
        assert call(nobody, "UPDATE conversations SET title = 'x'") == 0 and call(nobody, "DELETE FROM messages") == 0
    add_message = ("INSERT INTO messages (id, conversation_id, user_id, position, role, content, created_at) "
                   "VALUES (gen_random_uuid(), :chat, :owner, 9, 'user', 'x', now())")
    for query, values in ((add_message, {"chat": chat, "owner": ali}), (add_message, {"chat": chat, "owner": sara}),
                          ("INSERT INTO conversations (id, user_id, title, created_at, updated_at) "
                           "VALUES (gen_random_uuid(), :owner, 'x', now(), now())", {"owner": ali}),
                          ("SELECT question FROM chat_questions", {}), ("DELETE FROM chunks", {}), ("CREATE TABLE x ()", {})):
        with pytest.raises(DBAPIError):
            call(sara, query, **values)


def test_conversation_comes_back_with_its_memory(client):
    ali, headers = register(client, "ali")
    first = ask(client, ali, "Question 1")
    assert (first.title, first.history, first.position) == ("Question 1", [], 2)
    chat = first.conversation_id
    for number in range(2, 7):
        ask(client, ali, f"Question {number}", chat)
    ask(client, ali, "En panne", chat, ANSWER | {"status": "panne"})
    turn = ask(client, ali, "Sans réponse", chat, answer=None)
    assert [content for role, content in turn.history if role == "user"] == ["Question 4", "Question 5", "Question 6"]
    assert len(turn.history) == 6

    pending = client.portal.call(conversations.to_summarize, ali, chat)
    assert [item.position for item in pending.messages] == [1, 2, 3, 4, 5, 6]
    client.portal.call(conversations.save_summary, ali, chat, "On parle d'Apple.", 6)
    client.portal.call(conversations.save_summary, ali, chat, "Trop vieux", 4)
    assert client.portal.call(conversations.to_summarize, ali, chat) == conversations.Pending("On parle d'Apple.", [])
    assert ask(client, ali, "Encore", chat).summary == "On parle d'Apple."

    page = client.get(f"/api/conversations/{chat}?limit=4", headers=headers).json()
    assert page["has_more"] and [message["position"] for message in page["messages"]] == [15, 16, 17, 18]
    assert page["messages"][1]["status"] == "en_cours" and page["messages"][3]["evidence"] == [{"id": "C1"}]
    assert "secret" not in str(page) and page["updated_at"].endswith("Z")
    older = client.get(f"/api/conversations/{chat}?before=3", headers=headers).json()
    assert not older["has_more"] and [message["position"] for message in older["messages"]] == [1, 2]


def test_list_rename_delete(client, admin):
    ali, headers = register(client, "ali")
    chats = [ask(client, ali, f"Question {number}").conversation_id for number in range(5)]
    seen, cursor = [], None
    while True:
        page = client.get("/api/conversations", params={"limit": 2} | ({"cursor": cursor} if cursor else {}), headers=headers).json()
        seen += [item["id"] for item in page["items"]]
        if not (cursor := page["next_cursor"]):
            break
    assert seen == chats[::-1]

    renamed = client.patch(f"/api/conversations/{chats[0]}", json={"title": "  Marge  "}, headers=headers)
    assert renamed.json()["title"] == "Marge"
    assert client.get("/api/conversations", headers=headers).json()["items"][-1]["id"] == chats[0]      # sa place ne change pas

    running = str(uuid4())
    client.portal.call(conversations.begin, ali, chats[0], "En cours", running)
    assert client.delete(f"/api/conversations/{chats[0]}", headers=headers).status_code == 204
    client.portal.call(conversations.finish, ali, running, ANSWER, {})          # la réponse arrive trop tard
    assert code(client.get(f"/api/conversations/{chats[0]}", headers=headers)) == "introuvable"
    assert code(client.get("/api/conversations/pas-un-uuid", headers=headers)) == "introuvable"
    with admin.connect() as connection:
        assert connection.scalar(text("SELECT count(*) FROM messages WHERE conversation_id = :chat"), {"chat": chats[0]}) == 0


def test_lost_answer_becomes_an_outage(client, admin):
    ali, headers = register(client, "ali")
    chat = ask(client, ali, "Question", answer=None).conversation_id
    with admin.begin() as connection:
        connection.execute(text("UPDATE messages SET created_at = :old WHERE conversation_id = :chat"),
                           {"old": datetime.now(UTC) - timedelta(minutes=11), "chat": chat})
    message = client.get(f"/api/conversations/{chat}", headers=headers).json()["messages"][1]
    assert message["status"] == "panne" and message["content"]


def test_login_and_logout(client):
    user_id, headers = register(client, "ali")
    account = {"email": f"ALI-{client.mark}@example.com", "password": PASSWORD}
    assert code(client.post("/api/auth/register", json=account | {"display_name": "x"})) == "email_deja_utilise"
    assert client.get("/api/me", headers=headers).json()["user"]["id"] == user_id
    cookie = client.post("/api/auth/login", json=account).headers["set-cookie"]
    assert "HttpOnly" in cookie and "samesite=strict" in cookie.lower() and "Path=/api/auth" in cookie
    assert client.post("/api/auth/refresh").json()["user"]["id"] == user_id
    stolen = client.cookies["refresh_token"]
    assert client.post("/api/auth/logout").status_code == 204 and "refresh_token" not in client.cookies
    client.cookies.set("refresh_token", stolen, domain="testserver.local", path="/api/auth")
    assert client.post("/api/auth/refresh").status_code == 401


def test_wrong_passwords_are_limited(client):
    register(client, "ali")
    known = {"email": f"ali-{client.mark}@example.com", "password": "mauvais mot de passe"}
    unknown = known | {"email": f"personne-{client.mark}@example.com"}
    answers = [client.post("/api/auth/login", json=body) for body in (known, unknown, known, unknown, known)]
    assert {answer.text for answer in answers} == {answers[0].text} and code(answers[0]) == "identifiants_invalides"
    blocked = client.post("/api/auth/login", json=known | {"password": PASSWORD})
    assert blocked.status_code == 429 and code(blocked) == "trop_d_essais" and blocked.json()["error"]["resets_at"]


def test_a_stolen_cookie_closes_the_connection(client, admin):
    ali, _ = register(client, "ali")
    first = client.cookies["refresh_token"]

    def refresh(token):
        client.cookies.clear()
        return client.post("/api/auth/refresh", headers={"Cookie": f"refresh_token={token}"})

    second = refresh(first).cookies["refresh_token"]
    assert second != first and refresh(first).status_code == 200                # deux onglets, moins de 10 secondes
    with admin.begin() as connection:
        connection.execute(text("UPDATE refresh_tokens SET used_at = used_at - interval '11 seconds' WHERE user_id = :id"), {"id": ali})
        assert connection.scalar(text("SELECT count(*) FROM refresh_tokens WHERE token_hash = :raw"), {"raw": first}) == 0
    assert refresh(first).status_code == 401
    assert refresh(second).status_code == 401


def test_disabled_account_loses_access(client, admin):
    ali, headers = register(client, "ali")
    with admin.begin() as connection:
        connection.execute(text("UPDATE users SET is_active = false WHERE id = :id"), {"id": ali})
    assert code(client.get("/api/me", headers=headers)) == "jeton_invalide"
    assert client.post("/api/auth/refresh").status_code == 401


def test_daily_questions(client, monkeypatch):
    ali, headers = register(client, "ali")
    user = User(ali, "", "")
    monkeypatch.setattr(settings, "quota_user", 3)
    monkeypatch.setattr(settings, "quota_guest", 2)
    monkeypatch.setattr(settings, "quota_all_guests", 3)

    async def crowd():
        return await asyncio.gather(*(quotas.take(user, "") for _ in range(8)), return_exceptions=True)

    assert sum(result is None for result in client.portal.call(crowd)) == 3        # même envoyées en même temps
    client.portal.call(quotas.give_back, user, "")
    quota = client.get("/api/me", headers=headers).json()["quota"]
    assert (quota["limit"], quota["used"], quota["remaining"]) == (3, 2, 1) and quota["resets_at"].endswith("T00:00:00Z")

    def guest(ip):
        client.portal.call(quotas.take, None, f"{client.mark}-{ip}")

    guest("a")
    guest("a")
    with pytest.raises(ApiError) as own:
        guest("a")
    guest("b")
    with pytest.raises(ApiError) as everyone:
        guest("b")
    assert "tes 2 questions" in own.value.message and "Les invités" in everyone.value.message
    me = client.get("/api/me").json()
    assert me["user"] is None and (me["quota"]["used"], me["quota"]["remaining"]) == (0, 0)
