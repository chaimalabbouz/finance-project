"""La connexion de l'API à PostgreSQL, avec son compte limité (rag_api)."""
from __future__ import annotations

import asyncio
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import settings

# hide_parameters : le texte des discussions n'arrive jamais dans le journal, même après une erreur.
engine = create_async_engine(settings.api_database_url, pool_pre_ping=True, hide_parameters=True,
                             connect_args={"connect_timeout": 10})
ApiSession = async_sessionmaker(engine, expire_on_commit=False)


@asynccontextmanager
async def transaction(user_id: str | UUID | None = None) -> AsyncIterator[AsyncSession]:
    """Une transaction au nom d'un utilisateur. PostgreSQL lui montre seulement ses discussions.
    L'identité disparaît à la fin de la transaction : la demande suivante ne peut pas en hériter."""
    async with ApiSession.begin() as session:
        if user_id is not None:
            await session.execute(text("SELECT set_config('app.user_id', :id, true)"), {"id": str(user_id)})
        yield session


async def check_database() -> None:
    """Au démarrage : la base répond, et le compte utilisé ne peut pas contourner la protection des discussions."""
    if sys.platform == "win32" and isinstance(asyncio.get_running_loop(), asyncio.ProactorEventLoop):
        raise RuntimeError("Ajoute --loop asyncio:SelectorEventLoop à la commande uvicorn : sous Windows, la base ne répond pas sans lui.")
    try:
        async with engine.connect() as connection:
            unsafe = await connection.scalar(text(
                "SELECT rolsuper OR rolbypassrls OR EXISTS (SELECT FROM pg_class WHERE relname IN ('conversations', 'messages') "
                "AND relkind = 'r' AND (relowner = pg_roles.oid OR NOT relrowsecurity)) FROM pg_roles WHERE rolname = current_user"))
    except OperationalError as exc:
        raise RuntimeError("PostgreSQL refuse la connexion de l'API. Vérifie que Docker est démarré, puis lance : "
                           "python backend/scripts/preparer_api.py") from exc
    if unsafe:
        raise RuntimeError(f"Le compte {settings.api_database_user} peut lire les discussions de tout le monde. "
                           "Lance : python backend/scripts/preparer_api.py")
