"""Créer un compte, se connecter, rester connecté, se déconnecter."""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Cookie, Depends, Request, Response

from app.api.schemas.auth import LoginRequest, MeOut, RegisterRequest, SessionOut
from app.api.schemas.common import no_store
from app.core.config import settings
from app.security import quotas
from app.security.current_user import OptionalUser
from app.security.tokens import ACCESS_LIFETIME, REFRESH_LIFETIME, create_access_token
from app.services import accounts

COOKIE = {"key": "refresh_token", "path": "/api/auth", "httponly": True, "samesite": "strict", "secure": settings.cookie_secure}
RefreshCookie = Annotated[str | None, Cookie(alias="refresh_token")]
router = APIRouter(prefix="/api", tags=["Compte"], dependencies=[Depends(no_store)])


def open_session(response: Response, connection: accounts.Connection) -> SessionOut:
    response.set_cookie(**COOKIE, value=connection.refresh_token, max_age=int(REFRESH_LIFETIME.total_seconds()))
    return SessionOut(access_token=create_access_token(connection.user.id), expires_in=int(ACCESS_LIFETIME.total_seconds()),
                      user=vars(connection.user))


@router.post("/auth/register", status_code=201)
async def register(body: RegisterRequest, request: Request, response: Response) -> SessionOut:
    quotas.registrations.add(quotas.client_ip(request))
    return open_session(response, await accounts.register(body.email, body.password, body.display_name))


@router.post("/auth/login")
async def login(body: LoginRequest, request: Request, response: Response) -> SessionOut:
    ip = quotas.client_ip(request)
    attempt = quotas.login_failures.add(ip)          # compté avant la vérification : des essais simultanés comptent tous
    connection = await accounts.login(body.email, body.password)
    quotas.login_failures.remove(ip, attempt)
    return open_session(response, connection)


@router.post("/auth/refresh")
async def refresh(response: Response, refresh_token: RefreshCookie = None) -> SessionOut:
    return open_session(response, await accounts.refresh(refresh_token))


@router.post("/auth/logout", status_code=204)
async def logout(response: Response, refresh_token: RefreshCookie = None) -> None:
    await accounts.logout(refresh_token)
    response.delete_cookie(**COOKIE)


@router.get("/me")
async def me(user: OptionalUser, request: Request) -> MeOut:
    return MeOut(user=vars(user) if user else None, quota=vars(await quotas.read(user, quotas.client_ip(request))))
