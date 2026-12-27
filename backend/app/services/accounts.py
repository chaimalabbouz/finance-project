"""Les comptes et les connexions ouvertes."""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.errors import ApiError, login_required
from app.db.api_session import transaction
from app.models.account import RefreshToken
from app.models.account import User as Account
from app.security.current_user import User
from app.security.passwords import hash_password, verify_password
from app.security.tokens import REFRESH_LIFETIME, fingerprint, new_refresh_token

GRACE = timedelta(seconds=10)           # deux onglets peuvent envoyer le même cookie presque en même temps


@dataclass(frozen=True)
class Connection:
    user: User
    refresh_token: str


def issue(session: AsyncSession, account: Account, family_id: uuid.UUID) -> Connection:
    token, now = new_refresh_token(), datetime.now(UTC)
    session.add(RefreshToken(user_id=account.id, family_id=family_id, token_hash=fingerprint(token),
                             created_at=now, expires_at=now + REFRESH_LIFETIME))
    return Connection(User.of(account), token)


async def register(email: str, password: str, display_name: str) -> Connection:
    password_hash = await hash_password(password)
    try:
        async with transaction() as session:
            account = Account(email=email, display_name=display_name, password_hash=password_hash)
            session.add(account)
            await session.flush()
            return issue(session, account, uuid.uuid4())
    except IntegrityError as exc:
        raise ApiError(409, "email_deja_utilise", "Un compte existe déjà avec cet e-mail.", field="email") from exc


async def login(email: str, password: str) -> Connection:
    async with transaction() as session:
        account = await session.scalar(select(Account).where(Account.email == email))
    correct = await verify_password(password, account.password_hash if account else None)
    if account is None or not correct or not account.is_active:
        raise ApiError(401, "identifiants_invalides", "E-mail ou mot de passe incorrect.")
    async with transaction() as session:
        return issue(session, account, uuid.uuid4())


async def lock_family(session: AsyncSession, token: str) -> RefreshToken | None:
    """Une seule demande à la fois par connexion : un cookie créé pendant une fermeture n'y échappe pas."""
    found = RefreshToken.token_hash == fingerprint(token)
    family_id = await session.scalar(select(RefreshToken.family_id).where(found))
    if family_id is None:
        return None
    await session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(str(family_id), 0))))
    return await session.scalar(select(RefreshToken).where(found))


async def close_family(session: AsyncSession, family_id: uuid.UUID) -> None:
    await session.execute(update(RefreshToken).where(RefreshToken.family_id == family_id, RefreshToken.revoked_at.is_(None))
                          .values(revoked_at=datetime.now(UTC)))


async def refresh(token: str | None) -> Connection:
    """Remplace le cookie. Un ancien cookie qui revient trop tard a peut-être été volé : toute la connexion est fermée."""
    if not token:
        raise login_required()
    async with transaction() as session:
        row, now = await lock_family(session, token), datetime.now(UTC)
        if row and row.revoked_at is None and row.expires_at > now:
            if row.used_at and now - row.used_at > GRACE:
                await close_family(session, row.family_id)
            else:
                account = await session.get(Account, row.user_id)
                if account.is_active:
                    row.used_at = row.used_at or now
                    return issue(session, account, row.family_id)
    raise login_required()


async def logout(token: str | None) -> None:
    if token:
        async with transaction() as session:
            if row := await lock_family(session, token):
                await close_family(session, row.family_id)
