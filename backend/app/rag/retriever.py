"""Recherche présentée comme un « retriever » LangChain : l'agent pourra l'utiliser tel quel."""
from __future__ import annotations

from typing import Any, Literal

from langchain_core.callbacks import CallbackManagerForRetrieverRun
from langchain_core.documents import Document
from langchain_core.embeddings import Embeddings
from langchain_core.retrievers import BaseRetriever
from pydantic import ConfigDict, Field

from .companies import alias_words
from .config import SearchSettings
from .embeddings import build_embeddings
from .keywords import english_words, query_vector
from .vector_store import VectorStore

Mode = Literal["hybride", "sens", "mots"]


class FilingRetriever(BaseRetriever):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    store: VectorStore
    embeddings: Embeddings
    k: int = 5
    mode: Mode = "hybride"
    filters: dict[str, list[Any]] = Field(default_factory=dict)

    @classmethod
    def from_settings(cls, settings: SearchSettings | None = None, **options: Any) -> FilingRetriever:
        settings = settings or SearchSettings()
        return cls(store=VectorStore(settings), embeddings=build_embeddings(settings), **options)

    def _get_relevant_documents(self, query: str, *, run_manager: CallbackManagerForRetrieverRun) -> list[Document]:
        dense = sparse = None
        if self.mode != "mots":
            dense = self.embeddings.embed_query(query)
        if self.mode != "sens":
            # Le nom de l'entreprise est déjà un filtre : le garder ferait remonter n'importe quel chunk.
            ignored = alias_words() if self.filters.get("cik") else set()
            words = " ".join(word for word in query.replace("’", "'").split() if word.lower().strip("?.,;:!'") not in ignored)
            sparse = query_vector(f"{words} {english_words(query)}")
        points = self.store.search(dense, sparse, self.filters, self.k)
        return [Document(id=str(point.id), page_content=f"{point.payload['context']}\n{point.payload['content']}",
                         metadata={**{key: value for key, value in point.payload.items() if key not in ("context", "content")},
                                   "score": point.score})
                for point in points]
