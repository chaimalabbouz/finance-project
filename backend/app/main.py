from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from importlib import import_module
from importlib.util import find_spec

from fastapi import FastAPI

from app.api import auth, conversations
from app.api.errors import install_error_handlers
from app.db.api_session import check_database, engine
from app.security.tokens import check_secret


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    check_secret()
    await check_database()
    yield
    await engine.dispose()


app = FastAPI(
    title="FinGraph Intelligence API",
    description="Financial Research and Intelligence Platform",
    version="0.1.0",
    lifespan=lifespan,
)
install_error_handlers(app)
app.include_router(auth.router)
app.include_router(conversations.router)

# Le chat et les documents arrivent avec l'étape 1B. L'API démarre aussi sans eux.
for name in ("app.api.chat", "app.api.documents"):
    if find_spec(name):
        app.include_router(import_module(name).router)


@app.get("/health", tags=["Health"])
async def health_check():
    return {
        "status": "healthy",
        "application": "FinGraph Intelligence",
        "version": "0.1.0",
    }
