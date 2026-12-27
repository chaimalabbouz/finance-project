"""POST /api/chat : poser une question et suivre la réponse en direct (SSE)."""
from __future__ import annotations

import asyncio
from collections.abc import AsyncIterable, AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.sse import EventSourceResponse, ServerSentEvent

from app.api.schemas.chat import ChatRequest
from app.security.current_user import User, optional_user
from app.security.quotas import client_ip
from app.services.chat import Exchange, chat_service, protect_logs


@asynccontextmanager
async def lifespan(app: object) -> AsyncIterator[None]:
    protect_logs()
    loading = asyncio.create_task(chat_service.warm_up())       # le site démarre sans attendre l'assistant
    yield
    loading.cancel()


router = APIRouter(prefix="/api", tags=["Chat"], lifespan=lifespan)


async def open_exchange(request: Request, body: ChatRequest, user: Annotated[User | None, Depends(optional_user)]) -> Exchange:
    """Fait avant le premier octet : une erreur ici garde son vrai code HTTP."""
    return await chat_service.ask(user, client_ip(request), body)


@router.post("/chat", response_class=EventSourceResponse)
async def chat(exchange: Annotated[Exchange, Depends(open_exchange)]) -> AsyncIterable[ServerSentEvent]:
    async for name, data in exchange.events():
        yield ServerSentEvent(event=name, data=data)
