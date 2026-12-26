"""Accès à Postgres pour les agents. Leurs outils tournent dans plusieurs fils : une connexion classique convient mieux."""
from __future__ import annotations

from functools import cached_property
from typing import Any

from sqlalchemy import Engine, create_engine

from app.rag.database import statement


class Database:
    def __init__(self, url: Any = None) -> None:
        self._url = url

    @cached_property
    def engine(self) -> Engine:
        url = self._url
        if url is None:
            from app.db.session import engine

            url = engine.url.set(drivername="postgresql+psycopg")
        return create_engine(url, pool_pre_ping=True, pool_size=5, max_overflow=5,
                             connect_args={"connect_timeout": 10, "options": "-c statement_timeout=20000"})

    def read(self, query: str, **params: Any) -> list[dict[str, Any]]:
        """Lecture seule : Postgres refuse toute écriture faite ici."""
        with self.engine.connect().execution_options(postgresql_readonly=True) as connection:
            return [dict(row) for row in connection.execute(statement(query, params), params).mappings()]
