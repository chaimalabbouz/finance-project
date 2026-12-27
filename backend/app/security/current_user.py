"""Qui fait la demande ? La réponse vient du jeton, jamais de la page."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Header
from fastapi.security import HTTPBearer

from app.api.errors import ApiError, login_required
from app.db.api_session import transaction
from app.models.account import User as Account
from app.security.tokens import read_access_token


lock_button = HTTPBearer(auto_error=False)          # seulement pour le bouton « Authorize » de la page /docs


@dataclass(frozen=True)
class User:
    id: str
    email: str
    display_name: str

    @classmethod
    def of(cls, account: Account) -> User:
        return cls(str(account.id), account.email, account.display_name)


async def optional_user(authorization: Annotated[str | None, Header(include_in_schema=False)] = None,
                        _: Annotated[object, Depends(lock_button)] = None) -> User | None:
    """None pour un invité. Un jeton faux ou expiré donne 401 : on ne passe jamais en mode invité sans le dire."""
    if authorization is None:
        return None
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() == "bearer" and (user_id := read_access_token(token.strip())):
        async with transaction() as session:
            account = await session.get(Account, user_id)
        if account and account.is_active:
            return User.of(account)
    raise ApiError(401, "jeton_invalide", "Ta connexion a expiré.")


async def required_user(user: Annotated[User | None, Depends(optional_user)]) -> User:
    if user is None:
        raise login_required()
    return user


OptionalUser = Annotated[User | None, Depends(optional_user)]
RequiredUser = Annotated[User, Depends(required_user)]
