"""Le jeton court (JWT) et le cookie de connexion."""
from __future__ import annotations

import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from uuid import UUID

import jwt

from app.core.config import settings

ACCESS_LIFETIME = timedelta(minutes=15)
REFRESH_LIFETIME = timedelta(days=30)
ALGORITHM = "HS256"


def secret() -> bytes:
    value = settings.jwt_secret.get_secret_value().encode() if settings.jwt_secret else b""
    if len(value) < 32:
        raise RuntimeError("JWT_SECRET manque dans .env, ou il est trop court. Lance : python backend/scripts/preparer_api.py")
    return value


check_secret = secret           # appelé au démarrage : l'API ne tourne jamais sans secret


def create_access_token(user_id: str) -> str:
    now = datetime.now(UTC)
    return jwt.encode({"sub": user_id, "type": "access", "iat": now, "exp": now + ACCESS_LIFETIME}, secret(), ALGORITHM)


def read_access_token(token: str) -> UUID | None:
    """L'identifiant de l'utilisateur, ou None si le jeton est faux ou expiré."""
    try:
        claims = jwt.decode(token, secret(), algorithms=[ALGORITHM], options={"require": ["sub", "exp"]})
        return UUID(claims["sub"]) if claims.get("type") == "access" else None
    except (jwt.InvalidTokenError, ValueError):
        return None


def new_refresh_token() -> str:
    return secrets.token_urlsafe(32)


def fingerprint(token: str) -> str:
    """La base garde cette empreinte, jamais le cookie."""
    return hashlib.sha256(token.encode()).hexdigest()
