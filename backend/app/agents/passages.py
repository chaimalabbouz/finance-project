"""Recherche des passages : hybride (sens + mots exacts, fusion RRF dans Qdrant), puis reranker."""
from __future__ import annotations

import logging
import time
from collections.abc import Iterable, Sequence
from functools import lru_cache
from itertools import zip_longest
from typing import Any

from langchain_core.documents import Document
from langchain_core.embeddings import Embeddings

from app.rag.config import SearchSettings
from app.rag.embeddings import build_embeddings
from app.rag.retriever import FilingRetriever
from app.rag.vector_store import VectorStore

from .cache import Cache
from .config import AgentSettings
from .contracts import LLMCall
from .database import Database
from .llm import diagnose

log = logging.getLogger(__name__)
NEIGHBOURS = """
    SELECT n.id, n.kind, n.context, n.content, n.metadata
    FROM chunks c JOIN chunks n ON n.document_id = c.document_id AND n.position BETWEEN c.position - 1 AND c.position + 1
    WHERE c.id = CAST(:id AS uuid) AND n.id <> c.id ORDER BY n.position
"""


class CachedQueries(Embeddings):
    """La même question posée pour trois entreprises n'est transformée en vecteur qu'une fois."""

    def __init__(self, inner: Embeddings) -> None:
        self.inner = inner
        self._cached = lru_cache(maxsize=500)(inner.embed_query)

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return self.inner.embed_documents(texts)

    def embed_query(self, text: str) -> list[float]:
        return self._cached(text)


class Reranker:
    """Cohere relit les passages et les remet dans l'ordre. S'il est indisponible, l'ordre de la recherche hybride reste."""

    def __init__(self, settings: AgentSettings) -> None:
        self.model, self.paused_until, self.client = settings.rerank_model, 0.0, None
        if settings.cohere_api_key:
            import cohere
            from langchain_cohere import CohereRerank

            client = cohere.ClientV2(settings.cohere_api_key, timeout=settings.rerank_timeout)
            self.client = CohereRerank(client=client, model=self.model)

    def order(self, text: str, documents: Sequence[Document]) -> tuple[list[Document], LLMCall | None]:
        if self.client is None or time.monotonic() < self.paused_until or len(documents) < 2:
            return list(documents), None
        call = LLMCall(agent="reranker", provider="cohere", model=self.model)
        started = time.perf_counter()
        try:
            ranks = self.client.rerank(documents, text, top_n=None)
            return [documents[rank["index"]] for rank in ranks], call
        except Exception as exc:
            failure = diagnose(exc)
            self.paused_until = time.monotonic() + (failure.pause or 60)
            call.status = failure.reason
            log.warning("Reranker indisponible : %s (%s)", failure.reason, str(exc)[:200])
            return list(documents), call
        finally:
            call.seconds = time.perf_counter() - started


class PassageSearch:
    def __init__(self, retriever: FilingRetriever, reranker: Reranker, database: Database, candidates: int = 40) -> None:
        self.retriever, self.reranker, self.database, self.candidates = retriever, reranker, database, candidates
        self._cache: Cache[list[Document]] = Cache(300)

    @classmethod
    def from_settings(cls, settings: AgentSettings, database: Database) -> PassageSearch:
        search = SearchSettings()
        retriever = FilingRetriever(store=VectorStore(search), embeddings=CachedQueries(build_embeddings(search)))
        return cls(retriever, Reranker(settings), database, settings.candidates)

    def search(self, text: str, groups: Sequence[dict[str, list[Any]]], limit: int) -> tuple[list[Document], LLMCall | None]:
        """Un groupe de filtres par entreprise et par période : chacun garde une place dans le résultat.

        Le deuxième élément rendu est l'appel au reranker, s'il y en a eu un pour cette recherche.
        """
        key = (text.strip().lower(), str(groups), limit)
        fresh: list[LLMCall] = []

        def compute() -> list[Document]:
            each = max(limit, self.candidates // len(groups))
            found = [self.retriever.model_copy(update={"filters": filters, "k": each}).invoke(text) for filters in groups]
            ordered, call = self.reranker.order(text, unique(interleave(found)))
            if call:
                fresh.append(call)
            return pick_evenly(ordered, [{document.id for document in documents} for documents in found], limit)

        documents = self._cache.get(key, compute)
        return documents, fresh[0] if fresh else None

    def around(self, chunk_id: str) -> list[dict[str, Any]]:
        return self.database.read(NEIGHBOURS, id=chunk_id)


def interleave(lists: Iterable[Sequence[Document]]) -> list[Document]:
    return [document for row in zip_longest(*lists) for document in row if document is not None]


def unique(documents: Iterable[Document]) -> list[Document]:
    return list({document.id: document for document in documents}.values())


def pick_evenly(ordered: list[Document], groups: list[set[str | None]], limit: int) -> list[Document]:
    """Les meilleurs de chaque groupe à tour de rôle, puis remis dans l'ordre du reranker."""
    by_group = [[document for document in ordered if document.id in ids] for ids in groups]
    chosen = {document.id for document in unique(interleave(by_group))[:limit]}
    return [document for document in ordered if document.id in chosen]
