"""Les règles des comptes qui n'ont pas besoin de la base."""
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.api.errors import ApiError
from app.core.config import settings
from app.main import app
from app.security import tokens
from app.security.passwords import hash_password, verify_password
from app.security.quotas import Attempts
from app.services.conversations import read_cursor, title_of

USER = "2f6c1c0e-6d0f-4f0a-9f43-6a0b8a4f8f11"
GOOD = {"email": "sara@example.com", "password": "une phrase assez longue", "display_name": "Sara"}


@pytest.fixture(autouse=True)
def secret(monkeypatch):
    monkeypatch.setattr(settings, "jwt_secret", SecretStr("s" * 40))


@pytest.fixture
def client():
    return TestClient(app)          # sans « with » : l'API ne contacte pas la base


def forge(key=b"s" * 40, algorithm="HS256", **changes):
    claims = {"sub": USER, "type": "access", "exp": datetime.now(UTC) + timedelta(minutes=5), **changes}
    return jwt.encode(claims, key, algorithm)


def test_access_token_round_trip():
    assert str(tokens.read_access_token(tokens.create_access_token(USER))) == USER


@pytest.mark.parametrize("token", [
    "n'importe quoi", forge(key=b"x" * 40), forge(key=None, algorithm="none"), forge(exp=datetime.now(UTC) - timedelta(seconds=1)),
    forge(type="refresh"), forge(sub="pas-un-uuid")])
def test_bad_access_tokens_are_refused(token, client):
    assert tokens.read_access_token(token) is None
    answer = client.get("/api/me", headers={"Authorization": f"Bearer {token}".encode()})
    assert answer.status_code == 401 and answer.json()["error"]["code"] == "jeton_invalide"


@pytest.mark.parametrize("value", [None, SecretStr("trop court")])
def test_api_refuses_a_weak_secret(value, monkeypatch):
    monkeypatch.setattr(settings, "jwt_secret", value)
    with pytest.raises(RuntimeError, match="JWT_SECRET"):
        tokens.check_secret()


@pytest.mark.anyio
async def test_password_is_hashed_with_argon2id():
    stored = await hash_password("une phrase assez longue")
    assert stored.startswith("$argon2id$") and "phrase" not in stored
    assert await verify_password("une phrase assez longue", stored)
    assert not await verify_password("une autre phrase longue", stored)
    assert not await verify_password("aucun compte ne porte ce mot de passe", None)


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.parametrize(("change", "field", "words"), [
    ({"password": "court"}, "password", "au moins 12"), ({"password": "x" * 129}, "password", "au plus 128"),
    ({"email": "pas un e-mail"}, "email", "pas valide"), ({"display_name": "   "}, "display_name", "vide"),
    ({"display_name": "a\x00b"}, "display_name", "pas valide")])
def test_errors_name_the_field_and_never_repeat_the_value(client, change, field, words):
    answer = client.post("/api/auth/register", json=GOOD | change)
    error = answer.json()["error"]
    assert answer.status_code == 422 and error["code"] == "donnees_invalides" and error["field"] == field
    assert words in error["message"] and next(iter(change.values())) not in answer.text


def test_other_errors_have_the_same_shape(client):
    assert client.get("/api/rien").json()["error"]["code"] == "introuvable"
    assert client.post("/api/auth/login", content="{", headers={"Content-Type": "application/json"}).json()["error"]["code"] == "donnees_invalides"
    for method, path in (("GET", "/api/conversations"), ("GET", f"/api/conversations/{USER}"), ("DELETE", f"/api/conversations/{USER}")):
        answer = client.request(method, path)
        assert answer.status_code == 401 and answer.json()["error"]["code"] == "connexion_requise"
    assert client.post("/api/auth/refresh").json()["error"]["code"] == "connexion_requise"
    assert client.get("/health").json()["status"] == "healthy"


def test_attempts_are_limited_by_address():
    attempts = Attempts(2, timedelta(minutes=15), "stop")
    attempts.add("a")
    attempts.remove("a", attempts.add("a"))         # une réussite ne compte pas
    attempts.add("a")
    with pytest.raises(ApiError) as stopped:
        attempts.add("a")
    assert stopped.value.code == "trop_d_essais" and stopped.value.resets_at > datetime.now(UTC)
    attempts.add("b")


def test_title_and_cursor():
    assert title_of("  Quel est\nle revenu ?  ") == "Quel est le revenu ?"
    assert len(title_of("mot " * 50)) <= 80 and title_of("mot " * 50).endswith("mot…")
    assert len(title_of("x" * 200)) == 80
    for cursor in ("abc", "é", "MjAyNi0wMS0wMXx4"):
        with pytest.raises(ApiError):
            read_cursor(cursor)
