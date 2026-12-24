"""Réglages de la partie RAG. Chaque adresse peut être changée dans le fichier .env."""
from __future__ import annotations

import os
from dataclasses import dataclass, field

from dotenv import load_dotenv

PROCESSING_VERSION = "document-processing-v1.4"
USABLE_STATUSES = ("complete", "review_required")


@dataclass(frozen=True)
class ChunkingSettings:
    """Changer un réglage change `version` : les filings seront alors redécoupés."""

    text_max: int = 1800      # caractères par chunk de texte
    table_max: int = 2400     # caractères par chunk de tableau
    min_chars: int = 60       # en dessous, le morceau n'apporte rien
    rules: str = "v4"

    @property
    def version(self) -> str:
        return f"chunking-{self.rules}-{self.text_max}-{self.table_max}-{self.min_chars}"


def _env(name: str, default: str):
    def read() -> str:
        load_dotenv()
        return os.environ.get(name) or default

    return field(default_factory=read)


@dataclass(frozen=True)
class SearchSettings:
    ollama_url: str = _env("RAG_OLLAMA_URL", "http://127.0.0.1:11434")
    qdrant_url: str = _env("RAG_QDRANT_URL", "http://127.0.0.1:6333")
    embedding_model: str = _env("RAG_EMBEDDING_MODEL", "qwen3-embedding:0.6b")
    context_tokens: int = 4096
    batch_size: int = 16
    candidates: int = 40      # résultats pris dans chaque recherche avant la fusion

    @property
    def collection(self) -> str:
        """Une collection par modèle : des vecteurs de deux modèles ne se comparent pas."""
        return "filings_" + "".join(c if c.isalnum() else "_" for c in self.embedding_model)
